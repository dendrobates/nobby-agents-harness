# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What an agent did, as spans sent to the OTLP endpoint on this machine: the telemetry proxy, or a collector that has the port.

An agent says what it is doing in one line, and writes no other telemetry code:

    from nobby_harness import otel

    with otel.step('triage', messages=14) as s:     # its duration, and whether it raised
        ...
        s.set(kept=3)
    otel.note('skipped', reason='nothing-new')      # one point in time

A shell script, or an agent in any other language, uses the command nobby-agent for the same
two things (agent_command.py). Model calls made through the library record themselves:

claude_call.run() and local_call.chat() call span() right after they log, and model.ask() calls it
for every call it makes, so every Claude call, every local-model call and every call to a model
service is one span in the OTLP backend, with agent, model, tokens, duration
and outcome. One trace per agent run: each scheduled
run is one process, so the trace id is made once at import and shared by every span in the
process, and a root span `agent.run` is sent when the process exits normally, so the trace has
a proper root. If the process is killed by a signal the root is lost; the call spans still share the
trace id and are still grouped.

OTLP/JSON over HTTP, by default to 127.0.0.1:4318, with urllib only: the agent sandboxes
cannot run pip, so there is no opentelemetry package. Sending never raises and never blocks for
more than SEND_TIMEOUT seconds; an endpoint that is down costs each call at most that.

Attributes: the plain names used in the usage logs (agent, model, provider, input_tokens,
output_tokens, outcome, error, cost_usd, turns, ...) plus the OpenTelemetry GenAI names
(gen_ai.agent.name, gen_ai.request.model, gen_ai.response.model, gen_ai.usage.*) so backends
that read them work. The spans follow the GenAI conventions: every span carries gen_ai.conversation.id (the run's trace id, one run
is one conversation) and gen_ai.operation.name; call spans are named `chat {model}`, the root
`invoke_agent {agent}`; gen_ai.provider.name is `anthropic` for Claude (the value the pricing
catalog matches) and `local` for llama-swap. The old span names live on in the `call` attribute
(claude_call.run, local_call.chat, agent.run).

No free text is sent. A failed call carries an enumerated value in error.type (timeout, auth,
bad_output, exit_<code>, http_<status>, ...), taken from the record's `error_type`. The record's
`error` text can hold a child process's output and stays in the local usage log.

A step is a span named as the agent named it, under its enclosing step or else under the
run's root span. A step that raises carries the exception's class name in error.type, never its
message. The values an agent gives are sent as it gave them: what goes in them is the author's
choice. Text longer than TEXT characters is truncated. The harness's own attributes take precedence over a value
of the same name.

One run of a unit is one trace, with nothing to set up: systemd gives every process of a run the
same INVOCATION_ID, and that is the trace id. So a Python agent and every nobby-agent command
in the same run land in one trace, and the trace id finds the run's journal
(journalctl _SYSTEMD_INVOCATION_ID=<id>). Outside systemd each process starts a trace of its own.

The root span of that trace is the run span, where the harness sends one: run_span.py, started by
systemd when the unit stops, also when the process was killed. Its span id is the first 16 hex
digits of the invocation ID, so a process of the run names it as a parent before it exists. The
harness sets NOBBY_RUN_SPAN=1 where it tells systemd to start run-span: in its drop-in for
units named agent-*.service, and in the transient unit of `nobby run AGENT`. With that variable
and an invocation ID, a span of this process with no enclosing step has the run span as its
parent, and no root span is sent from here; the counters calls, steps and errors are then on
no span. Without the variable no run span is sent for this process: a unit with another name, a
user unit, `nobby run AGENT -- COMMAND`. This process then sends its own root span, as it does
outside systemd.

Environment: NOBBY_AGENT names the agent on every step and note; a unit sets it once.
AGENT_TRACE_ID (32 hex) joins an existing trace and takes precedence over INVOCATION_ID. AGENT_PARENT_SPAN
(16 hex) is the span this process's spans belong under; `nobby-agent step` sets both for the
command it runs. NOBBY_OTEL=off disables sending. NOBBY_OTEL_ENDPOINT, or the standard OTEL_EXPORTER_OTLP_*
endpoint variables, set the endpoint (see _endpoint); NOBBY_OTEL_SERVICE or OTEL_SERVICE_NAME
names the service (default `agents`). NOBBY_OTEL_CONTENT and NOBBY_OTEL_BODIES set what a
`claude -p` child may export (see _content); the default is structure only.
"""
import atexit, hashlib, json, os, secrets, time, urllib.request
from . import paths

def _endpoint():
    """Where spans go. NOBBY_OTEL_ENDPOINT takes precedence (a full URL). Otherwise the standard variables:
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT as given, or OTEL_EXPORTER_OTLP_ENDPOINT plus /v1/traces.
    The standard ones are skipped when the OTLP protocol variable names gRPC: this module supports
    OTLP/HTTP with JSON only, and a gRPC endpoint would not accept it."""
    e = os.environ.get('NOBBY_OTEL_ENDPOINT')
    if e:
        return e
    proto = os.environ.get('OTEL_EXPORTER_OTLP_TRACES_PROTOCOL') or os.environ.get('OTEL_EXPORTER_OTLP_PROTOCOL') or ''
    if not proto.startswith('grpc'):
        e = os.environ.get('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT')
        if e:
            return e
        e = os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT')
        if e:
            return e.rstrip('/') + '/v1/traces'
    return 'http://127.0.0.1:4318/v1/traces'


ENDPOINT = _endpoint()
# NOBBY_OTEL_SERVICE names only these spans; OTEL_SERVICE_NAME is also inherited by a `claude -p`
# child, which then reports its own telemetry under the same name.
SERVICE = os.environ.get('NOBBY_OTEL_SERVICE') or os.environ.get('OTEL_SERVICE_NAME') or 'agents'
SEND_TIMEOUT = 2
STATUS_ERROR = 2                   # opentelemetry.proto.trace.v1.Status.StatusCode; success stays unset
KIND_INTERNAL, KIND_CLIENT = 1, 3  # opentelemetry.proto.trace.v1.Span.SpanKind
# Our provider names -> gen_ai.provider.name. `anthropic` is the semconv value and what backends'
# pricing catalogs match; `local` (llama-swap) has no semconv value and stays as is.
GENAI_PROVIDER = {'claude': 'anthropic'}


def _content():
    """What a `claude -p` child may export (Claude Code's OTEL_LOG_* flags). This is the owner's
    policy, set per agent in the agent's own environment (its unit); nothing is decided here.
    NOBBY_OTEL_CONTENT unset or `none`: structure only, no prompt text, no tool arguments, no
    tool output. `full`: all three go to the backend. NOBBY_OTEL_BODIES=<directory> (with `full`)
    also writes every raw API request and response body to that directory, under the state root
    unless absolute, with a `body_ref` on the event that names the file; the bodies stay on this
    machine. Returns (level, directory or None)."""
    return (os.environ.get('NOBBY_OTEL_CONTENT') or 'none').strip().lower(), os.environ.get('NOBBY_OTEL_BODIES')


TEXT = 256                         # the most characters of a name or of a text value that are sent
MODEL_NAME = 128                   # the most characters of a model's name as a service reports it

def _model_name(value):
    """A service's own name for the model that answered, or None when what it gave is not a name.

    A model server on a machine can report the path of the file it loaded, and a path names a
    user and the directories of that machine. That is not sent. Not a name: anything but text, text
    longer than MODEL_NAME, whitespace or a non-printable character, a backslash, or a
    start that makes it a path (/, ~, a dot, or a drive letter). A slash inside is allowed:
    hosted services name models that way (vendor/model)."""
    if not isinstance(value, str) or not value or len(value) > MODEL_NAME: return None
    if '\\' in value or any(c.isspace() or not c.isprintable() for c in value): return None
    if value[0] in '/~.' or value[1:3] == ':/': return None
    return value

def _response_id(value):
    """The ID a model service gave its response, sent as gen_ai.response.id: text of 1 to 256
    characters with no control character, else None. nobby-key-proxy.service puts the same ID on
    its span of the request, and nobby telemetry list counts the two spans once
    (docs/design/proxy-spans.md)."""
    if isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable(): return value
    return None

def _operation(value):
    """What kind of work a step is, as its author named it, or None when it is not a name.

    The author's value, sent as gen_ai.operation.name. The GenAI conventions name these:
    chat, create_agent, embeddings, execute_tool, generate_content, invoke_agent,
    invoke_workflow, retrieval, text_completion; they allow others. A name here is at most 64
    lower-case letters, with _ and . between them. Nothing here chooses one for a step."""
    if not isinstance(value, str) or not value or len(value) > 64: return None
    return value if all(c in '_.' or (c.isascii() and c.islower()) for c in value) else None

def _hex(value, length):
    """value when it is `length` hex digits and not all zero, else None."""
    value = (value or '').strip().lower()
    return value if len(value) == length and not value.strip('0123456789abcdef') and value.strip('0') else None

# off: no span about this agent is sent, by this module or by the harness from outside the sandbox.
# harness: this module and a `claude -p` child send none; the run span and the spans of the key
# proxy and the egress proxy, which the harness sends from outside the sandbox, are still sent.
_off = os.environ.get('NOBBY_OTEL') in ('off', 'harness')
# The run's trace: one the caller names, else the systemd invocation ID of this run of the unit, else new.
_trace_id = os.environ.get('AGENT_TRACE_ID') or _hex(os.environ.get('INVOCATION_ID'), 32) or secrets.token_hex(16)
_run_id = _hex(os.environ.get('INVOCATION_ID'), 32)        # this run of the unit, when systemd started it
_parent = _hex(os.environ.get('AGENT_PARENT_SPAN'), 16)    # the span this process belongs under, if any
# The run span's id, when the harness sends a run span for this run and this process's trace is
# the run's: the first 16 hex digits of the invocation ID (run_span.py). None otherwise.
_run_span = _run_id[:16] if _run_id and _trace_id == _run_id and os.environ.get('NOBBY_RUN_SPAN') == '1' else None
_top = (_parent or _run_span) if _run_span else None       # with a run span: the parent of a span that has no enclosing step
_root_id = secrets.token_hex(8)
_root_start = time.time_ns()
_root = {'agent': os.environ.get('NOBBY_AGENT') or None, 'calls': 0, 'steps': 0, 'errors': 0, 'registered': False}
_open = []                         # the steps of this process that have not ended, innermost last


def _attr(key, value):
    if isinstance(value, bool):
        return {'key': key, 'value': {'boolValue': value}}
    if isinstance(value, int):
        return {'key': key, 'value': {'intValue': str(value)}}
    if isinstance(value, float):
        return {'key': key, 'value': {'doubleValue': value}}
    if isinstance(value, (list, tuple)):
        return {'key': key, 'value': {'arrayValue': {'values': [{'stringValue': str(v)} for v in value]}}}
    return {'key': key, 'value': {'stringValue': str(value)}}


def _send(spans):
    """POST finished spans to the OTLP endpoint. Returns True on 2xx, False otherwise; never raises."""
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
    """This process's root span, sent at exit. Only sent if a call, a step or a note was sent,
    and not when the harness sends the run span, which is then the root."""
    if _run_span or not (_root['calls'] or _root['steps']):
        return
    ok = _root['errors'] == 0
    agent = _root['agent']
    attrs = {'agent': agent, 'gen_ai.agent.name': agent, 'calls': _root['calls'],
             'steps': _root['steps'], 'errors': _root['errors'], 'outcome': 'ok' if ok else 'error', 'ok': ok,
             'call': 'agent.run', 'gen_ai.operation.name': 'invoke_agent',
             'gen_ai.conversation.id': _trace_id,
             'error.type': None if ok else 'error'}
    _send([{
        'traceId': _trace_id, 'spanId': _root_id, **({'parentSpanId': _parent} if _parent else {}),
        'name': f'invoke_agent {agent}' if agent else 'invoke_agent',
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
    and gen_ai.agent.name so a backend shows one conversation per agent run.

    It also turns on Claude Code's own telemetry for this child (events, metrics and, in beta,
    spans) and points it at the endpoint this module sends to, over OTLP/HTTP, so the account
    that runs the agents needs nothing in its Claude Code settings. A variable already set in
    the agent's environment is left as it is, and when any OTEL_EXPORTER_OTLP_* variable is set
    the endpoint and protocol are left to the environment entirely. A person's own Claude Code
    sessions are unchanged. Empty when NOBBY_OTEL=off or NOBBY_OTEL=harness."""
    if _off:
        return {}
    res = f'nobby.run_id={_run_id or _trace_id},nobby.agent={agent},gen_ai.agent.name={agent}'   # the invocation ID when systemd started this run: the telemetry proxy rejects another value (span_context.py)
      # Claude Code sets no agent name on its spans
    prior = os.environ.get('OTEL_RESOURCE_ATTRIBUTES')
    env = {
        'TRACEPARENT': f'00-{_trace_id}-{span_id}-01',
        'OTEL_RESOURCE_ATTRIBUTES': f'{prior},{res}' if prior else res,
    }
    defaults = {
        'CLAUDE_CODE_ENABLE_TELEMETRY': '1',
        'OTEL_LOGS_EXPORTER': 'otlp', 'OTEL_METRICS_EXPORTER': 'otlp', 'OTEL_TRACES_EXPORTER': 'otlp',
        'CLAUDE_CODE_ENHANCED_TELEMETRY_BETA': '1',
        'OTEL_TRACES_EXPORT_INTERVAL': '1000',   # flush before a short run exits
    }
    base = ENDPOINT[:-len('/v1/traces')] if ENDPOINT.endswith('/v1/traces') else None
    if base and not any(k.startswith('OTEL_EXPORTER_OTLP_') for k in os.environ):
        defaults.update({'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/json', 'OTEL_EXPORTER_OTLP_ENDPOINT': base})   # JSON: the telemetry proxy stores it
    env.update({k: v for k, v in defaults.items() if k not in os.environ})
    level, bodies = _content()
    if level == 'full':
        env.update({'OTEL_LOG_USER_PROMPTS': '1', 'OTEL_LOG_TOOL_DETAILS': '1', 'OTEL_LOG_TOOL_CONTENT': '1'})
        if bodies:
            bodies = bodies if os.path.isabs(bodies) else paths.state(bodies)
            try:
                os.makedirs(bodies, exist_ok=True)
            except OSError:
                pass
            env['OTEL_LOG_RAW_API_BODIES'] = f'file:{bodies}'
    return env


def trace_id():
    """The trace every span of this run belongs to."""
    return _trace_id


def top():
    """The parent of a span with no enclosing step, for a sender that is not the run itself
    (agent_command.py): the span the caller named, else the run span, else None."""
    return _parent or _run_span


def _counted():
    """Have the run's root span sent when this process ends."""
    if not _root['registered']:
        atexit.register(_root_span)
        _root['registered'] = True


def _emit(kind, name, start_ns, end_ns, values, ok=True, error=None, span_id=None, parent=None, root=True):
    """Send one step or note. Never raises.

    kind    'step' or 'note'.         values  the author's own attributes.
    error   an error code for what went wrong, when not ok.
    root    True for a span of this process's own run: it goes under `parent`, or else under the
            run's root span, which is then sent when the process ends. False for the command
            nobby-agent, which is not the run: its span goes under `parent` when there is
            one, and no root is sent for it."""
    try:
        name = str(name)[:TEXT] or kind
        error = None if ok else (str(error)[:TEXT] if error else 'error')
        attrs = {str(k)[:TEXT]: (v[:TEXT] if isinstance(v, str) else v) for k, v in (values or {}).items()}
        attrs.update({'agent': _root['agent'], 'gen_ai.agent.name': _root['agent'], 'gen_ai.conversation.id': _trace_id,
                      'call': kind, kind: name, 'ok': ok, 'outcome': 'ok' if ok else 'error', 'error.type': error})
        # A step whose author said what kind of work it is: the conventions' attribute, and
        # their span name, `{operation} {name}`. The step's own name stays in `step`.
        operation = _operation((values or {}).get('operation')) if kind == 'step' else None
        if operation:
            attrs['gen_ai.operation.name'] = operation
            name = f'{operation} {name}'[:TEXT]
        if root:
            parent = parent or _top or _root_id
            _root['steps'] += 1
            _root['errors'] += 0 if ok else 1
            _counted()
        _send([{
            'traceId': _trace_id, 'spanId': span_id or secrets.token_hex(8), **({'parentSpanId': parent} if parent else {}),
            'name': name, 'kind': KIND_INTERNAL,
            'startTimeUnixNano': str(start_ns), 'endTimeUnixNano': str(end_ns),
            'attributes': [_attr(k, v) for k, v in attrs.items() if v is not None],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': error}}])
    except Exception:
        pass


class _Step:
    """One piece of an agent's work, from `with` to the end of its block."""
    def __init__(self, name, values):
        self.name, self.values, self.id, self.parent, self.start = name, dict(values), secrets.token_hex(8), None, None

    def set(self, **values):
        """Add values once they are known, for example a count the work produced."""
        self.values.update(values)
        return self

    def __enter__(self):
        self.parent = _open[-1].id if _open else None
        self.start = time.time_ns()
        _open.append(self)
        return self

    def __exit__(self, kind, exc, tb):
        if self in _open:
            del _open[_open.index(self):]       # and any step inside it that never ended
        # Leaving through sys.exit() with no status, or 0, is not a failure.
        ok = kind is None or (issubclass(kind, SystemExit) and not getattr(exc, 'code', None))
        _emit('step', self.name, self.start or time.time_ns(), time.time_ns(), self.values, ok=ok,
              error=None if ok else kind.__name__, span_id=self.id, parent=self.parent)
        return False                            # an exception propagates to the agent unchanged


def step(name, /, **values):
    """A piece of the agent's work: `with otel.step('triage', messages=14) as s:`. Records how long
    the block took and whether it raised, with the values given here and any added with s.set().
    Steps may be inside steps. Never raises and never suppresses an exception.

    A step has no gen_ai.operation.name unless its author names its operation:
    `otel.step('mailbox', operation='retrieval')` also sends gen_ai.operation.name, and the span
    is named `retrieval mailbox`. A backend's view of an agent's run shows such a step beside
    the model calls; a step without one is in the trace only. See _operation."""
    return _Step(name, values)


def note(name, /, **values):
    """One point in time in the agent's work: `otel.note('skipped', reason='nothing-new')`. Never raises."""
    now = time.time_ns()
    _emit('note', name, now, now, values, parent=_open[-1].id if _open else None)


def trace_for(conversation):
    """The trace id for a conversation an agent names: the same 32 hex digits for the same name,
    in every process. An id that is already 32 hex digits, with or without dashes, is used as it
    is; anything else is hashed. For record()."""
    text = str(conversation)
    return _hex(text.replace('-', ''), 32) or hashlib.sha256(text.encode()).hexdigest()[:32]


def record(trace, name, start_ns, end_ns, values=None, *, ok=True, error=None, span_id=None, parent=None, client=False):
    """Send one finished span in a trace the caller names. Returns the span's id. Never raises.

    For a daemon agent. Everything else here puts a process's spans in one trace, the run
    of its unit, and a daemon agent's run has no end: it serves many conversations. Code
    inside such an agent (the Hermes Agent plugin) names a trace for each conversation with
    trace_for() and sends each span here. The run of the unit is then an attribute, nobby.run_id,
    the systemd invocation ID: it finds the run's journal and every span of that start of the agent.

    values  the caller's attributes, truncated as a step's are. The caller sets the GenAI names.
    error   an error code for what went wrong, when not ok.    parent  the span this one is under.
    client  True for a call to another service, such as a model call.
    No root span is sent for the process, and these spans are not counted in one."""
    span_id = span_id or secrets.token_hex(8)
    try:
        error = None if ok else (str(error)[:TEXT] if error else 'error')
        attrs = {str(k)[:TEXT]: (v[:TEXT] if isinstance(v, str) else v) for k, v in (values or {}).items()}
        attrs.update({'agent': _root['agent'], 'gen_ai.agent.name': _root['agent'], 'nobby.run_id': _run_id,
                      'ok': ok, 'outcome': 'ok' if ok else 'error', 'error.type': error})
        _send([{
            'traceId': trace, 'spanId': span_id, **({'parentSpanId': parent} if parent else {}),
            'name': str(name)[:TEXT] or 'span', 'kind': KIND_CLIENT if client else KIND_INTERNAL,
            'startTimeUnixNano': str(start_ns), 'endTimeUnixNano': str(end_ns),
            'attributes': [_attr(k, v) for k, v in attrs.items() if v is not None],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': error}}])
    except Exception:
        pass
    return span_id


def span(name, start_ns, end_ns, rec, provider, span_id=None):
    """Send one finished call span. rec is the usage-log record the caller just wrote
    (keys: agent, model, ok, error_type, input_tokens, output_tokens, ...). span_id: pass the id
    from new_span_id() if it was given to a child process beforehand. Never raises.

    The record's `error` text is never sent: it can hold a child process's output. A failure
    carries `error_type`, an enumerated value. `model` is the record's own model field;
    gen_ai.request.model is `request_model` when the caller named one, else `model`;
    gen_ai.response.model is `response_model` when it has the form of a model name, and is left out
    when it does not (_model_name): the service wrote it, and it can be a path on its machine.
    gen_ai.response.id is `response_id` (_response_id)."""
    try:
        ok = bool(rec.get('ok'))
        etype = None if ok else (rec.get('error_type') or 'error')
        outcome = 'ok' if ok else ('timeout' if etype == 'timeout' else 'error')
        model = rec.get('model')
        req_model = rec.get('request_model') or model
        # gen_ai.usage.input_tokens is the whole prompt, cached tokens included (Honeycomb's
        # pricing refuses the span otherwise). Anthropic's input_tokens excludes the cache, so add
        # it back here; the plain input_tokens attribute keeps the API figure.
        cache = (rec.get('cache_read_tokens') or 0) + (rec.get('cache_create_tokens') or 0)
        prompt_tokens = (rec.get('input_tokens') + cache) if rec.get('input_tokens') is not None and cache else rec.get('input_tokens')
        attrs = {'agent': rec.get('agent'), 'gen_ai.agent.name': rec.get('agent'),
                 'model': model, 'gen_ai.request.model': req_model,
                 'gen_ai.response.model': _model_name(rec.get('response_model')),
                 'gen_ai.response.finish_reasons': rec.get('finish_reasons') or None,
                 'gen_ai.response.id': _response_id(rec.get('response_id')),
                 'provider': provider, 'gen_ai.provider.name': GENAI_PROVIDER.get(provider, provider),
                 'gen_ai.operation.name': 'chat', 'gen_ai.conversation.id': _trace_id, 'call': name,
                 'ok': ok, 'outcome': outcome, 'error': etype, 'error.type': etype,
                 'input_tokens': rec.get('input_tokens'), 'gen_ai.usage.input_tokens': prompt_tokens,
                 'output_tokens': rec.get('output_tokens'), 'gen_ai.usage.output_tokens': rec.get('output_tokens'),
                 'cache_read_tokens': rec.get('cache_read_tokens'), 'cache_create_tokens': rec.get('cache_create_tokens'),
                 'gen_ai.usage.cache_read.input_tokens': rec.get('cache_read_tokens'),
                 'gen_ai.usage.cache_creation.input_tokens': rec.get('cache_create_tokens'),
                 'cached_tokens': rec.get('cached_tokens'), 'cost_usd': rec.get('cost_usd'), 'turns': rec.get('turns'),
                 'service': rec.get('service'), 'api': rec.get('api')}     # model.ask: which model service, which API
        name = f'chat {req_model}' if req_model else 'chat'
        if _root['agent'] is None:
            _root['agent'] = rec.get('agent')
        _root['calls'] += 1
        _root['errors'] += 0 if ok else 1
        _counted()
        _send([{
            'traceId': _trace_id, 'spanId': span_id or secrets.token_hex(8), 'parentSpanId': _open[-1].id if _open else (_top or _root_id),
            'name': name, 'kind': KIND_CLIENT,
            'startTimeUnixNano': str(start_ns), 'endTimeUnixNano': str(end_ns),
            'attributes': [_attr(k, v) for k, v in attrs.items() if v is not None],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': etype}}])
    except Exception:
        pass
