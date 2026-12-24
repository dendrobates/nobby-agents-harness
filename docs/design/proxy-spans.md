# Spans from `nobby-key-proxy.service` and `nobby-host-proxy.service`

Status: built for [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13),
2026-12-19, a feature of release 0.8.5, which is not released. The issue is closed.
Decisions 1 to 9 are final. Implementation steps 1 to 6 are
built: the key proxy and the egress proxy each send their span, `nobby telemetry list`
and `show` read them, and the guides, man pages and release notes are written. "Test
coverage" lists the runs made and those not made. Test record: `trials/proxy-spans.md`. Amends `design/key-proxy.md`, `design/private-network.md`,
`design/telemetry-delivery.md` and `design/desktop.md`. Guide: `telemetry.md`.

Terms used here:

- Owner: the person who administers the host.
- Agent unit: a systemd unit named `agent-NAME.service`, or the transient unit of
  `nobby run NAME` (`nobby_harness/peer.py`).
- Sandbox: the bubblewrap sandbox that `libexec/sandbox` starts an agent in.
- Key proxy: `nobby-key-proxy.service`, `nobby_harness/key_proxy.py`.
- Egress proxy: `nobby-host-proxy.service`, `nobby_harness/host_proxy.py`.
- Telemetry proxy: `nobby-telemetry-proxy.service`, `nobby_harness/telemetry_proxy.py`.
- Run ID: the systemd invocation ID of the agent unit, 32 hexadecimal digits.

## Behavior in release 0.8.4.1

| Service | Record of one request | Span |
|---|---|---|
| Key proxy | One journald entry: agent, model service, method, path, status, request and response sizes, duration | None |
| Egress proxy | One journald entry: agent, host and port, `allowed`, `watched` or `refused=REASON`, bytes each way, end reason | None |

The run span (`design/run-span.md`) is the only span sent from outside the sandbox. An agent
that sends no spans of its own has a trace with one span for each run.

## Default behavior

With no configuration by the owner:

- The key proxy sends one span for each model API request of an agent, with the token counts
  of the response.
- The egress proxy sends one span for each connection of an agent.
- Each span has `nobby.source=harness`, `gen_ai.agent.name` from the systemd unit of the
  peer, and `nobby.run_id`.
- Both services send to `/run/nobby-telemetry/harness.sock`. The telemetry proxy stores and
  forwards these spans as it does the run span.
- The journald entries of release 0.8.4.1 are unchanged.

A span is not sent for a connection whose peer is not an agent unit. The egress proxy serves
`nobby-telemetry-proxy.service` its backend's host (`SERVICES` in `host_proxy.py`); that
connection has no span.

## Trace ID and parent span

| Service | Agent unit | `traceparent` request header | Trace ID | Parent span ID |
|---|---|---|---|---|
| Key proxy | Any | Valid | From the header | From the header |
| Key proxy | Scheduled, or the transient unit of `nobby run NAME` | Absent or invalid | The run ID | The first 16 hexadecimal digits of the run ID (the run span) |
| Key proxy | The transient unit of `nobby run NAME -- COMMAND` | Absent or invalid | The run ID | None: no run span is sent for that unit |
| Key proxy | Daemon | Absent or invalid | New, random | None |
| Egress proxy | Scheduled, or the transient unit of `nobby run NAME` | Not applicable | The run ID | The run span |
| Egress proxy | The transient unit of `nobby run NAME -- COMMAND` | Not applicable | The run ID | None |
| Egress proxy | Daemon | Not applicable | New, random | None |

- A daemon agent unit is one `agent_config.how()` calls `daemon` (`agent-configuration.md`, since
  0.8.7): its `ExecStart=` gives `libexec/sandbox` the option `--daemon`, or nothing starts
  it and `Restart=` is not `no`. A span of any other agent unit (`scheduled`, `triggered`,
  `manual`) is under the run span. Through 0.8.6.1 a unit whose `ExecStart=` does not run
  `libexec/sandbox` was treated as scheduled.
- The service reads the `ExecStart` property of the agent unit with `systemctl show`, once
  for each run ID, and keeps the result for the life of that run ID. A unit file is not
  read: the property includes the unit's drop-ins, and a unit file is in one of three
  directories. Measured under each service's
  unit settings: 3.1 to 8.9 ms (`trials/proxy-spans.md`).
- When the property cannot be read, or the run ID cannot, the span is the root span of a
  new trace, as for a daemon agent unit: a parent span ID that no span has is not
  sent. A property that could not be read is read again at the unit's next request.
- A unit that sets `NOBBY_OTEL=off` in `Environment=` has no span from either service, as it
  has no run span (`design/run-span.md`, decision 4). The service reads the `Environment`
  property in the same `systemctl show`.
- No enforcement and no accounting reads spans. A daily request limit, and any later limit
  or account for each agent, reads the key proxy's own counts. A request can have no span:
  the unit sets `NOBBY_OTEL=off`, the sender's queue overflowed, journald's rate limit
  suppressed the entry, or the limit on spans for refusals was reached.
- `traceparent` is parsed as W3C Trace Context version `00`. Any other value is ignored.
- `traceparent`, `tracestate` and `baggage` are added to `NOT_SENT` in `key_proxy.py`: they
  are not forwarded to the model service.
- The header sets the trace ID and the parent span ID only.
- The egress proxy reads no header of a `CONNECT` request or of a plain HTTP request for
  trace context.

## The key proxy's span

Kind `CLIENT`. Sent for each request that is read from an agent unit, when the response ends.

| Span name | Condition |
|---|---|
| `chat MODEL` | The API module maps the request path to `chat`, and the response model was read |
| `chat` | The path maps to `chat`, and no response model was read |
| `METHOD` | Any other path. The span has no `gen_ai.operation.name` |

| Attribute | Source |
|---|---|
| `gen_ai.operation.name` | The API module of the model service (`nobby_harness/apis/`), from the request path |
| `gen_ai.provider.name` | The API module |
| `nobby.model.service` | The name of the model service, from the request path |
| `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons` | The response body, by the usage reader |
| `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_creation.input_tokens` | The response body, by the usage reader. `input_tokens` includes cached tokens |
| `gen_ai.agent.name`, `nobby.unit`, `nobby.run_id` | `peer.of()` on the accepted connection |
| `nobby.source` | `harness` |
| `nobby.version` | The package version |
| `server.address`, `server.port` | The `url` of the model service's file |
| `http.request.method`, `url.path`, `http.response.status_code` | The exchange. `url.path` has no query string. For a request refused before its model service is determined, it is the path as the agent sent it |
| `http.request.body.size`, `http.response.body.size` | Bytes relayed each way |
| `nobby.end` | `service-stopped`. Omitted otherwise |
| `error.type` | See "Span status and `error.type`" |

Not on the span: `gen_ai.request.model`, any header, any API key or token, and any part of a
request or response body other than the fields above.

### Usage reader

`nobby_harness/usage.py` reads the response in the chunks `send_on()` relays, after each
chunk is written to the agent. Each API module names the paths of the usage fields in a JSON
document (`USAGE_PATHS`), takes them from one parsed event of a stream (`usage_event()`), and
converts them to the span's fields (`usage_fields()`). `anthropic_messages.py` and
`openai_chat.py` each have the three.

| Property | Value |
|---|---|
| Default | On for every model service |
| Off | `usage_off = NAME ...` in `[key-proxy]` of `/etc/nobby-agents/key-proxy.conf`. The span of a request to a named model service has none of the response body fields. A name that is not in `services` stops the service at start with exit status 2. `nobby keys add` keeps the line |
| Responses read | Status below 400, a path the API module maps to `chat`, and a `Content-Type` of `application/json`, a type that ends in `+json`, or `text/event-stream` |
| Request body | Not read |
| Response held in memory | Never the whole body. A JSON document is scanned as it arrives (`usage.Scan`): kept are the path of keys to the value it is in and the values at `USAGE_PATHS`; the bytes of every other string are not stored. An event stream is read one line at a time (`usage.Lines`), each `data:` line parsed and discarded |
| Limits | A string kept, 256 bytes; a key, 64 bytes; a number, 64 bytes; nesting, 32 levels; values for one path through an array, 16; one line of an event stream, 256 KiB. Past a limit the value is not kept, or the line is not read; past the nesting limit the read fails |
| `gen_ai.response.model` | Not put on the span when the value is not a model name. A model server can report the path of the file it loaded (`usage.model_name()`, the rule of `nobby_harness/otel.py`) |
| Token counts | A whole number from 0 to 2^53. Any other value is not put on the span. `gen_ai.usage.input_tokens` for `anthropic-messages` is `input_tokens` plus the two cache counts |
| Parsing | By the structure of the JSON document or of the event stream. No search for a field name in the body's bytes |
| Compressed response | Does not occur: `accept-encoding` is in `NOT_SENT` |
| Failure of the reader | The request is relayed unchanged. The span has `nobby.usage.unread=true` when the body is not valid JSON, and when the body was cut short or an event was not read and no token count was found. It keeps the fields read before the failure |
| Cost | Measured for a response of 4 MiB in two virtual machines: 25 and 18 ms with the reader, 13 and 11 ms with `usage_off`. Peak memory of the service after three such responses: 16 MiB |
| Response with no usage fields | The span has no token counts. No `nobby.usage.unread` |

A streamed response in the `openai-chat` format need not have usage. A model server
(llama.cpp behind llama-swap) sent it only when the request set
`stream_options.include_usage`; one hosted service sent it in every stream
(`trials/proxy-spans.md`). The key proxy does not modify a request, so a span of a stream
with no usage has no token counts and no `nobby.usage.unread`. A `timings` object that the
model server adds is not part of the format and is not read.

## The egress proxy's span

Kind `CLIENT`. Sent for each `CONNECT` request and each plain HTTP request of an agent unit,
when the connection closes or the request is refused.

Span name: `CONNECT`, or the method of a plain HTTP request.

| Attribute | Source |
|---|---|
| `server.address`, `server.port` | The request's host and port, as written in the journald entry |
| `http.request.method` | `CONNECT`, or the method of a plain HTTP request |
| `nobby.network.verdict` | `allowed`, `watched` or `refused` |
| `nobby.network.bytes_sent`, `nobby.network.bytes_received` | Bytes relayed from the agent and to it. Omitted for a refused request. For a `CONNECT` request: the bytes through the tunnel. For a plain HTTP request: the request body, and the response with its header lines; the request's header lines are not counted. The journald entry's `in=` does not count the request body |
| `nobby.end` | `no-longer-allowed`, `silent`, `service-stopped`. Omitted when a peer closed the connection |
| `gen_ai.agent.name`, `nobby.unit`, `nobby.run_id` | `peer.of()` on the accepted connection |
| `nobby.source` | `harness` |
| `nobby.version` | The package version |
| `error.type` | See "Span status and `error.type`" |

The span has no `gen_ai.operation.name`. Not on the span: a path, a header, or any content.

- `server.address` and `server.port` are omitted when the request names no host and port: a
  `CONNECT` request with no port, and a plain request whose URL is not `http://HOST`.
- The span starts when the connection is accepted.
- No span: a connection turned away before a request is read (`unidentified`,
  `no-agent-unit`, `unit-of-another-agent`, `too-many-connections`,
  `too-many-connections-total`), and a request on the telemetry proxy's own allowlist
  (`nobby-telemetry`), which is no agent unit's.
- A plain request whose body the agent stops sending has a span with the bytes relayed so
  far and no `nobby.end`: a peer closed the connection.

## Span status and `error.type`

| Case | Status | `error.type` |
|---|---|---|
| Key proxy: response status below 400 | Unset | Absent |
| Key proxy: response status 400 or above from the model service | `ERROR` | `http_STATUS`, as `nobby_harness.model` writes it |
| Key proxy: the model service did not respond | `ERROR` | `no-response` |
| Key proxy: the connection to the agent or to the model service failed after the response began | `ERROR` | The class name of the failure, such as `BrokenPipeError` |
| Key proxy: a request refused after it is read | `ERROR` | The refusal kind in `key_proxy.py`: `daily-limit-exceeded`, `concurrency-limit-exceeded`, `wrong-service`, `token-of-another-agent`, `missing-token`, `invalid-token`, `no-service`, `path-not-allowed`, `framing`, `body-too-large`, `bad-request` |
| Egress proxy: `allowed` or `watched` | Unset | Absent |
| Egress proxy: `refused` | `ERROR` | The refusal reason in `host_proxy.py`, such as `host-not-allowed` or `no-answer` |
| Either service: stopped by `SIGTERM` with the request or connection in progress | Unset | Absent. The span has `nobby.end=service-stopped` |

The span of a refusal by the key proxy has `nobby.key_proxy.refused=true`, so that HTTP 429
from the key proxy's own limit and HTTP 429 from the model service are distinct on the span
as well as by `error.type`.

### Limit on spans for refusals

For each agent and each service: at most 16 spans for refusals in 10 s (`KINDS` and `TELL`
in both modules). A refusal above the limit has no span. Each service writes one journald
entry per interval and agent with the count of refusals that had no span.

A connection refused by the key proxy at accept, before a request is read (`unidentified`,
`no-agent-unit`, `no-token`, `connection-limit-exceeded`), has no span. Its counted journald
entry is unchanged.

## When a span is sent

- The key proxy: when the response ends, or the request is refused.
- The egress proxy: when the connection closes, or the request is refused.
- On `SIGTERM`, each service ends the spans of its requests and connections in progress
  with `nobby.end=service-stopped` and sends them before it exits. The key proxy's sender
  has 3 s for what is queued (`STOP` in `key_proxy.py`).

## Sender: `nobby_harness/harness_spans.py`

New module, used by both services. `nobby_harness/otel.py` is not used: it holds the trace
of one process's run.

| Property | Value |
|---|---|
| Destination | `POST /v1/traces`, OTLP/JSON, on `/run/nobby-telemetry/harness.sock` |
| Queue | At most 1,024 spans. On overflow the oldest span is dropped |
| Thread | One, apart from every request thread. A request never waits for a send |
| Batch | At most 64 spans in one request |
| Timeout of one send | 2 s |
| Retry | None. A request that is not answered 200 is dropped |
| Report | One journald entry per 60 s with the count of spans dropped, when it is not 0 |
| Telemetry proxy not running | Spans are dropped and counted. No request of an agent fails or is delayed |

## Admission on `/run/nobby-telemetry/harness.sock`

Decision 18 of `design/agent-identity.md`, built with this feature.

| Item | Release 0.8.4.1 | With this feature |
|---|---|---|
| `/run/nobby-telemetry` | Mode 0700 | Mode 0755 |
| `harness.sock` | Reachable by UID 0 only | Mode 0666 |
| Accepted peer | UID 0, from `SO_PEERCRED` | UID 0, or a peer whose unit from `peer.of()` is `nobby-key-proxy.service` or `nobby-host-proxy.service` |
| Any other peer | Not applicable | The connection is closed before a request is read, and counted |
| A peer whose unit cannot be determined | Not applicable | The same |

The telemetry proxy does not compare `gen_ai.agent.name` on a span from this socket with the
sender's unit: the two services state the name of the agent whose request they served.

The sandbox gives an agent an empty `/run`, so the socket has no path in an agent's view.

`sudo nobby check` prints one line with the count of connections closed today on the
socket (`NOBBY_TELEMETRY=not-admitted`). It does not change the exit status: any process on
the host outside a sandbox can connect to a socket of mode 0666.

## `nobby telemetry list` and `nobby telemetry show AGENT`

Changes to `nobby_harness/telemetry_read.py`.

| Rule | Behavior |
|---|---|
| Token totals | Two `chat` spans of one agent with the same `gen_ai.response.id` are counted once: from the first span with `nobby.source=harness` that has a token count, else from the first span that has one. The spans can be in two traces |
| The key proxy's span has the ID and no token count | The agent's own span is counted. A streamed `openai-chat` response can have no usage |
| An agent's `chat` span with no `gen_ai.response.id` | Not counted when a `chat` span of the key proxy for the same agent has the same token counts in and out, begins at most 2 s before it and ends at most 2 s after it. Each span of the key proxy is matched with one span at most, and not with a span it shares a response ID with (decision 9) |
| Any other `chat` span with no `gen_ai.response.id` | Counted |
| A trace of one span with `nobby.source=harness` whose name is not `invoke_agent NAME` | Not listed under traces. Not counted in `TRACES` or `FAILED`. Its tokens are counted |
| `show`, text | Those spans are printed after the traces, grouped by `nobby.run_id`, latest first: the latest 50, and one line with the count of the rest and the `journalctl` command for all |
| `show`, text, a span from the egress proxy | `HOST:PORT` is printed after the span's name, in the span tree too |
| `show --json` | Those spans are in the section `proxy_spans`: `truncated` (boolean) and `spans`, at most 500, latest first, within the limit of 5,000 spans. Each is a span object with `trace_id` |
| `show --json`, `tokens_in` and `tokens_out` of a trace | Counted by the rules above. A trace whose calls are each counted from the key proxy's span in another trace has 0 |
| `LAST` in `list` | Includes those spans |
| A span from either service in a trace with other spans | Printed in the span tree |

Schema 1 of `nobby telemetry show AGENT --json` (`design/desktop.md`) is in no release. Its
span object gains three fields, `null` where a span has no value:

| Field | Source |
|---|---|
| `server_address` | `server.address` |
| `server_port` | `server.port` |
| `run_id` | `nobby.run_id` |

`nobby_harness.model.ask` and the Hermes Agent plugin (`plugins/hermes/__init__.py`) send
`gen_ai.response.id`. Neither does in release 0.8.4.1.

- The value is sent when it is text of 1 to 256 characters with no control character
  (`otel._response_id`).
- The plugin takes it from the `response` argument of Hermes Agent's `post_api_request`
  hook: the key `id` of a dict, or the attribute `id` of an object. Hermes Agent 0.15.2
  passes the response object there. Hermes Agent 0.23.5 passes a dict with the model, the
  finish reason, the message and the usage, and no ID (`agent/api_request_hooks.py`,
  `_api_response_payload_for_hook`); its `api_request_id` is `TURN:api:N`, its own count.
  With 0.23.5 the plugin's `chat` span has no `gen_ai.response.id`
  (`trials/proxy-spans.md`), and the call is counted once by the rule for a span with no
  ID.
- The older senders `claude_call` and `local_call` send no `gen_ai.response.id`. The same
  rule applies to their spans.
- A match without the ID is wrong in one case: two calls of one agent with the same token
  counts at the same time, of which one did not pass through the key proxy. Both are then
  counted as one.

## Threats not mitigated

- In a backend, a model call that has the agent's own `chat` span and the key proxy's is
  two spans with `gen_ai.usage.*`. `nobby telemetry list` counts it once; a query in a
  backend counts it twice unless it filters on `nobby.source`. Decision 3 put the counts
  under the GenAI names on both spans.
- The parent span is the agent's claim. An agent can send a `traceparent` header that puts
  the key proxy's span for its request in any trace. `gen_ai.agent.name` and `nobby.run_id`
  on that span are not the agent's to set.
- The usage reader parses bytes that the model service sent and that an agent's prompt can
  influence, in the process that holds the API keys.
- A span states that a request reached the key proxy or the egress proxy. A request an agent
  sends by a route that passes neither has no span. An agent with no egress allowlist is not
  required to use the egress proxy (`private-network.md`).
- With a backend selected, `server.address` of every connection of every agent is sent to
  the backend.
- With another program on TCP port 4318, the telemetry proxy does not run, and both services
  drop their spans.

## Not implemented

- `gen_ai.request.model` on the key proxy's span.
- Token counts for a streamed OpenAI chat response whose request did not ask for usage.
- A span for a connection or request in progress when a service is killed by `SIGKILL` or an
  OOM kill.
- A span, or any record, for a connection while it is open. A command that lists open
  connections.
- A span for a connection refused by the key proxy at accept.
- Retry of a span the telemetry proxy did not accept.
- A command for `usage_off`. It is a setting in a file.
- Time to first token on the key proxy's span
  ([#39](https://github.com/dendrobates/nobby-agents-harness/issues/39)).
- One `error.type` vocabulary for all spans
  ([#45](https://github.com/dendrobates/nobby-agents-harness/issues/45)).

## Design decisions

2026-12-19, taken by the maintainer:

1. The key proxy reads the usage fields of each response, on by default, with a setting for
   each model service that turns the reader off. Token counts that the agent did not report
   are required for accounting for each agent, and exist only in the response.
2. Trace ID and parent as in "Trace ID and parent span". A run of a daemon agent lasts
   days and its run span is sent when the unit stops, so its spans are not put in the run's
   trace. This supersedes the comment of 2026-12-07 on the issue.
3. Token counts are under the `gen_ai.usage.*` names on the key proxy's span and on the
   agent's own span, distinguished by `nobby.source`. Names of the harness's own were
   rejected: an agent that sends no spans would have no token counts in a view built on the
   GenAI attribute names.
4. `nobby_harness.model.ask` and the Hermes Agent plugin send `gen_ai.response.id`, and a
   `chat` span without it is counted. Totals from the key proxy's spans alone were rejected:
   they omit a model service the agent reaches without the key proxy.
5. A request refused after it is read has a span, under a limit for each agent and service.
   No limit was rejected: journald's rate limit for the telemetry proxy and its export queue
   are shared by all agents
   ([#62](https://github.com/dendrobates/nobby-agents-harness/issues/62),
   [#50](https://github.com/dendrobates/nobby-agents-harness/issues/50)).
6. A span is sent when its request or connection ends, and at `SIGTERM`. A span at the open
   of a connection was rejected: two spans for each connection.
7. A trace of one span from either service is presented apart from traces, and schema 1
   gains `server_address`, `server_port` and `run_id` before it is released.

2026-12-19, taken by the maintainer after the run with Hermes Agent 0.23.5, whose plugin
hook has no response ID:

9. An agent's `chat` span with no `gen_ai.response.id` is matched with a `chat` span of the
   key proxy by agent, token counts and time, and is then not counted. Rejected: counting
   only the key proxy's spans for an agent that has any, which omits a model service the
   agent reaches without the key proxy; and leaving each such call counted twice.

2026-12-11, in `design/agent-identity.md`:

8. `harness.sock` accepts a peer with UID 0 or whose unit is one of the two services
   (decision 18 there). Both services take the agent's name and the run ID from `peer.of()`.

## Unresolved design decisions

None.

## Implementation steps

1. Admission on `harness.sock`, `nobby_harness/harness_spans.py`, and a run under each
   service's unit settings on Ubuntu 26.04 and Ubuntu 26.10: the run ID and the mode of an
   agent unit read by each service's user. Built.
2. The key proxy's span without the usage reader: trace ID and parent, refusals and their
   limit, `SIGTERM`. Built.
3. The usage reader in `nobby_harness/usage.py`, `anthropic_messages.py` and
   `openai_chat.py`, streamed and not, and `usage_off`. Built.
4. The egress proxy's span. Built.
5. `gen_ai.response.id` in `nobby_harness.model.ask` and the Hermes Agent plugin; the
   changes to `telemetry_read.py`; schema 1. Built.
6. `telemetry.md`, `key-proxy.md`, `private-network.md`, `threat-model.md`, `desktop.md`,
   the man pages, the release notes, and the line of `nobby check`. Written.

## Test coverage

Run on 2026-12-19 in two virtual machines, Ubuntu 26.04.1 (systemd 259) and Ubuntu 26.10
(systemd 261), as root, with the modules of implementation step 1 copied over the released
0.8.4 packages (`trials/proxy-spans.md`): the modes of `/run/nobby-telemetry` and
`harness.sock`; one span sent with `harness_spans.Sender` from the unit of each service,
stored with `NOBBY_SOURCE=harness`; a connection reset for a login session, for transient
units as `nobody` and as `nobby-keys`, and for a transient unit named
`nobby-key-proxy-2.service`; no path to the socket inside an agent's sandbox; the run span
from UID 0 still stored; the run ID and the `ExecStart` property of a daemon and a
scheduled agent unit read by each service's unit.

Run on 2026-12-19 in the same two machines, with the modules of implementation step 2 and a
mock model service on the machine's loopback (`trials/proxy-spans.md`): the key proxy's span
for requests of a scheduled agent unit, of `nobby run NAME` and of a daemon agent
unit; a request with a `traceparent` header, and the three headers absent at the model
service; a status of 400 from the model service; a refused request; 40 refusals in under
10 s, with 16 spans and a count of 24; `systemctl stop` with a request in progress; a unit
with `NOBBY_OTEL=off`.

Run on 2026-12-19 for implementation step 3 (`trials/proxy-spans.md`). Eight response bodies
were received from three model services, one request each: a hosted service in the
`anthropic-messages` format, a hosted service in the `openai-chat` format, and a model
server on one machine in the `openai-chat` format, streamed and not. `usage.Reader` gave the
same attributes for each body fed whole and in chunks of 1 and 13 bytes. Those bodies, with
identifiers replaced, are in `tests/test_usage.py`. In the two virtual machines, with the
mock model service: the token counts, model, ID and finish reason on the span of a JSON
response and of a streamed response; `nobby telemetry show` and `nobby telemetry list` with
those counts; a 4 MiB response with the reader and with `usage_off`; `nobby keys add`
keeping `usage_off`; and a `usage_off` name that is not served.

Not run for step 3: a request of an agent to a hosted model service through the key proxy.
The hosted services' bodies were read by `usage.Reader` outside the key proxy.

Covered by offline tests only (`tests/test_usage.py`): 400 generated JSON documents compared
with `json.loads` at four chunk sizes; a document cut short at every byte; text in a string
that has the form of the usage fields; documents that are not JSON; each limit.

Covered by offline tests only (`tests/test_harness_spans.py`,
`tests/test_telemetry_proxy.py`, `tests/test_key_proxy.py`): the queue's overflow, a request
not answered 200, a send with no answer, `close()`, a peer whose unit cannot be determined,
a unit whose `ExecStart` cannot be read, the transient unit of `nobby run NAME -- COMMAND`,
a model service that does not respond, and a `traceparent` header that is not valid.

Run on 2026-12-19 for implementation step 4 (`trials/proxy-spans.md`), in the two virtual
machines, with a server on the same machine as the host, listed by its address: a tunnel, a
plain request and a refused host of a scheduled agent unit, each span under the run span and
printed by `nobby telemetry show`; two tunnels of a daemon agent unit, each span the
root of its own trace; 40 refusals, 16 spans and one line with the count 24; a host removed
from the allowlist while a tunnel is open, `nobby.end=no-longer-allowed`; `systemctl stop`
with a tunnel open, `nobby.end=service-stopped`; and a unit with `NOBBY_OTEL=off`, no span.

Not run for step 4: a host on another machine, a name that is resolved, `watched`, `silent`,
and a host that does not accept the connection. Those are covered by offline tests only
(`tests/test_host_proxy.py`, class `Spans`), with the verdict `watched`, the request body's
bytes, a URL that names no host, and the telemetry proxy's own allowlist.

Run on 2026-12-19 for implementation step 5 (`trials/proxy-spans.md`), in the two virtual
machines, with the mock model service giving each response its own ID: a scheduled and a
daemon agent unit each made two model calls through the key proxy and sent a span of
its own for each with the response's ID through `nobby_harness.otel.span`. Eight `chat`
spans were stored; `nobby telemetry list` printed 24 tokens in and 6 out for each agent,
and one trace for the daemon agent. `nobby telemetry show` printed the daemon
agent's four spans from the two services after its trace, by run ID, and `--json` returned
them in `proxy_spans`.

Not run for step 5: `nobby_harness.model.ask` inside an agent unit, and Hermes Agent. The
response ID from `model.ask` and from the plugin is covered by offline tests only
(`tests/test_model.py`, `tests/test_hermes_plugin.py`), as are the limits of 50 and 500
(`tests/test_telemetry_read.py`, class `ProxySpans`).

Implementation step 6
changed documents, and one line of `nobby check` that an offline test covers
(`tests/test_telemetry_read.py`); nothing of it was run in a virtual machine.

Run on 2026-12-19 (`trials/proxy-spans.md`): a test build of commit `d64b3b3` with lintian,
no error and no warning; and the upgrade from the package files of release 0.8.4.1 in two
new virtual machines. After the upgrade the key proxy and the egress proxy run the code of
0.8.4.1 and send no span until they are restarted: the package does not restart them
(`releases/0.8.5.md`, "Read before upgrading").

Run on 2026-12-19 (`trials/proxy-spans.md`), in one virtual machine, Ubuntu 26.04.1, with
the test build installed: one turn of Hermes Agent 0.23.5 with the plugin, model service
`deepseek`, and one turn of OpenClaw, model service `anthropic`, each through the key proxy
with a streamed response; and from inside the unit of Hermes Agent, a host on another
machine that is on its allowlist and one that is not. The key proxy's spans had the token
counts, the model, the ID and the finish reason of each response. The plugin's spans had no
response ID, and `nobby telemetry list` printed twice the token counts of the two calls the
plugin reported. With decision 9 built, the same stored spans gave each call once.

Not run:

- A non-streamed response of a hosted model service through the key proxy. Its body was
  read by `usage.Reader` outside the key proxy.
- A local model server through the key proxy.
- A request over the daily limit, and 1,000 refusals in 10 s from one agent with a second
  agent's spans stored in the same interval.
- Hermes Agent and OpenClaw on Ubuntu 26.10.

Run on 2026-12-19 (`trials/proxy-spans.md`), in the same virtual machine: export to
Honeycomb, environment `harness-trials`, with one new turn of Hermes Agent 0.23.5, and
decision 9 in the installed module. `nobby telemetry list` printed 22,724 tokens in and 127
out, the sum of the three calls. In Honeycomb the same turn summed to 45,171 and 239 over
all spans, 22,724 and 127 with `nobby.source = harness`, and 22,447 and 112 over the spans
with no `nobby.source`. A backend counts a call with two spans twice unless the query
filters on `nobby.source` (`telemetry.md`).
