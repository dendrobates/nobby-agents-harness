# Telemetry: `nobby-telemetry-proxy.service`, `nobby telemetry` and `nobby_harness.otel`

Spans are OTLP/HTTP with the attribute names of the OpenTelemetry GenAI semantic
conventions. Specification: `design/telemetry-delivery.md` (storage and export) and
`design/run-span.md` (the run span).

Terms used here:

- Owner: the person who administers the host.
- Agent unit: a systemd unit named `agent-NAME.service`.
- Sandbox: the bubblewrap sandbox that `libexec/sandbox` starts an agent in.
- Backend: an OTLP/HTTP endpoint that `nobby-telemetry-proxy.service` forwards to.

## Storage: `nobby-telemetry-proxy.service`

The package enables and starts `nobby-telemetry-proxy.service` at install. It listens on
`127.0.0.1:4318` and writes one journald entry for each span in an OTLP/JSON
`POST /v1/traces` request. With no backend selected it opens no connection to another host.

Each entry has the span's IDs, name, times and status as `NOBBY_*` fields, each span
attribute as a `SPAN_<KEY>` field, each resource attribute as a `RESOURCE_<KEY>` field, and
the span in `NOBBY_SPAN_JSON`: as received, with the attributes the telemetry proxy adds to
its resource. Field list and limits:
`design/telemetry-delivery.md`, "journald entry format".

Disable: `sudo systemctl disable --now nobby-telemetry-proxy.service`.

## Verification of `gen_ai.agent.name` against the sender's unit

`nobby-telemetry-proxy.service` reads the systemd unit of the sender of each connection from
the kernel (`nobby_harness/peer.py`) and compares it with every `gen_ai.agent.name` in a
request: traces, logs and metrics, as OTLP/JSON and as OTLP/protobuf
(`design/agent-identity.md`).

| Sender's unit | `gen_ai.agent.name` | Result |
|---|---|---|
| `agent-NAME.service`, or the transient unit of `nobby run NAME` | NAME, or absent | 200. The entry has `NOBBY_AGENT=NAME` and `NOBBY_UNIT` |
| The same | Any other value | 400 |
| Any other unit, or no unit | The name of an installed agent | 400 |
| Any other unit, or no unit | Any other name, or absent | 200. The entry has no `NOBBY_UNIT` |

- An installed agent has a unit file `agent-NAME.service` in `/etc/systemd/system`,
  `/run/systemd/system` or `/usr/lib/systemd/system`.
- A request answered 400 is not stored and not forwarded. `nobby_harness.otel` and
  `nobby-agent` do not report the 400 to the agent.
- A unit whose `Environment=NOBBY_AGENT=` is not the NAME of the unit has the spans of its
  own process rejected. `sudo nobby check` names each such unit and exits with status 1.
- Rejected requests are reported in journald at most every 60 s: one entry for each pair of
  unit and name (`NOBBY_TELEMETRY=rejected`, `NOBBY_REJECTED_UNIT`, `NOBBY_REJECTED_NAME`,
  `NOBBY_REJECTED_COUNT`), for at most 16 pairs, and one entry with the count of the rest.
  `nobby telemetry list` and `sudo nobby check` print the sum. A count not yet reported is
  written when the service is stopped, which `nobby telemetry export` does to restart it.
- When the sender's unit cannot be determined, every request on that connection is answered
  503 and counted in an entry with `NOBBY_TELEMETRY=unidentified` and
  `NOBBY_UNIDENTIFIED_COUNT`. A client that closes its connection before the lookup is such
  a sender.
- At start the service looks up one connection of its own. When that fails it exits with
  status 4, and the unit is `failed` and is not restarted: `systemctl status
  nobby-telemetry-proxy.service` has the reason.
- OTLP/protobuf is read by `nobby_harness/otlp_protobuf.py`, which reads attribute keys and
  builds no message. The key is compared without case. A body that cannot be read is
  answered 400, in either encoding and for every signal.
- Only OTLP/JSON traces are stored. Every other accepted request is forwarded
  when a backend is selected.
- Not read: a key inside a map value of an attribute, and an attribute in a protobuf field
  that a version of OTLP later than 1.44.0 adds.
- Through release 0.8.5 the forwarded request was the body as received. From 0.8.6 a
  request from an agent unit is stored and forwarded with resource attributes added: see
  "Attributes the telemetry proxy adds".

### Attributes only the harness states

From release 0.8.6 a request from an agent unit that states one of nine attribute keys with
another value than the telemetry proxy has for that unit is answered 400, and is neither
stored nor forwarded (`design/span-context.md`, [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)).
They are the attributes the telemetry proxy adds itself.

| Key | The telemetry proxy's value |
|---|---|
| `nobby.unit` | `agent-NAME.service` of the sender |
| `nobby.run_id` | The invocation ID of the sender's unit |
| `nobby.version` | The harness's version |
| `nobby.agent.kind` | `NOBBY_AGENT_KIND` of the unit. No value when unset |
| `nobby.agent.mode` | How the unit runs, from what systemd has loaded (`design/agent-configuration.md`): `daemon`, `scheduled`, `triggered` or `manual`. Omitted when systemd gave no answer |
| `nobby.model.service` | The unit's model service names, joined with commas. No value when none |
| `nobby.network.limited` | `true` or `false` |
| `nobby.memory.max` | The unit's `MemoryMax` in bytes. No value when not set |
| `nobby.network.allowed_hosts` | The number of entries in the agent's egress allowlist. No value for an open network, and while `watch` allows every host |

- The key is compared on a resource, a scope, a span, a span event, a span link, a log
  record and a metric, as for `gen_ai.agent.name`.
- In OTLP/JSON a key is one of the nine when it is written to the same journald field. A
  field name has `_` for every character of the key that is not a letter or a digit, and no
  case, so `nobby-unit`, `Nobby_Unit` and `nobby/unit` are `nobby.unit`
  ([#88](https://github.com/dendrobates/nobby-agents-harness/issues/88)).
  Surrounding whitespace is ignored. In OTLP/protobuf the key is compared without case and
  surrounding whitespace only; an OTLP/protobuf span is not stored.
- The same value of the same type is accepted. `nobby_harness.otel` and the Hermes Agent
  plugin state `nobby.run_id` with the invocation ID.
- A key for which the telemetry proxy has no value may not be stated.
- In OTLP/protobuf a string is compared. A stated `nobby.network.limited`,
  `nobby.memory.max` or `nobby.network.allowed_hosts`, which are not strings, is rejected
  whatever its value.
- The values come from one `systemctl show` for each invocation ID of the unit, kept for the
  last 256. When that fails, or the kernel gives no invocation ID, the keys it would have
  given are not checked.
- A sender that is not in an agent unit is not checked for these keys.
- Rejections are reported as those for `gen_ai.agent.name` are, with `NOBBY_REJECTED_KEY` in
  place of `NOBBY_REJECTED_NAME`, and are in the same sum.
- One such attribute rejects every span of the request.

### The run span's IDs

The run span of one start of an agent unit has the invocation ID as its trace ID and the
first 16 hexadecimal digits of it as its span ID. An agent can read its own, and
`systemctl show` prints the invocation ID of any unit to any user. Only the harness sends a
run span, on its own socket.

From release 0.8.6 a traces request on TCP port 4318, as OTLP/JSON or OTLP/protobuf, that has
a span whose span ID is the first 16 hexadecimal digits of its own trace ID is answered 400
and neither stored nor forwarded
([#89](https://github.com/dendrobates/nobby-agents-harness/issues/89)). In OTLP/JSON the IDs are
compared without case and surrounding whitespace.

- The rule is the form of the IDs, and holds for every sender on that port and for the run
  of every unit: the sender's own unit, another agent's, a unit with no invocation ID from
  the kernel, a hand-written unit, and a process in no unit. No list of runs is kept.
- A span with a run's trace ID and another span ID is accepted: the spans of a scheduled
  agent's own process are in the run's trace, and an agent may continue another's trace.
- Two IDs chosen at random have this form once in 2^64 spans. Such a request is rejected
  with the others, and is counted.
- Rejections are reported as the others are, with `NOBBY_REJECTED_KEY=span_id`, and
  `NOBBY_REJECTED_UNIT` empty for a sender in no unit.
- Not enforced: a backend that also receives from another program. The rule is applied by
  `nobby-telemetry-proxy.service` to what it receives.
- When the harness's socket is absent while the telemetry proxy listens on the port,
  `run-span` sends the run span to the port (`nobby_harness/run_span.py`, "Transport"), and
  it is rejected by this rule and counted. The run then has no run span.
- Through release 0.8.5 such a span was stored before the run span, and `nobby telemetry
  show` printed it in place of the run span.

### The size of a request

A request body is at most 4 MiB, compressed and decompressed. From release 0.8.6
([#97](https://github.com/dendrobates/nobby-agents-harness/issues/97)):

- A traces request has at most 10,000 spans, in OTLP/JSON and in OTLP/protobuf. One with
  more is answered 413 and nothing of it is stored or forwarded. An OpenTelemetry SDK sends
  at most 512 spans in a request by default. Such requests are reported with the other
  rejections, with `NOBBY_REJECTED_KEY=spans`.
- The telemetry proxy reads and handles at most 4 MiB of request bodies at one time, of all
  senders together. A request that waits 10 seconds for its turn is answered 503; an OTLP
  sender sends it again. Those are counted in the `not-stored` entry.
- A gzip body is one complete gzip member. An OTLP/JSON body has no key twice in one
  object, and its object keys are in lowerCamelCase, as the OTLP specification has them:
  `resourceSpans`, not `resource_spans`. A request that is otherwise is answered 400.
  Through release 0.8.5 such a request was checked as one thing and forwarded to the backend
  as another.
- The body of a request has 10 seconds to arrive, however it is sent. A request whose body is
  not whole by then is ended and its connection is closed.
- Those limits are for port 4318, where agents send. The Unix domain socket where the harness
  sends its own spans (the run span, and the spans of the key proxy and the egress proxy) has
  limits of its own: a request of at most 1 MiB, 1 MiB of request bodies at one time, and 64
  connections. A sender on port 4318 takes none of them. Not enforced: one agent's requests
  can keep the 4 MiB of port 4318 in use, and other agents' requests then wait and are
  answered 503.
- Through release 0.8.5 one request of 4 MiB could take the telemetry proxy past its memory
  limit of 256 MB, and systemd then ended it for every agent.

### Attributes the telemetry proxy adds

From release 0.8.6, for a request from an agent unit, traces, logs or metrics, as OTLP/JSON
or OTLP/protobuf, the telemetry proxy appends to the attributes of each resource `gen_ai.agent.name`,
the NAME of the sender's unit, and the nine attributes of the table above, each with the
telemetry proxy's value. The journald entry is made from the request so changed, and it is
what is forwarded to a backend ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43),
[#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)).

- In the journald entry they are the fields `RESOURCE_GEN_AI_AGENT_NAME`,
  `RESOURCE_NOBBY_UNIT`, `RESOURCE_NOBBY_RUN_ID` and so on, and they are in the resource of
  `NOBBY_SPAN_JSON`. Each of those fields has the telemetry proxy's value, whatever the
  request's resource states under a key that is written to the same field.
- The entry also has `NOBBY_RUN_ID`, the invocation ID of the sender's unit. Like
  `NOBBY_UNIT` it is written from what the kernel reports and from no attribute. `nobby
  telemetry show AGENT --json` gives it as `run_id` of the span. For a span from an agent's
  process with no such field, `run_id` is `null`, whatever `nobby.run_id` the span states:
  that attribute is the agent's own statement. For a span the harness sent on its socket,
  `run_id` is the span's `nobby.run_id`.
- A value the telemetry proxy could not determine has no such guarantee: its field has what
  the request states, and with no invocation ID from the kernel `NOBBY_RUN_ID` is absent.
- An attribute with no value for the unit is not added. When `systemctl show` fails, the
  name, `nobby.unit`, `nobby.run_id` and `nobby.version` are added and the rest are not.
- A key the resource already states is not added a second time. A resource that is absent
  is created.
- For a run made with `nobby run NAME`, `nobby.unit` is `agent-NAME.service` and
  `nobby.run_id` is the invocation ID of the transient unit. The field `NOBBY_UNIT` of the
  entry is the transient unit's name, as before.
- A string is `stringValue`, `nobby.network.limited` is `boolValue`, and `nobby.memory.max`
  and `nobby.network.allowed_hosts` are `intValue`.
- OTLP/JSON: the forwarded body is the document written again as JSON: member order is
  kept, white space is not, and of two members with one name in an object the last is kept.
- OTLP/protobuf: `nobby_harness/otlp_protobuf.py` appends the encoded attributes to the
  bytes of each `Resource` and writes the lengths of the `Resource` and of the message that
  holds it again. Every other byte is copied, fields it does not know included. No message
  is built, and no list of the request's fields: for a body of 4 MiB at most 10 MB is
  allocated beyond the body. An OTLP/protobuf span is not stored
  ([#66](https://github.com/dendrobates/nobby-agents-harness/issues/66)), so for protobuf
  the attributes are in the forwarded request only.
- A gzip request is forwarded as gzip.
- A request with more than 1,024 resources is forwarded as received, and `NOBBY_SPAN_JSON`
  has it as received. The fields `RESOURCE_NOBBY_UNIT` and so on and `NOBBY_RUN_ID` of its
  entries have the telemetry proxy's values all the same. Such requests are counted in a
  journald entry with `NOBBY_TELEMETRY=not-added` and `NOBBY_NOT_ADDED_COUNT`.
- A request from a sender in no agent unit, and a request on
  `/run/nobby-telemetry/harness.sock`, are stored and forwarded as received.

`host.name` is added to the forwarded request only: see "Export to an OTLP/HTTP backend".

## Read stored spans

    nobby telemetry list [--since WHEN]
    nobby telemetry show AGENT [--since WHEN] [--json]

| `list` column | Definition |
|---|---|
| `AGENT` | `gen_ai.agent.name`. `-` for spans with none |
| `TRACES` | Distinct trace IDs. One run of a scheduled agent's unit is one trace. A daemon agent sends one trace per conversation or task |
| `FAILED` | Traces whose root span has status `error` |
| `TOKENS IN`, `TOKENS OUT` | Sums of `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` over spans other than `invoke_agent` spans. Two `chat` spans of one agent with the same `gen_ai.response.id` are counted once |
| `LAST` | Latest span end time. `?` when no span of the agent has a time, or when that time is outside the range `datetime.fromtimestamp()` accepts; `show` prints `?` for such a time |

- `show` prints the agent's traces, latest first, each as a span tree with duration, token
  counts, `failed: MESSAGE` and, on a span the harness sent, its sender: `sent by the
  harness` for the run span of `libexec/run-span`, `sent by the key proxy`, `sent by the
  egress proxy`.
- A model call through `nobby-key-proxy.service` has the key proxy's span and, when the
  agent sends one, the agent's own. Both are printed. The call is counted once when both
  have the same `gen_ai.response.id`: from the key proxy's span when it has a token count.
- When the agent's span has no `gen_ai.response.id`, the call is counted once when the two
  spans have the same token counts in and out and the key proxy's span lies within the time
  of the agent's, 2 s allowed at each end. Two calls of one agent with the same counts at
  the same time, one of them not through the key proxy, are counted as one.
- A run is the spans of one agent in one trace. Spans that another agent sends with the
  trace ID of a run are a run of that other agent, and are not in the first run or its
  sums. A span with no agent name is in the run of the one agent its trace has spans of.
- Two stored spans of a run with one span ID: when the harness sent one and not the other,
  the harness's is the span of the run, whichever was stored first. `show` prints one line
  with the count of the others and the `journalctl` command that prints both; `show
  --json` has the count as `displaced` of the trace
  ([#89](https://github.com/dendrobates/nobby-agents-harness/issues/89)). Two from the same
  sender are one span sent twice, and the first is kept.
- A request of a daemon agent through the key proxy or the egress proxy is a trace of
  one span. `list` does not count it under `TRACES` or `FAILED` and counts its tokens.
  `show` prints the latest 50 after the traces, by run ID, and one line with the count of
  the rest. `show --json` returns at most 500 in the section `proxy_spans`.
- `show --json` has the section `totals`: the agent's tokens in and out for the time read,
  each model call counted once, the numbers `list` prints. A trace's `tokens_in` and
  `tokens_out` are the sums of what its own spans state.
- A span from the egress proxy is printed with its host and port: `CONNECT HOST:PORT`.
- `--since` takes a `journalctl --since` value. Default: `today`.
- Both read the system journal. Run them as root or as a member of `adm` or
  `systemd-journal`. Any other user gets exit status 1.
- Both read at most 50,000 journal entries, the latest: `list` of every agent, `show` of the
  agent named. When the journal holds more for the time asked, both print one line that
  says so.
- `show AGENT --json` has the section `telemetry_proxy`: the `ActiveState` of
  `nobby-telemetry-proxy.service` and, when it is not `active`, whether a program listens on
  its port and that program's name. The text form prints the same fact as one line.
- `show AGENT --json` prints one JSON document (`design/desktop.md`): the agent's traces of
  the last 24 hours unless `--since` is given, at most 100 traces and 5,000 spans. The oldest
  traces are dropped whole. One trace that alone has more spans is returned with its latest
  spans, the run span and its first root span, and `spans_left_out` states how many are not
  returned; `journalctl NOBBY_TRACE_ID=ID` prints every span of a trace. Each span
  has `provenance`: `harness` for the run span and the spans of the key proxy and the
  egress proxy, which `sender` tells apart (`run_span`, `key_proxy`, `egress_proxy`),
  `agent_unit` for a span received from a
  process in that agent's unit, `unverified` for any other. A user who cannot read the
  system journal gets a document with `status` `partial` and exit status 0.
- When journald's rate limit suppresses entries of `nobby-telemetry-proxy.service`, both
  commands print the number of suppressed entries. The spans in them are not stored.
  journald writes that number with the first entry it accepts from the unit after the
  rate-limit interval ends. Until the unit writes that entry, the number is not in the
  journal and neither command prints it.

Other queries are `journalctl` field matches:

    journalctl NOBBY_TELEMETRY=span NOBBY_AGENT=NAME
    journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=oom-kill
    journalctl NOBBY_TRACE_ID=ID -o json

`sudo nobby check` prints one telemetry line: whether `nobby-telemetry-proxy.service` is
active, the number of spans stored today, the selected backend, and the number of entries
journald's rate limit suppressed today. It prints one more line for the requests rejected
today for their agent name, one for the requests refused today because the sender's unit was
not determined, one for the connections closed today on `/run/nobby-telemetry/harness.sock`
because their peer is neither root, `nobby-key-proxy.service` nor
`nobby-host-proxy.service`, and one for each agent unit whose `NOBBY_AGENT` is not the NAME
of the unit. Only the last changes the exit status. Any process on the host can connect to
that socket and cause the count. A process the socket does not admit cannot send a span on
it.

## Export to an OTLP/HTTP backend

    sudo nobby telemetry export honeycomb [--no-host-name]
    sudo nobby telemetry export NAME --address URL [--header HEADER] [--no-host-name]
    nobby telemetry export
    sudo nobby telemetry export off

| Form | Effect |
|---|---|
| `export BACKEND` | Selects a backend that has a definition file. The package ships `honeycomb`. Prompts for the API key without echo |
| `export NAME --address URL` | Writes `/etc/nobby-agents/telemetry-backends/NAME.conf` and selects it. With `--header HEADER`, prompts for an API key and sends it in that header. Without, sends no key |
| `export` | Prints the selected backend and the definition files found |
| `export off` | Stops the export and removes the key. Spans are still stored |

After a backend is selected, `nobby-telemetry-proxy.service` also forwards every request it
answers with 200 to the backend, with the API key header added. The body is as received,
with the resource attributes of "Attributes the telemetry proxy adds" for a request from an
agent unit, and with `host.name`:

- `host.name`, the machine's host name when the service started, is added to each resource
  of a forwarded request that does not state it: a request from any sender, as OTLP/JSON or
  OTLP/protobuf, and the run span and the spans of the key proxy and the egress proxy
  (`design/span-context.md`, decision 5, [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)).
- `--no-host-name` writes `host_name = no` to `[export]` in
  `/etc/nobby-agents/telemetry.conf`, and it is then not added. Selecting a backend again
  without the option removes that line.
- It is not in the journald entry, which has `_HOSTNAME`. With no backend selected nothing
  is forwarded, so the host name does not leave the machine.
- `nobby telemetry export`, with no argument, and `sudo nobby check` state whether it is
  added.
- Not added: to a request with more than 1,024 resources, and to a resource that states
  `host.name` itself, whatever the value.

- The API key is stored in `/etc/nobby-agents/private/telemetry-key` (root, 0600) and loaded
  into the unit as the systemd credential `telemetry-key`. It is in no agent's environment.
- When `nobby-telemetry-proxy.service` starts with a backend selected, it sends the backend
  one test request with the key and writes the result to the journal
  (`NOBBY_TELEMETRY=export-check`, `NOBBY_EXPORT_CHECK`, `NOBBY_EXPORT_STATUS`). The command
  restarts the service, waits for that entry and prints the result. A rejected key gives
  exit status 1. The command does not send the request itself:
  `nobby-host-proxy.service` serves the telemetry proxy's address to
  `nobby-telemetry-proxy.service` only.
- A backend on another host is reached through `nobby-host-proxy.service` (the egress
  proxy), with an egress allowlist of that host only.
- The spans of the key proxy and the egress proxy are exported with the rest. A model call
  that has the agent's own `chat` span and the key proxy's has both in the backend, and a
  sum of `gen_ai.usage.input_tokens` over all spans counts it twice. `nobby telemetry list`
  counts it once; a backend does not. In a backend, filter on `nobby.source`:

  | Filter | Sum |
  |---|---|
  | `nobby.source = harness` | Each call through the key proxy, once, with the counts the response stated. Omits a call that did not pass through the key proxy |
  | `nobby.source` does not exist | Each call the agent reported, once. Omits a call the agent did not report |
  | None | Each call that has both spans, twice |
- An OpenTelemetry Collector on the same host:
  `sudo nobby telemetry export NAME --address http://127.0.0.1:PORT`.
- Export queue: in memory, at most 1,024 requests and 32 MiB. On overflow the oldest request
  is dropped. One journald entry per 60 s reports drops and rejections
  (`NOBBY_TELEMETRY=not-exported`). The queue is lost on a restart of the service. There is
  no replay from journald.

## Spans sent with no code in the agent

| Span | Sent by | When |
|---|---|---|
| Run span, `invoke_agent NAME` | `libexec/run-span`, UID 0, outside the sandbox | Each time an agent unit stops, and after `sudo nobby run AGENT` |
| Model call, `chat MODEL` | `nobby_harness.model.ask`, and the older `claude_call` and `local_call` | Each call. Attributes: agent, model, provider, token counts, duration, outcome |
| Turn, model call, tool call | The Hermes Agent plugin | See "Hermes Agent plugin" |
| Request to a model service, `chat MODEL` or the HTTP method | `nobby-key-proxy.service`, outside the sandbox | Each request of an agent unit that the key proxy read |
| Connection to a host, `CONNECT` or the HTTP method | `nobby-host-proxy.service`, outside the sandbox | Each request of an agent unit with an egress allowlist, when the connection closes or is refused |

`nobby_harness.model.ask` and the Hermes Agent plugin send `gen_ai.response.id`, the ID the
model service gave its response. The plugin sends it when Hermes Agent passes the ID to its
hook. Hermes Agent 0.23.5 does not (`design/proxy-spans.md`). `claude_call` and `local_call`
do not send it.

## Spans from the key proxy and the egress proxy

Specification: `design/proxy-spans.md`. Both services send their spans to
`nobby-telemetry-proxy.service` on `/run/nobby-telemetry/harness.sock` with
`nobby.source=harness`. An agent's process cannot send that attribute.

| Attribute | Key proxy | Egress proxy |
|---|---|---|
| `gen_ai.agent.name`, `nobby.unit`, `nobby.run_id` | The unit of the connection's peer, from the kernel | The same |
| `server.address`, `server.port` | The model service's host and port | The host and port requested |
| `http.request.method` | The method | `CONNECT`, or the method of a plain HTTP request |
| `url.path`, `http.response.status_code`, `http.request.body.size`, `http.response.body.size` | The path without its query, the status the agent received, the sizes | Not sent |
| `gen_ai.operation.name`, `gen_ai.provider.name`, `nobby.model.service` | `chat` for a model call; the provider; the model service's name | Not sent |
| `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.*` | Read from the response of a model call | Not sent |
| `nobby.network.verdict`, `nobby.network.bytes_sent`, `nobby.network.bytes_received` | Not sent | `allowed`, `watched` or `refused`; the bytes relayed |
| `error.type` | `http_STATUS`, `no-response`, or the reason the key proxy refused | The reason the egress proxy refused |
| `nobby.end` | `service-stopped` | `no-longer-allowed`, `silent`, `service-stopped` |

- No span has a request body, a response body, a header, a query or a token.
- A scheduled agent's spans are in the run's trace, under the run span. A daemon
  agent's are each the root span of a trace of their own. A valid `traceparent` request
  header sets the trace and the parent of the key proxy's span.
- The key proxy does not forward `traceparent`, `tracestate` or `baggage` to the model
  service.
- A streamed response in the `openai-chat` format can have no usage: the span then has no
  token counts. A response that could not be read has `nobby.usage.unread=true`.
- `usage_off = SERVICE ...` in `[key-proxy]` of `/etc/nobby-agents/key-proxy.conf` stops the
  key proxy reading the responses of those model services (`key-proxy.md`).
- A refused request has a span with status `error`: at most 16 for each agent and service
  in 10 s. The rest are counted in one journald entry of the service,
  `agent=NAME spans-not-sent=refusal-limit n=COUNT`. A connection refused before a request
  is read has no span.
- An agent unit with `Environment=NOBBY_OTEL=off` has no span from either service. A unit
  with `Environment=NOBBY_OTEL=harness` has them: see "What `NOBBY_OTEL` in an agent unit
  leaves".
- A request can have no span: each service queues at most 1,024 spans and drops the oldest,
  and journald's rate limit can suppress the entry. No limit and no count of the key proxy
  or the egress proxy reads spans.

## Run span attributes

systemd starts `nobby-run-span-success@.service` or `nobby-run-span-failure@.service` when
an agent unit becomes `inactive` or `failed`. That unit runs `libexec/run-span`, which sends
one span for the run. The run span is the root span of the run's trace. It is sent for an
agent in any language and for a run ended by a signal, an OOM kill or a timeout.

| Attribute | Value |
|---|---|
| `gen_ai.operation.name` | `invoke_agent` |
| `gen_ai.agent.name` | `NOBBY_AGENT` from the unit's `Environment=`, else the unit name without `agent-` and `.service` |
| `gen_ai.conversation.id` | The trace ID |
| `nobby.run_id` | The invocation ID of the run, which is also the trace ID. The telemetry proxy adds the same attribute to every span the agent's own process sends in that run, and the key proxy and the egress proxy state it on theirs: one filter on it in a backend returns every span of the run |
| `error.type` | systemd's service result when it is not `success`: `exit-code`, `signal`, `oom-kill`, `timeout` and the other values of `$SERVICE_RESULT` in `systemd.exec(5)` |
| `process.exit.code` | The exit status, when the main process exited |
| `nobby.source` | `harness` |
| `nobby.version` | The package version |
| `nobby.unit` | The agent unit's name |
| `nobby.run.trigger` | `manual` on the run span of `sudo nobby run AGENT`. Omitted from every other run span |
| `nobby.agent.kind` | `NOBBY_AGENT_KIND` from the unit, such as `hermes`. Omitted when unset |
| `nobby.agent.mode` | How the unit runs, from what systemd has loaded (`design/agent-configuration.md`): `daemon`, `scheduled`, `triggered` or `manual`. Omitted when systemd gave no answer |
| `nobby.model.service` | The `--model NAME` arguments of `libexec/sandbox`, comma-separated. Omitted when none |
| `nobby.network.limited` | `true` when the unit has `IPAddressDeny=` set, else `false` |
| `nobby.network.allowed_hosts` | Number of entries in the agent's egress allowlist. Omitted when `nobby.network.limited` is `false`, and while `nobby network watch` allows every host |
| `nobby.memory.max` | `MemoryMax=` in bytes. Omitted when unset |
| `nobby.memory.peak` | `MemoryPeak` in bytes |
| `nobby.cpu.time` | `CPUUsageNSec` in seconds |
| `nobby.restarts` | `NRestarts` |
| `process.owner` | `User=` of the unit; `root` when unset |
| `nobby.settings.kind` | `started` when the mode, the model services, the network, the memory limit and the owner are those of the start record of the invocation: what the run was given. `loaded_after_run` when no start record was found and they were read from systemd after the run, and for a run by `sudo nobby run AGENT` |

- Span status is `ERROR` when the service result is not `success`. The status message is the
  result with the exit status or signal name: `oom-kill: signal KILL`.
- `nobby.memory.peak`, `nobby.cpu.time` and `nobby.restarts` are omitted when the unit no
  longer holds the invocation that ended, because it restarted or was unloaded.
- The unit's settings are those of the start record of the invocation, which the harness writes
  before each start of an agent's unit (`design/agent-configuration.md`). Without one they are
  read after the run ends, and `nobby.settings.kind` says which. `nobby.agent.kind` and the
  agent's name are read after the run in both cases.
- The settings the telemetry proxy adds to the spans of an agent's own process are read from
  systemd during the run, not from the start record, which only root reads.
- `nobby.source` is accepted only on the Unix domain socket
  `/run/nobby-telemetry/harness.sock`, from a peer with UID 0 or in the unit
  `nobby-key-proxy.service` or `nobby-host-proxy.service`. On TCP port 4318 an OTLP/JSON
  request with that attribute key gets HTTP 400. The journald entry has
  `NOBBY_SOURCE=harness`.
- `Environment=NOBBY_OTEL=off` in an agent unit disables the run span and all spans from
  `nobby_harness.otel` and `nobby-agent` for that unit. `Environment=NOBBY_OTEL=harness`
  disables the spans from `nobby_harness.otel` and `nobby-agent` and keeps the run span.

### What `NOBBY_OTEL` in an agent unit leaves

| Sender | Not set | `NOBBY_OTEL=harness` | `NOBBY_OTEL=off` |
|---|---|---|---|
| `nobby_harness.otel` and `nobby-agent`, in the agent's own process, and the variables they give a `claude -p` child | Sent | Not sent | Not sent |
| The run span | Sent | Sent | Not sent |
| The span of `nobby-key-proxy.service` and of `nobby-host-proxy.service` for each request | Sent | Sent | Not sent |
| `TRACEPARENT` in the sandbox of a scheduled agent | Set | Set | Not set |

- Any other value is as not set.
- The harness reads the value from the `Environment=` lines of the unit file and its
  drop-ins, which only root can write. The last assignment takes effect. A drop-in in
  `/etc/systemd/system/agent-NAME.service.d` sets it for a unit a package installed.
- With `harness` the journal has what the harness itself observed of the agent, which the
  agent cannot write or withhold, and nothing the agent's own process said through the
  harness library.
- Where it is reported, for `harness` and `off`
  ([#83](https://github.com/dendrobates/nobby-agents-harness/issues/83)):
  - `nobby show AGENT`: one line `spans`, with the file that sets it.
  - `nobby list`: one line under the table that names the agents.
  - `sudo nobby check`: one line for each such agent. The exit status is unchanged.
  - `nobby show AGENT --json`: in the section `telemetry`, `spans` (`all`, `harness`,
    `none`) and `spans_set_in` (the path of the file whose assignment takes effect, or
    `null`). `nobby list --json`: `spans` for each agent.
  - `nobby-desktop`: one row in the Activity view.

Not enforced

- `NOBBY_OTEL` does not stop an OpenTelemetry SDK in the agent's own process, and it does not
  stop the Hermes Agent plugin. Spans they send to TCP port 4318 are stored and forwarded as
  before. `nobby telemetry off AGENT` removes the plugin.
- A process in the sandbox can unset the variable for itself and call `nobby-agent`, which
  then sends. The run span and the proxies' spans do not depend on the agent's environment.

Not implemented

- A setting in `/etc/nobby-agents` that applies one value to every agent, or that an owner
  uses to override a packaged unit without a drop-in ([#83](https://github.com/dendrobates/nobby-agents-harness/issues/83)).
- `EnvironmentFile=` is not read for the report. systemd applies a value set there, and the
  commands above report `all`.

## Hermes Agent plugin

    sudo nobby telemetry on AGENT
    sudo nobby telemetry off AGENT

| Command | Effect |
|---|---|
| `on` | Copies the plugin into the agent's plugins directory, enables it with Hermes Agent's own command, grants the directory read-only in the agent unit, restarts the agent. For a stopped agent: the same, without a start |
| `off` | Reverses each step of `on` |

- `nobby adopt --kind hermes` runs `on` for a daemon agent. `--no-telemetry` skips it.
  `nobby remove` removes the plugin.
- Hermes Agent's own command is run in a transient unit with the agent's user, sandbox and
  environment, whether the agent is running or not (`design/agent-configuration.md`,
  decision 16).
- For an agent whose unit a package installed, `on` and `off` write the changed unit to
  `/etc/systemd/system` as a copy and change no file of the package. systemd then uses the
  copy, and an upgrade of the package no longer changes the agent's unit. Both paths are
  printed and the command asks before the plugin is copied, enabled or removed; `--yes`
  answers.
- `nobby list` and `nobby show AGENT` print the state: `on`, `off`, `partly`, or `-` for an
  agent kind with no plugin.

| Span | `gen_ai.operation.name` | Attributes |
|---|---|---|
| Turn | `invoke_agent` | IDs, duration, status |
| Model call | `chat` | Model, provider, token counts, duration, status |
| Tool call | `execute_tool` | Tool name, duration, status |

One conversation is one trace, with the attribute `nobby.run_id` set to the systemd
invocation ID of the run. No prompt, completion, tool argument or tool result is sent.

Limits:

- The plugin runs in the agent's process. Its spans are unverified.
- The agent cannot write the plugin's files. It can disable the plugin in its own settings;
  `nobby list` then prints `partly`.
- A turn interrupted by a stop sends no span
  ([#33](https://github.com/dendrobates/nobby-agents-harness/issues/33)).
- After a package upgrade the agent has the old copy. Run `on` again.

## Spans from agent code

Python:

    from nobby_harness import otel

    with otel.step('triage', messages=14) as s:
        ...
        s.set(kept=3)
    otel.note('skipped', reason='nothing-new')

Any language:

    nobby-agent step triage messages=14 -- ./triage.sh
    nobby-agent note skipped reason=nothing-new

| Call | Span | Exit status |
|---|---|---|
| `otel.step(NAME, **attrs)` | One span for the `with` block: duration, and status `error` with the exception's class name if the block raises | Not applicable |
| `otel.note(NAME, **attrs)` | One zero-duration span | Not applicable |
| `nobby-agent step NAME [k=v]... -- COMMAND` | One span for COMMAND: duration and exit status. Spans that COMMAND sends are children of it | COMMAND's |
| `nobby-agent note NAME [k=v]...` | One zero-duration span | Always 0 |

Attribute values are sent as given, truncated at 256 characters.

### `gen_ai.operation.name` on a step

A step has no `gen_ai.operation.name` unless the caller sets one:

    with otel.step('mailbox', operation='retrieval'):
        ...

    nobby-agent step mailbox operation=retrieval -- ./fetch.sh

The span is then named `retrieval mailbox`. Values defined by the GenAI semantic
conventions: `chat`, `create_agent`, `embeddings`, `execute_tool`, `generate_content`,
`invoke_agent`, `invoke_workflow`, `retrieval`, `text_completion`. Any other value matching
`[a-z_.]{1,64}` is sent as given. A value that does not match is dropped, and the span is
sent without the attribute.

A backend view that selects on `gen_ai.operation.name` omits a step that has none.

## Trace ID and parent span

| Case | Trace ID | Parent of a top-level step, note or model call |
|---|---|---|
| Agent unit, or `sudo nobby run AGENT` (`NOBBY_RUN_SPAN=1`) | The systemd invocation ID | The run span. Its span ID is the first 16 hex digits of the invocation ID |
| A unit with another name, a user unit, `nobby run AGENT -- COMMAND` (`NOBBY_RUN_SPAN=0`) | The systemd invocation ID | A root span `invoke_agent NAME` that `nobby_harness.otel` sends at process exit. No run span is sent |
| Outside systemd | One new trace ID per process | The same root span |

- `journalctl _SYSTEMD_INVOCATION_ID=<trace id>` prints the run's log.
- For a scheduled agent, `libexec/sandbox` sets `TRACEPARENT` (W3C Trace Context) to the
  run's trace ID and the run span's ID, unless the unit sets `TRACEPARENT`. An OpenTelemetry
  SDK that reads `TRACEPARENT` from the environment sends its spans as children of the run
  span.
- `TRACEPARENT` is not set for a daemon agent. Its run span is sent when the unit
  stops or restarts.
- `nobby_harness.otel` and `nobby-agent` do not read `TRACEPARENT`
  ([#59](https://github.com/dendrobates/nobby-agents-harness/issues/59)).

## Data never sent by `nobby_harness.otel`, `nobby-agent` and `libexec/run-span`

- No prompt, completion or other free text.
- A failure is an enumerated `error.type` (`timeout`, `auth`, `http_429`), never a message.
- An exception is its class name, never its text.
- `gen_ai.response.model` is sent only when the value has the form of a model name. A file
  path reported by a model server is not sent.

## Environment variables

Set in the agent unit with `Environment=`:

| Variable | Effect |
|---|---|
| `NOBBY_AGENT` | `gen_ai.agent.name` on spans from the agent's own process. Written by `nobby new` and `nobby adopt`. It must be the NAME of the unit `agent-NAME.service`: see "Verification of `gen_ai.agent.name` against the sender's unit" |
| `NOBBY_OTEL=off` | No spans from `nobby_harness.otel` and `nobby-agent`, no run span, and no span from the key proxy or the egress proxy |
| `NOBBY_OTEL=harness` | No spans from `nobby_harness.otel` and `nobby-agent`. The run span and the spans of the key proxy and the egress proxy are sent |
| `NOBBY_OTEL_ENDPOINT` | Full URL that replaces `http://127.0.0.1:4318/v1/traces` for spans from the agent's own process. The run span is not sent there: see "Not implemented" |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Base URL; `/v1/traces` is appended |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Full URL |
| `NOBBY_OTEL_SERVICE`, `OTEL_SERVICE_NAME` | `service.name`. Default `agents` |

Set by the harness, not by the owner:

| Variable | Set by | Value |
|---|---|---|
| `NOBBY_RUN_SPAN` | The drop-in `agent-.service.d/10-nobby-run-span.conf`, and `libexec/run-agent` | `1` when a run span is sent for the run. `0` in the command of `nobby run AGENT -- COMMAND` |
| `TRACEPARENT` | `libexec/sandbox`, for a scheduled agent | See "Trace ID and parent span" |

## Not implemented

- Retry in `nobby_harness.otel` and `nobby-agent`. An export has a 2 s timeout and never
  raises. A span not accepted in that time is dropped.
- OTLP/gRPC. `nobby_harness.otel` and `nobby-agent` send OTLP/JSON over HTTP and skip a gRPC
  endpoint.
- Storage of OTLP/protobuf traces, logs and metrics. `nobby-telemetry-proxy.service` answers
  200, counts them, and forwards them when a backend is selected. `nobby telemetry list` and
  `show` do not include them.
- `gen_ai.agent.name` in the forwarded copy of a span from the agent's own process when a
  hand-written unit does not set `NOBBY_AGENT`. The journald entry has `NOBBY_AGENT` from the
  sender's unit, and the run span has the name from the unit name
  ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)).
- Run span attributes on other spans. For a daemon agent, the spans of turns, model
  calls and tool calls are in other traces than the run span.
- The run span at an endpoint that an agent unit sets. A unit that sets `NOBBY_OTEL_ENDPOINT`,
  `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` sends the spans of its
  own process to that address, and `libexec/run-span` sends its run span to
  `nobby-telemetry-proxy.service`. The trace at that address has no root span. `nobby check`
  names each such unit. To send every span to another address, use `nobby telemetry export`
  ([#61](https://github.com/dendrobates/nobby-agents-harness/issues/61)).
- A run span on restart for a unit with `RestartMode=direct`, and a guaranteed run span at
  system shutdown. The run span requires systemd 251 or later.

Claude Code (`claude -p`) started with the environment from
`nobby_harness.otel.child_env()` sends OTLP/JSON, so its traces are stored under the agent's
name with their token counts. Its logs and metrics are not stored. Claude Code's
`~/.claude/settings.json` `env` block overrides the process environment: an exporter
protocol or endpoint set there replaces the values from `child_env()`.

When another process holds TCP port 4318, such as an OpenTelemetry Collector:

- `nobby-telemetry-proxy.service` exits with status 3 and stays `inactive`.
- That process receives every span, including the run span, which `libexec/run-span` then
  sends over TCP without `nobby.source`.
- Nothing is stored in journald, and `nobby telemetry list` prints no agents.
  `sudo nobby check` names the process.
- To store and forward: move the collector to another port and run
  `sudo nobby telemetry export NAME --address http://127.0.0.1:PORT`.

## Threats not mitigated

- An agent sending another agent's `gen_ai.agent.name` in a protobuf field that
  `nobby_harness/otlp_protobuf.py` does not inspect: one that a version of OTLP later than
  1.44.0 adds.
- A process in no agent's unit sending spans with a name that no installed agent has.
- A model service stating token counts or a model that are false: the key proxy's span has
  what the response states.
- A model call that does not pass through the key proxy, and a connection of an agent with
  no egress allowlist, have no span from the harness.
- An agent sending false spans about itself. Spans from the agent's process are unverified.
  The run span, the key proxy's span of each request and the egress proxy's span of each
  connection are sent from outside the sandbox.
- With a backend selected: an agent with an egress allowlist sending data to the owner's
  backend account in span attribute values.
- root and members of `adm` and `systemd-journal` reading span attribute values in the
  journal.

## Test coverage

Offline tests: `tests/test_telemetry.py`, `tests/test_telemetry_proxy.py`,
`tests/test_telemetry_export.py`, `tests/test_telemetry_read.py`, `tests/test_run_span.py`,
`tests/test_hermes_plugin.py`, `tests/test_telemetry_cli.py`.

Run as root in one virtual machine, Ubuntu 26.04.1, systemd 259:

- Storage, export to Honeycomb, `list`, `show` (`trials/telemetry-proxy.md`,
  `trials/honeycomb.md`).
- The run span for a Python agent, a shell agent, hand-written units, and runs ended by
  `SIGKILL`, an OOM kill and a timeout (`trials/run-span.md`).
- The Hermes Agent plugin with Hermes Agent 0.23.5: `on`, `off`, `adopt`, `remove`, for a
  running and a stopped agent, and its spans in Honeycomb (`trials/hermes-plugin.md`).

Run in two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10 with systemd 261
(`trials/agent-identity.md`): the check of `gen_ai.agent.name` against the sender's unit for
OTLP/JSON and OTLP/protobuf, with the OpenTelemetry SDK that Ubuntu packages; storage; the
run span; and export to a mock backend through the egress proxy.

Not tested: export to Honeycomb and the Hermes Agent plugin on Ubuntu 26.10; a user unit; an
OpenTelemetry SDK reading the `TRACEPARENT` that `libexec/sandbox` sets; any other version of
Hermes Agent.
