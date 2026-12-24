# What the harness knows, on every span an agent's own process sends

Status: draft for [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43) and
the rest of [#28](https://github.com/dendrobates/nobby-agents-harness/issues/28),
2026-12-21, for release 0.8.6. Implementation steps 1 to 4 are built: the values, the rule
for a stated key, the attributes on an OTLP/JSON and an OTLP/protobuf request, and
`host.name`. Step 5, the run on a machine with a backend, is recorded in
`trials/span-context.md`. No decision is unresolved.

"Port 4318" is TCP 127.0.0.1:4318 of `nobby-telemetry-proxy.service`, where an agent's own
process sends OTLP/HTTP. "The sender's unit" is the systemd unit of the process at the other
end of a connection, which the telemetry proxy reads from the kernel
(`agent-identity.md`). "Forwarded copy" is the request the telemetry proxy sends to the
backend of `nobby telemetry export`.

## Behavior in release 0.8.5

- The run span has the attributes of decision 5 of `run-span.md`: `nobby.version`,
  `nobby.unit`, `nobby.agent.kind`, `nobby.agent.mode`, `nobby.model.service`,
  `nobby.network.limited` and others. The spans of the key proxy and the egress proxy have
  `gen_ai.agent.name`, `nobby.unit` and `nobby.run_id`.
- A span from an agent's own process has what that process states. The telemetry proxy
  verifies `gen_ai.agent.name` against the sender's unit and refuses `nobby.source`. It
  forwards the request body as received (`agent-identity.md`, decision 32).
- The journald entry of such a span has `NOBBY_AGENT` and `NOBBY_UNIT` from the sender's
  unit. The forwarded copy does not.

Two consequences in a backend:

1. A span of a hand-written unit that sets no `NOBBY_AGENT` has no `gen_ai.agent.name`
   ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)).
2. For a daemon agent, a turn, a model call and a tool call are in other traces than the run
   span. No query on them can filter by the agent's kind, its mode, its model service or
   whether its network is limited, and a span of an agent's own OpenTelemetry SDK has no
   `nobby.run_id` to find the run by.

## Behavior in release 0.8.6

For each request on port 4318 from an agent unit, the telemetry proxy adds resource
attributes to every resource of the request, for traces, logs and metrics, in OTLP/JSON and
OTLP/protobuf. The journald entry and the forwarded copy both have them.

### Attributes added to each resource

| Attribute | Value | Source |
|---|---|---|
| `gen_ai.agent.name` | NAME of `agent-NAME.service` | The sender's unit. Added to a resource that does not state it |
| `nobby.unit` | `agent-NAME.service` | The sender's unit |
| `nobby.run_id` | The invocation ID of this start of the unit, 32 hexadecimal digits. Omitted when the kernel gives none | The sender's control group |
| `nobby.version` | The harness's version | The package |
| `nobby.agent.kind` | `NOBBY_AGENT_KIND` of the unit. Omitted when unset | `systemctl show` |
| `nobby.agent.mode` | `daemon`, `scheduled`, `triggered` or `manual`. Omitted when systemd gave no answer (`agent-configuration.md`, since 0.8.7) | `systemctl show`, and `busctl` for the commands of `ExecStart=` |
| `nobby.model.service` | The model service names of the unit, joined with commas. Omitted when none | `systemctl show` |
| `nobby.network.limited` | `true` or `false` | `systemctl show`, `IPAddressDeny` |
| `nobby.memory.max` | The unit's `MemoryMax` in bytes. Omitted when not set | `systemctl show` |
| `nobby.network.allowed_hosts` | The number of entries in the agent's egress allowlist, when the network is limited. Omitted as on the run span | The allowlist file |

- The values and their rules are those of the run span (`run_span.about()`), so a span and
  its run span agree.
- The properties are read once for each pair of unit and invocation ID and kept for the
  last 256 pairs, as `harness_spans.Units` does. A read that fails adds the first four
  attributes only and is retried at the next request.
- `nobby.network.allowed_hosts` is the value when the request arrives. The allowlist file
  is read again when its modification time or size changes; each request costs one `stat`.
- A request from a unit that is not an agent's is forwarded and stored as today, with
  nothing added.
- A request on `/run/nobby-telemetry/harness.sock`, which the harness itself sends, gets
  none of these: those spans state their attributes themselves. It gets `host.name` (below).
- The run span states `nobby.run_id` itself, from release 0.8.6, as the spans of the key
  proxy and the egress proxy do. In the run against Honeycomb of `trials/span-context.md` it
  did not, and a filter on `nobby.run_id` returned the spans of the agent's own process
  without the run span.

Not added, with the reason:

| Attribute | Reason |
|---|---|
| `nobby.memory.peak`, `nobby.cpu.time`, `nobby.restarts`, how the run ended | Known when the run ends. They are on the run span, which `nobby.run_id` finds |
| `process.owner` | The process resource detector of an OpenTelemetry SDK sets it. A second attribute with that key in one resource is not valid OTLP |
| `service.version` | It is the version of the agent's software, which the harness does not know |

### A sender that states one of these keys

Today `nobby_harness.otel` and the Hermes Agent plugin state `nobby.run_id` on their spans,
with the invocation ID.

The rule, the one `gen_ai.agent.name` already has: a request on port 4318 that states
one of the `nobby.` keys above, on a resource, a scope, a span or any other attribute list,
with another value than the telemetry proxy's, is answered HTTP 400 and neither stored nor
forwarded. The same value is accepted. A resource that already states the key with the same
value does not get it a second time.

- Without the rule, a span attribute of the agent overrides the resource attribute in a
  backend that merges the two, and an agent could state `nobby.network.limited=false`.
- In OTLP/JSON a key is one of these when it is written to the same journald field:
  `nobby-unit` and `Nobby_Unit` are `nobby.unit`. The first implementation compared the
  exact key. A resource attribute `nobby-unit` then passed the rule, and because it preceded
  the appended attribute its value was the value of `RESOURCE_NOBBY_UNIT`
  ([#88](https://github.com/dendrobates/nobby-agents-harness/issues/88)).
- The journald entry has each added value in its field `RESOURCE_<KEY>` whatever the
  request states, and the invocation ID also in `NOBBY_RUN_ID`, a field no attribute is
  written to. `nobby telemetry show` reads the run ID from it.
- In OTLP/protobuf the reader compares string values. A stated `nobby.network.limited` or
  `nobby.memory.max`, which are not strings, is refused whatever its value.
- The rejection is counted and printed as the one for `gen_ai.agent.name` is.
- Limit of this release: one such attribute discards every span of the request. The
  intended later behavior is to remove the stated attribute and keep the span, which for
  OTLP/protobuf needs changes inside a span (see "Not implemented").

### How the request is changed

- OTLP/JSON: the body is parsed, as it is today for the check, the attributes are appended
  to `resource.attributes` of each element of `resourceSpans`, `resourceLogs` or
  `resourceMetrics`, and the document is written again. A resource that is absent is
  created. Members the telemetry proxy does not know are kept. Of two members with one name
  in an object the last is kept, which is the one the check read.
- OTLP/protobuf: no message is built and there is no general encoder. In all three export
  requests field 1 is the repeated `Resource*` message, and its field 1 is the `Resource`,
  whose field 1 is the repeated `KeyValue`. The telemetry proxy appends the encoded
  `KeyValue` records to the bytes of each `Resource` and writes the two enclosing lengths
  again. Every other byte is copied. A `Resource*` with no `Resource` gets one.
- A gzip request is forwarded as gzip.
- A request with more than 1,024 resources is forwarded as received, and counted in a
  journald entry. The fields of its journald entries have the telemetry proxy's values. Without that limit a request of 4 MiB with one small resource
  for each 20 bytes would grow to over 100 MiB in a process limited to 256 MiB.

### `host.name`

When an export is set, the telemetry proxy adds `host.name`, the machine's host name, to
each resource of the forwarded copy that does not state it. `nobby telemetry export NAME
--no-host-name` stores the choice not to in the export's settings file.

- It is not added to the journald entry, which has `_HOSTNAME`.
- With no export nothing is forwarded, so the name does not leave the machine.
- `nobby telemetry export` and `nobby check` state whether it is sent.
- A `host.name` the sender states is forwarded as stated.
- It is added to a request from any unit, an agent's or not, and to a request received on
  `/run/nobby-telemetry/harness.sock`, which holds the run span or a span of the key proxy
  or the egress proxy: those would otherwise be the only spans without it.

## Not enforced

- An attribute the agent states under a key that is not in the table is forwarded as stated.
- The added values describe the unit as systemd reports it when the first request of an
  invocation arrives. A property changed with `systemctl set-property` during a run is not
  read again.
- A process outside an agent unit that sends to port 4318 gets nothing added and is not
  refused for stating these keys, except `gen_ai.agent.name` of an installed agent, as today.
- In OTLP/protobuf a key is compared without case and surrounding whitespace, not as a
  journald field is formed. An OTLP/protobuf span is not stored; when it is
  ([#66](https://github.com/dendrobates/nobby-agents-harness/issues/66)) the comparison has
  to be the one of OTLP/JSON.
- A key whose value the telemetry proxy could not determine is not checked: `nobby.run_id`
  when the kernel gives no invocation ID, and the six that need `systemctl show` when it
  fails. The stated value is then stored and forwarded.

## Not implemented

- Storing OTLP/protobuf spans in the journal
  ([#66](https://github.com/dendrobates/nobby-agents-harness/issues/66)). A protobuf
  request gets the attributes in the forwarded copy and is counted, not stored, as today.
- The attributes on a span the harness itself sends, where they are absent today: the
  egress proxy's and the key proxy's spans have no `nobby.agent.kind`.
- Whether the agent was adopted in place: on no span.
- Removing an attribute a sender states under one of the `nobby.` keys, in place of
  refusing the request.

## Cost

- One `systemctl show` for each start of an agent unit that sends telemetry.
- Each request is written again: one JSON encoding, or one copy of the protobuf body.
- OTLP/protobuf, measured for bodies of 4 MiB in eight shapes made to be expensive: at most
  9.6 MB allocated beyond the body, and at most 0.7 s. A request over the limit of 1,024
  resources is refused for adding before anything is built. The first implementation made a
  list of every field before it compared the count with the limit and allocated 453 MB for
  one such body ([#87](https://github.com/dendrobates/nobby-agents-harness/issues/87)).
- OTLP/JSON: not bounded. Parsing a body of 4 MiB allocates over 100 MB, and one journald
  entry is built for each span before any is written
  ([#97](https://github.com/dendrobates/nobby-agents-harness/issues/97)). Both were so
  before this design.
- About 280 bytes more in each journald entry of a span.
- One `stat` of the allowlist file for each request of an agent with a limited network.

## Not verified

- A daemon agent, the Hermes Agent plugin and a `claude -p` child with these changes, and
  Ubuntu 26.10: see "Not run" in `trials/span-context.md`.
- A backend other than Honeycomb with the changed OTLP/protobuf. Honeycomb stored one span
  of it with every added attribute (`trials/span-context.md`).

## Design decisions

2026-12-21, by the maintainer:

1. The telemetry proxy changes the request it stores and forwards, for OTLP/JSON and
   OTLP/protobuf in one release. This reverses decision 32 of `agent-identity.md`, which
   forwarded a request unchanged because the change could be made in JSON only. The
   alternative was to keep the attributes in the journal only, which leaves a backend
   without what the harness knows.
2. Ten attributes on each resource: the table above. The alternatives were the first four,
   which need no `systemctl show` and leave the rest to a second query through
   `nobby.run_id`, and nine without `nobby.network.allowed_hosts`.
3. A request that states one of the `nobby.` keys with another value is refused with HTTP
   400. The alternatives were to forward it as stated, after which a backend that merges
   resource and span attributes shows the agent's value, and to remove the stated attribute
   and keep the span, which is the intended later behavior and is not built in 0.8.6.
4. The journald entry has the added attributes, so `nobby telemetry show`, `nobby-desktop`
   and a backend show the same attributes for one span. The alternative was the forwarded
   copy only.
5. `host.name` is sent once an export is set, and `--no-host-name` turns it off. The
   alternatives were not to send it unless the owner asks, and never to send it.

## Unresolved design decisions

None.

## Implementation steps

Each stops for review.

1. The values: the telemetry proxy reads the properties for a unit and invocation ID.
   The rule for a stated key, in OTLP/JSON and OTLP/protobuf. Nothing is added yet.
2. OTLP/JSON: the attributes in the journald entry and the forwarded copy.
   `nobby telemetry show` and the window need no change.
3. OTLP/protobuf: the attributes in the forwarded copy.
4. `host.name` and `--no-host-name`.
5. Documents, and a run in a virtual machine: an agent with `nobby-agent`, one with an
   OpenTelemetry SDK that sends protobuf, a hand-written unit with no `NOBBY_AGENT`, and a
   receiver that records what the backend gets.

## Test coverage

Step 1, offline: `tests/test_span_context.py` (each value for each state of a unit, a failed
read, what is kept, the allowlist count, the rule), `tests/test_telemetry_proxy.py`
(`HarnessKeys`: the rule on port 4318 in both encodings, the entries for rejections) and
`tests/test_otlp_protobuf.py`. `systemctl show` is a function of the test.

Step 2, offline: `Json` in `tests/test_span_context.py`, and in `HarnessKeys` of
`tests/test_telemetry_proxy.py` the journald entry and the request a mock backend receives,
for traces, logs, metrics and gzip.

Step 3, offline: `Add` in `tests/test_otlp_protobuf.py` compares the bytes with this
repository's own encoder; `AddDecoded` parses the result with `python3-opentelemetry-proto`
where it is installed, for traces, logs and metrics and for 200 requests made at random, and
is skipped where it is not. `Memory` bounds the peak allocation of `add()` for bodies of
4 MiB. `HarnessKeys` has what a mock backend receives.

Step 4, offline: the setting in `Settings` and the forwarded request in `HarnessKeys` and
`WhoseName` of `tests/test_telemetry_proxy.py`, the option in
`tests/test_telemetry_export.py`, the line of `nobby check` in `tests/test_telemetry_read.py`.

Step 5 is a run on a machine and has no offline test: `trials/span-context.md`.
