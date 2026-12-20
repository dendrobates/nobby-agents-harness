# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The nobby-agents-harness plugin for Hermes Agent (docs/design/hermes-plugin.md).

Hermes Agent loads this directory from its own plugins directory and calls register(). The plugin
uses Hermes Agent's hooks and changes nothing in Hermes Agent. It sends spans through the
harness's library (nobby_harness.otel) to the OTLP endpoint the harness's own spans go to:

    a turn         invoke_agent {agent}     from pre_llm_call to on_session_end
    a model call   chat {model}             from post_api_request when the call succeeded, and from
                                            api_request_error for each attempt that failed
    a tool call    execute_tool {tool}      from post_tool_call

One trace is one Hermes Agent conversation: its trace id is derived from the conversation's id, so
every turn of the conversation is in it. Every span carries the conversation's id, the
session's and the turn's, and nobby.run_id, the systemd invocation ID of this start of the agent.

What is sent: ids, names of models and tools, a provider's name, durations, token counts, and
how a call or a turn ended as an error code. What is not sent: a message, a prompt, a tool's
arguments or its result, an error's text. The hooks receive those and do not read them.

A hook here never raises and never blocks: a span is queued for a sender thread, so an
endpoint that is down or slow adds no delay to a turn. Hermes Agent refuses a tool call when a
hook that decides about it raises or does not return; this file registers no such hook.

The plugin runs inside the agent. What it records is unverified telemetry that the agent supplies.
"""
import atexit, importlib, importlib.util, os, queue, sys, threading, time

# Where the harness's library is when Hermes Agent's own Python does not have it on its path:
# the distribution's Python package directory. Only the one package is loaded from there, so
# nothing else in that directory becomes importable inside Hermes Agent.
LIBRARY = ('/usr/lib/python3/dist-packages',)
KEPT = 2048                        # the maximum number of turns, and of sessions, tracked at once

otel = None
_work = queue.SimpleQueue()        # spans to send, each a function with no arguments
_thread = None
_conversation = {}                 # a session's id -> its conversation's id
_turns = {}                        # (session id, turn id) -> the turn's span id and when it began
_tried = {}                        # (session id, turn id) -> when its last failed attempt of a model call ended


def _library():
    """nobby_harness.otel, or None when the harness's library is not on this machine."""
    try:
        return importlib.import_module('nobby_harness.otel')
    except ImportError:
        pass
    for folder in LIBRARY:
        init = os.path.join(folder, 'nobby_harness', '__init__.py')
        if not os.path.isfile(init): continue
        try:
            spec = importlib.util.spec_from_file_location('nobby_harness', init, submodule_search_locations=[os.path.dirname(init)])
            package = importlib.util.module_from_spec(spec)
            sys.modules['nobby_harness'] = package
            spec.loader.exec_module(package)
            return importlib.import_module('nobby_harness.otel')
        except Exception:
            sys.modules.pop('nobby_harness', None)
    return None


def _sender():
    while True:
        send = _work.get()
        if send is None: return
        try: send()
        except Exception: pass


def drain(seconds=3):
    """Send the queued spans, waiting at most this long. At exit, and in tests."""
    global _thread
    if _thread is None: return
    _work.put(None)
    _thread.join(seconds)
    _thread = None


def _later(send):
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_sender, name='nobby-telemetry', daemon=True)
        _thread.start()
    _work.put(send)


def _hook(function):
    """A hook that never raises into Hermes Agent and returns nothing to it."""
    def called(**given):
        try: function(**given)
        except Exception: pass
        return None
    called.__name__ = function.__name__
    return called


def _keep(table, key, value):
    """table[key] = value, with the oldest entry dropped when the table is full."""
    if key not in table and len(table) >= KEPT:
        del table[next(iter(table))]
    table[key] = value


def _code(value, otherwise=None):
    """value when it has the form of an error code, such as an exception's class or a reason: at most 64
    letters, digits and _ . : -. Otherwise `otherwise`: an error's text is never sent."""
    if isinstance(value, str) and 0 < len(value) <= 64 and all(c.isascii() and (c.isalnum() or c in '_.:-') for c in value):
        return value
    return otherwise


def _number(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _conversation_of(session):
    return _conversation.get(session) or session or 'none'


def _ids(session, turn):
    """The attributes every span carries, and the turn's span id when the turn's start was seen."""
    conversation = _conversation_of(session)
    seen = _turns.get((session, turn))
    return conversation, {'gen_ai.conversation.id': conversation, 'hermes.session_id': session or None,
                          'hermes.turn_id': turn or None}, (seen or {}).get('id')


def _began(session, turn, end, seconds, failed):
    """When an attempt of a model call began. Hermes Agent gives the time since the first attempt,
    so an attempt after a failed one begins where that one ended, and attempts do not overlap."""
    began = end - int(seconds * 1e9)
    last = _tried.pop((session, turn), None)
    if last and began < last < end: began = last
    if failed: _keep(_tried, (session, turn), end)
    return began


def _turn(session, turn, seen, end, more, ok, error):
    """Send a turn's span."""
    conversation, values, _unused = _ids(session, turn)
    agent = os.environ.get('NOBBY_AGENT')
    values.update({'gen_ai.operation.name': 'invoke_agent', **more})
    _later(lambda: otel.record(otel.trace_for(conversation), f'invoke_agent {agent}' if agent else 'invoke_agent',
                               seen['start'], end, values, ok=ok, error=error, span_id=seen['id']))


@_hook
def turn_begins(session_id='', turn_id='', parent_session_id='', **_):
    # A session that continues another, after a compression or in a delegated agent, is in the
    # conversation its parent is in.
    if parent_session_id and session_id not in _conversation:
        _keep(_conversation, session_id, _conversation_of(parent_session_id))
    _keep(_turns, (session_id, turn_id), {'id': otel.new_span_id(), 'start': time.time_ns()})


@_hook
def turn_ends(session_id='', turn_id='', completed=None, failed=None, interrupted=None, turn_exit_reason=None,
              model=None, platform=None, **_):
    now = time.time_ns()
    seen = _turns.pop((session_id, turn_id), None) or {'id': None, 'start': now}
    _tried.pop((session_id, turn_id), None)
    _turn(session_id, turn_id, seen, now,
          {'gen_ai.request.model': otel._model_name(model), 'hermes.platform': _code(platform),
           'hermes.completed': completed if isinstance(completed, bool) else None,
           'hermes.interrupted': interrupted if isinstance(interrupted, bool) else None,
           'hermes.turn_exit_reason': _code(turn_exit_reason)}, not failed, 'failed')


@_hook
def model_call_ended(session_id='', turn_id='', api_request_id=None, model=None, provider=None, response_model=None,
                     finish_reason=None, api_duration=None, usage=None, response=None, **_):
    end = time.time_ns()
    took = api_duration if isinstance(api_duration, (int, float)) and api_duration >= 0 else 0
    conversation, values, turn = _ids(session_id, turn_id)
    usage = usage if isinstance(usage, dict) else {}
    cached, written = _number(usage.get('cache_read_tokens')), _number(usage.get('cache_write_tokens'))
    asked = otel._model_name(model)
    # The whole prompt, cached tokens included, is what the conventions call input tokens.
    whole = _number(usage.get('prompt_tokens'))
    if whole is None and _number(usage.get('input_tokens')) is not None:
        whole = usage['input_tokens'] + (cached or 0) + (written or 0)
    values.update({'gen_ai.operation.name': 'chat', 'gen_ai.request.model': asked,
                   'gen_ai.response.model': otel._model_name(response_model), 'gen_ai.provider.name': _code(provider),
                   'gen_ai.response.finish_reasons': [finish_reason] if _code(finish_reason) else None,
                   'gen_ai.usage.input_tokens': whole, 'gen_ai.usage.output_tokens': _number(usage.get('output_tokens')),
                   'gen_ai.usage.cache_read.input_tokens': cached, 'gen_ai.usage.cache_creation.input_tokens': written,
                   'hermes.reasoning_tokens': _number(usage.get('reasoning_tokens')),
                   'hermes.api_request_id': _code(api_request_id)})
    # The ID the model service gave the response, when Hermes Agent passes the response and it has one.
    # nobby-key-proxy.service sends the same ID, and the two spans are counted once (docs/design/proxy-spans.md).
    try: ident = response.get('id') if isinstance(response, dict) else getattr(response, 'id', None)
    except Exception: ident = None
    values['gen_ai.response.id'] = otel._response_id(ident) if hasattr(otel, '_response_id') else None
    began = _began(session_id, turn_id, end, took, False)
    _later(lambda: otel.record(otel.trace_for(conversation), f'chat {asked}' if asked else 'chat',
                               began, end, values, parent=turn, client=True))


@_hook
def model_call_failed(session_id='', turn_id='', api_request_id=None, model=None, provider=None, api_duration=None,
                      status_code=None, reason=None, retry_count=None, retryable=None, **_):
    # One attempt that failed. Hermes Agent may retry: each attempt is its own span. The reason it
    # failed is Hermes Agent's own reason string, or the HTTP status. The error's text is not read.
    end = time.time_ns()
    took = api_duration if isinstance(api_duration, (int, float)) and api_duration >= 0 else 0
    conversation, values, turn = _ids(session_id, turn_id)
    asked = otel._model_name(model)
    status = _number(status_code)
    values.update({'gen_ai.operation.name': 'chat', 'gen_ai.request.model': asked, 'gen_ai.provider.name': _code(provider),
                   'http.response.status_code': status, 'hermes.retry_count': _number(retry_count),
                   'hermes.retryable': retryable if isinstance(retryable, bool) else None,
                   'hermes.api_request_id': _code(api_request_id)})
    began = _began(session_id, turn_id, end, took, True)
    _later(lambda: otel.record(otel.trace_for(conversation), f'chat {asked}' if asked else 'chat',
                               began, end, values, ok=False,
                               error=_code(reason) or (f'http_{status}' if status else 'error'), parent=turn, client=True))


@_hook
def tool_call_ended(tool_name='', session_id='', conversation_id='', turn_id='', tool_call_id=None, duration_ms=None,
                    status=None, error_type=None, **_):
    end = time.time_ns()
    took = duration_ms if isinstance(duration_ms, (int, float)) and duration_ms >= 0 else 0
    if conversation_id and session_id: _keep(_conversation, session_id, conversation_id)
    conversation, values, turn = _ids(session_id, turn_id)
    tool = _code(tool_name, 'tool')
    ok = status == 'ok'
    values.update({'gen_ai.operation.name': 'execute_tool', 'gen_ai.tool.name': tool,
                   'gen_ai.tool.call.id': _code(tool_call_id), 'hermes.status': _code(status)})
    _later(lambda: otel.record(otel.trace_for(conversation), f'execute_tool {tool}', end - int(took * 1e6), end, values,
                               ok=ok, error=_code(error_type) or _code(status) or 'error', parent=turn))


def register(ctx):
    """Called by Hermes Agent when it loads the plugin. Without the harness's library on this
    machine nothing is registered and Hermes Agent runs unchanged."""
    global otel
    otel = _library()
    if otel is None: return
    ctx.register_hook('pre_llm_call', turn_begins)
    ctx.register_hook('on_session_end', turn_ends)
    ctx.register_hook('post_api_request', model_call_ended)
    ctx.register_hook('api_request_error', model_call_failed)
    ctx.register_hook('post_tool_call', tool_call_ended)
    atexit.register(drain)
