# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One span per agent model call, sent to the OpenTelemetry Collector on this machine.

claude_call.run() and local_call.chat() call span() right after they log, so every Claude call
and every local-model call shows in Honeycomb (dataset `agents`, next to the agents' journald
logs) with agent, model, tokens, duration and outcome. One trace per agent run: each scheduled
run is one process, so the trace id is made once at import and shared by every span in the
process, and a root span `agent.run` is sent when the process exits normally, so the trace has
a proper root. If the process dies by signal the root is lost; the call spans still share the
trace id and still group.

OTLP/JSON over HTTP to the collector's 127.0.0.1:4318, with urllib only: the agent sandboxes
cannot pip, so there is no opentelemetry package. Sending never raises and never blocks for
more than SEND_TIMEOUT seconds; a collector that is down costs each call at most that.

Attributes: the plain names used in the usage logs (agent, model, provider, input_tokens,
output_tokens, outcome, error, cost_usd, turns, ...) plus the OpenTelemetry GenAI names
(gen_ai.agent.name, gen_ai.request.model, gen_ai.usage.*) so Honeycomb's agent views work.
Since 2026-11-09 the spans follow the GenAI conventions Honeycomb's Agent Conversations and
Agent Timeline key on: every span carries gen_ai.conversation.id (the run's trace id, one run
is one conversation) and gen_ai.operation.name; call spans are named `chat {model}`, the root
`invoke_agent {agent}`; gen_ai.provider.name is `anthropic` for Claude (the value the pricing
catalog matches) and `local` for llama-swap. The old span names live on in the `call` attribute
(claude_call.run, local_call.chat, agent.run).

Environment: AGENT_TRACE_ID (32 hex) joins an existing trace instead of starting one;
NOBBY_OTEL=off disables sending.
"""
import atexit, json, os, secrets, time, urllib.request
from . import paths

ENDPOINT = 'http://127.0.0.1:4318/v1/traces'
SERVICE = 'agents'
SEND_TIMEOUT = 2
STATUS_ERROR = 2                   # opentelemetry.proto.trace.v1.Status.StatusCode; success stays unset
KIND_INTERNAL, KIND_CLIENT = 1, 3  # opentelemetry.proto.trace.v1.Span.SpanKind
# Our provider names -> gen_ai.provider.name. `anthropic` is the semconv value and what Honeycomb's
# pricing catalog matches; `local` (llama-swap) has no semconv value and stays as is.
GENAI_PROVIDER = {'claude': 'anthropic'}
# Content export per agent, for the `claude -p` child (Claude Code's OTEL_LOG_* flags). The default
# for every agent is structure only: no prompt text, no tool arguments, no tool output. An agent
# listed here at 'full' also exports the prompt, tool arguments and tool output to Honeycomb and
# writes every raw API request and response body to the directory given (`body_ref` on the event
# points at the file; the bodies stay on this machine). Only agents whose inputs hold nothing private
# belong here. The mail agents never do.
CONTENT = {'drift-test': ('full', 'drift/state/api-bodies')}     # under the state root

_off = os.environ.get('NOBBY_OTEL') == 'off'
_trace_id = os.environ.get('AGENT_TRACE_ID') or secrets.token_hex(16)
_root_id = secrets.token_hex(8)
_root_start = time.time_ns()
_root = {'agent': None, 'calls': 0, 'errors': 0, 'registered': False}


def _attr(key, value):
    if isinstance(value, bool):
        return {'key': key, 'value': {'boolValue': value}}
    if isinstance(value, int):
        return {'key': key, 'value': {'intValue': str(value)}}
    if isinstance(value, float):
        return {'key': key, 'value': {'doubleValue': value}}
    return {'key': key, 'value': {'stringValue': str(value)}}


def _send(spans):
    """POST finished spans to the collector. Returns True on 2xx, False otherwise; never raises."""
    if _off:
        return False
    body = {'resourceSpans': [{
        'resource': {'attributes': [_attr('service.name', SERVICE)]},
        'scopeSpans': [{'scope': {'name': 'nobby-agents'}, 'spans': spans}]}]}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=SEND_TIMEOUT) as r:
            r.read()
        return True
    except Exception:
        return False


def _root_span():
    """The run's root span, sent at exit. Only sent if at least one call span was sent."""
    if not _root['calls']:
        return
    ok = _root['errors'] == 0
    agent = _root['agent']
    attrs = {'agent': agent, 'gen_ai.agent.name': agent, 'calls': _root['calls'],
             'errors': _root['errors'], 'outcome': 'ok' if ok else 'error', 'ok': ok,
             'call': 'agent.run', 'gen_ai.operation.name': 'invoke_agent',
             'gen_ai.conversation.id': _trace_id,
             'error.type': None if ok else 'error'}
    _send([{
        'traceId': _trace_id, 'spanId': _root_id, 'name': f'invoke_agent {agent}' if agent else 'invoke_agent',
        'kind': KIND_INTERNAL,
        'startTimeUnixNano': str(_root_start), 'endTimeUnixNano': str(time.time_ns()),
        'attributes': [_attr(k, v) for k, v in attrs.items() if v is not None],
        'status': {} if ok else {'code': STATUS_ERROR}}])


def new_span_id():
    """A span id to hand to a child process (TRACEPARENT) before the span itself is sent."""
    return secrets.token_hex(8)


def child_env(agent, span_id):
    """Environment additions for a `claude -p` child so its own spans join this run.

    TRACEPARENT nests Claude Code's claude_code.interaction span under our span (honored by
    `claude -p`, ignored by interactive sessions). OTEL_RESOURCE_ATTRIBUTES carries the run id
    and agent name; the collector's transform/claude-code copies them into gen_ai.conversation.id
    and gen_ai.agent.name so Honeycomb shows one conversation per agent run. The trace flags turn
    on Claude Code's span export (beta) for this child only; a person's own Claude Code sessions are unchanged.
    Empty when NOBBY_OTEL=off."""
    if _off:
        return {}
    res = f'nobby.run_id={_trace_id},nobby.agent={agent}'
    prior = os.environ.get('OTEL_RESOURCE_ATTRIBUTES')
    env = {
        'TRACEPARENT': f'00-{_trace_id}-{span_id}-01',
        'OTEL_RESOURCE_ATTRIBUTES': f'{prior},{res}' if prior else res,
        'OTEL_TRACES_EXPORTER': 'otlp',
        'CLAUDE_CODE_ENHANCED_TELEMETRY_BETA': '1',
        'OTEL_TRACES_EXPORT_INTERVAL': '1000',
    }
    level, bodies = CONTENT.get(agent, (None, None))
    if level == 'full':
        bodies = paths.state(bodies)
        try:
            os.makedirs(bodies, exist_ok=True)
        except OSError:
            pass
        env.update({'OTEL_LOG_USER_PROMPTS': '1', 'OTEL_LOG_TOOL_DETAILS': '1',
                    'OTEL_LOG_TOOL_CONTENT': '1', 'OTEL_LOG_RAW_API_BODIES': f'file:{bodies}'})
    return env


def span(name, start_ns, end_ns, rec, provider, span_id=None):
    """Send one finished call span. rec is the usage-log record the caller just wrote
    (keys: agent, model, ok, error, input_tokens, output_tokens, ...). span_id: pass the id
    from new_span_id() if it was given to a child process beforehand. Never raises."""
    try:
        ok = bool(rec.get('ok'))
        error = rec.get('error')
        outcome = 'timeout' if error == 'timeout' else ('ok' if ok else 'error')
        model = rec.get('model')
        # gen_ai.usage.input_tokens is the whole prompt, cached tokens included (Honeycomb's
        # pricing refuses the span otherwise). Anthropic's input_tokens excludes the cache, so add
        # it back here; the plain input_tokens attribute keeps the API figure.
        cache = (rec.get('cache_read_tokens') or 0) + (rec.get('cache_create_tokens') or 0)
        prompt_tokens = (rec.get('input_tokens') + cache) if rec.get('input_tokens') is not None and cache else rec.get('input_tokens')
        attrs = {'agent': rec.get('agent'), 'gen_ai.agent.name': rec.get('agent'),
                 'model': model, 'gen_ai.request.model': model,
                 'provider': provider, 'gen_ai.provider.name': GENAI_PROVIDER.get(provider, provider),
                 'gen_ai.operation.name': 'chat', 'gen_ai.conversation.id': _trace_id, 'call': name,
                 'ok': ok, 'outcome': outcome, 'error': error, 'error.type': None if ok else outcome,
                 'input_tokens': rec.get('input_tokens'), 'gen_ai.usage.input_tokens': prompt_tokens,
                 'output_tokens': rec.get('output_tokens'), 'gen_ai.usage.output_tokens': rec.get('output_tokens'),
                 'cache_read_tokens': rec.get('cache_read_tokens'), 'cache_create_tokens': rec.get('cache_create_tokens'),
                 'gen_ai.usage.cache_read.input_tokens': rec.get('cache_read_tokens'),
                 'gen_ai.usage.cache_creation.input_tokens': rec.get('cache_create_tokens'),
                 'cached_tokens': rec.get('cached_tokens'), 'cost_usd': rec.get('cost_usd'), 'turns': rec.get('turns')}
        name = f'chat {model}' if model else 'chat'
        if _root['agent'] is None:
            _root['agent'] = rec.get('agent')
        _root['calls'] += 1
        _root['errors'] += 0 if ok else 1
        if not _root['registered']:
            atexit.register(_root_span)
            _root['registered'] = True
        _send([{
            'traceId': _trace_id, 'spanId': span_id or secrets.token_hex(8), 'parentSpanId': _root_id,
            'name': name, 'kind': KIND_CLIENT,
            'startTimeUnixNano': str(start_ns), 'endTimeUnixNano': str(end_ns),
            'attributes': [_attr(k, v) for k, v in attrs.items() if v is not None],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': str(error or '')}}])
    except Exception:
        pass
