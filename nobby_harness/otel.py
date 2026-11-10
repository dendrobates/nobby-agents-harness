# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One span per agent model call, sent to the OpenTelemetry Collector on this machine.

claude_call.run() and local_call.chat() call span() right after they log, so every Claude call
and every local-model call is one span in the OTLP backend, with agent, model, tokens, duration
and outcome. One trace per agent run: each scheduled
run is one process, so the trace id is made once at import and shared by every span in the
process, and a root span `agent.run` is sent when the process exits normally, so the trace has
a proper root. If the process dies by signal the root is lost; the call spans still share the
trace id and still group.

OTLP/JSON over HTTP, by default to a collector on 127.0.0.1:4318, with urllib only: the agent sandboxes
cannot pip, so there is no opentelemetry package. Sending never raises and never blocks for
more than SEND_TIMEOUT seconds; a collector that is down costs each call at most that.

Attributes: the plain names used in the usage logs (agent, model, provider, input_tokens,
output_tokens, outcome, error, cost_usd, turns, ...) plus the OpenTelemetry GenAI names
(gen_ai.agent.name, gen_ai.request.model, gen_ai.response.model, gen_ai.usage.*) so backends
that read them work. The spans follow the GenAI conventions: every span carries gen_ai.conversation.id (the run's trace id, one run
is one conversation) and gen_ai.operation.name; call spans are named `chat {model}`, the root
`invoke_agent {agent}`; gen_ai.provider.name is `anthropic` for Claude (the value the pricing
catalog matches) and `local` for llama-swap. The old span names live on in the `call` attribute
(claude_call.run, local_call.chat, agent.run).

No free text is sent. A failed call carries a fixed class in error.type (timeout, auth,
bad_output, exit_<code>, http_<status>, ...), taken from the record's `error_type`. The record's
`error` text can hold a child process's output and stays in the local usage log.

Environment: AGENT_TRACE_ID (32 hex) joins an existing trace instead of starting one;
NOBBY_OTEL=off disables sending. NOBBY_OTEL_ENDPOINT, or the standard OTEL_EXPORTER_OTLP_*
endpoint variables, say where spans go (see _endpoint); NOBBY_OTEL_SERVICE or OTEL_SERVICE_NAME
names the service (default `agents`). NOBBY_OTEL_CONTENT and NOBBY_OTEL_BODIES set what a
`claude -p` child may export (see _content); the default is structure only.
"""
import atexit, json, os, secrets, time, urllib.request
from . import paths

def _endpoint():
    """Where spans go. NOBBY_OTEL_ENDPOINT wins (a full URL). Otherwise the standard variables:
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT as given, or OTEL_EXPORTER_OTLP_ENDPOINT plus /v1/traces.
    The standard ones are skipped when the OTLP protocol variable names gRPC: this module speaks
    OTLP/HTTP with JSON only, and a gRPC endpoint would not answer it."""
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
    if isinstance(value, (list, tuple)):
        return {'key': key, 'value': {'arrayValue': {'values': [{'stringValue': str(v)} for v in value]}}}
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
    and gen_ai.agent.name so a backend shows one conversation per agent run.

    It also turns on Claude Code's own telemetry for this child (events, metrics and, in beta,
    spans) and points it at the collector this module sends to, over OTLP/HTTP, so the account
    that runs the agents needs nothing in its Claude Code settings. A variable already set in
    the agent's environment is left as it is, and when any OTEL_EXPORTER_OTLP_* variable is set
    the endpoint and protocol are left to the environment entirely. A person's own Claude Code
    sessions are unchanged. Empty when NOBBY_OTEL=off."""
    if _off:
        return {}
    res = f'nobby.run_id={_trace_id},nobby.agent={agent}'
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
        defaults.update({'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/protobuf', 'OTEL_EXPORTER_OTLP_ENDPOINT': base})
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


def span(name, start_ns, end_ns, rec, provider, span_id=None):
    """Send one finished call span. rec is the usage-log record the caller just wrote
    (keys: agent, model, ok, error_type, input_tokens, output_tokens, ...). span_id: pass the id
    from new_span_id() if it was given to a child process beforehand. Never raises.

    The record's `error` text is never sent: it can hold a child process's output. A failure
    carries `error_type`, a fixed class. `model` is the record's own model field;
    gen_ai.request.model is `request_model` when the caller named one, else `model`;
    gen_ai.response.model is `response_model`."""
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
                 'gen_ai.response.model': rec.get('response_model'),
                 'gen_ai.response.finish_reasons': rec.get('finish_reasons') or None,
                 'provider': provider, 'gen_ai.provider.name': GENAI_PROVIDER.get(provider, provider),
                 'gen_ai.operation.name': 'chat', 'gen_ai.conversation.id': _trace_id, 'call': name,
                 'ok': ok, 'outcome': outcome, 'error': etype, 'error.type': etype,
                 'input_tokens': rec.get('input_tokens'), 'gen_ai.usage.input_tokens': prompt_tokens,
                 'output_tokens': rec.get('output_tokens'), 'gen_ai.usage.output_tokens': rec.get('output_tokens'),
                 'cache_read_tokens': rec.get('cache_read_tokens'), 'cache_create_tokens': rec.get('cache_create_tokens'),
                 'gen_ai.usage.cache_read.input_tokens': rec.get('cache_read_tokens'),
                 'gen_ai.usage.cache_creation.input_tokens': rec.get('cache_create_tokens'),
                 'cached_tokens': rec.get('cached_tokens'), 'cost_usd': rec.get('cost_usd'), 'turns': rec.get('turns')}
        name = f'chat {req_model}' if req_model else 'chat'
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
            'status': {} if ok else {'code': STATUS_ERROR, 'message': etype}}])
    except Exception:
        pass
