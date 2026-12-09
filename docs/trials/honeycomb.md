# Telemetry into a hosted backend: trial record

The dated runs behind what `telemetry.md` and `design/telemetry-delivery.md` say about a
hosted backend: what was tested, on what, and what was not. The text below is as it was
written at the time of each run.

The backend is Honeycomb, the real service, in an environment made for these trials. Its
ingest key was in one file in the virtual machine, readable by root only.

## Test results

2026-12-07, one virtual machine, Ubuntu 26.04.1, amd64, a test build of 0.8.2.

### The harness's own spans, forwarded unchanged

A Python agent recorded with `nobby_harness.otel`: a step, a step inside it named with
`operation='retrieval'`, a note, and a step that raised. A listener on `127.0.0.1:4318` kept
each request as the harness sent it. Each body was then posted to the backend's
`/v1/traces` with two headers, `Content-Type: application/json` and the key. Nothing in a
body was changed.

| Check | Result |
|---|---|
| Requests the harness made | 5, one for each span |
| The backend's answer | 200 for each |
| Spans stored | 5, in one trace, in a dataset named for the service, `agents` |
| Shape | `invoke_agent` as the root, three children, one span under the first step |
| Attributes | `gen_ai.agent.name`, `gen_ai.conversation.id` and `gen_ai.operation.name` as sent |
| The step that raised | An error, with the exception's name as its message |
| The run | An error, with no message |

### Hermes Agent with the plugin

Hermes Agent 0.23.5, adopted with `--kind hermes`, with an egress allowlist, its model calls
through the key proxy to a hosted model. `sudo nobby telemetry on hermes` while it was
stopped, then started. A mock forwarder on `127.0.0.1:4318` answered each request at
once and sent it on to the backend unchanged, with the key added. It is not part of the
harness. It does what `nobby telemetry export` is designed to do.

Four turns were given: one with no tool call, one with one, one with two, and one whose
tool call failed.

| Check | Result |
|---|---|
| Requests | 15, one for each span, 24,115 bytes in all |
| The backend's answer | 200 for each; the slowest send took 0.21 seconds |
| Traces | 4, one for each turn, each with an `invoke_agent` root |
| Model calls | 7 `chat` spans, each with the provider, the model and both token counts |
| Tool calls | 4 `execute_tool` spans, each with the tool's name and the call's id |
| The failed tool call | An error, with the message `tool_error`. Its turn is not an error |
| Content | A marker word in a prompt was in no request |

The backend's agent views showed 5 conversations, 2 agents, 1 tool and 78,914 tokens, and
an estimated cost for the hosted model. It added the tokens up from the `chat` spans.

Each model call sent about 11,100 input tokens, also for a question of one sentence. That
is Hermes Agent's own prompt.

Afterwards `sudo nobby telemetry off hermes` was run. The agent's unit and its settings
were as before the run.

## Defects found

- The agent directory listed the agent twice, once with its model and once with none. The
  second row matched the tool calls, which carry no model ([#38](https://github.com/dendrobates/nobby-agents-harness/issues/38)).
- Two panels for the time to first token were empty. No span carries it ([#39](https://github.com/dendrobates/nobby-agents-harness/issues/39)).
- Every span was a request of its own ([#40](https://github.com/dendrobates/nobby-agents-harness/issues/40)).
- Every agent's spans went to one dataset, `agents` ([#41](https://github.com/dendrobates/nobby-agents-harness/issues/41)).
- A turn's `invoke_agent` span has no token totals ([#42](https://github.com/dendrobates/nobby-agents-harness/issues/42)).

## Not tested

- The telemetry proxy. It is not built.
- A `claude -p` child's spans, which are protobuf.
- Logs and metrics.
- A conversation of several turns in one trace. Each turn here was a conversation of its own.
- A turn cut off by a stop ([#33](https://github.com/dendrobates/nobby-agents-harness/issues/33)), as the backend shows it.
- An OpenTelemetry Collector between the harness and the backend.
- Any other backend, and any other machine.
