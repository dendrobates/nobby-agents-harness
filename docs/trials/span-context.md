# Test record: what the harness knows, on every span an agent's own process sends

Design note: `design/span-context.md`. Each run has its date, environment, commands and
observed results. All runs are of 2026-12-21 and 2026-12-22, on Ubuntu 26.04.1 LTS in a
virtual machine (QEMU with KVM), with every module of `nobby_harness/` of the working tree
copied over the installed package. No package was built.

## Implementation step 1: the values, and the rule for a stated key

Machine: the first virtual machine of `trials/desktop-operations.md`. Agent `ot`: scheduled,
adopted with `nobby adopt`, an egress allowlist of one host, `MemoryMax` 512 MiB.

| Observation | Result |
|---|---|
| `systemctl show agent-ot.service -p ExecStart -p Environment -p MemoryMax -p IPAddressDeny`, as the user `nobby-telemetry` in the mount namespace of `nobby-telemetry-proxy.service` | The four properties |
| `span_context.Context().of()` for that unit, run the same way | `gen_ai.agent.name`, `nobby.unit`, `nobby.run_id`, `nobby.version`, `nobby.agent.mode` `scheduled`, `nobby.network.limited` `true`, `nobby.memory.max` 536870912, `nobby.network.allowed_hosts` 1. None unknown |
| Nine OTLP/JSON requests from inside the agent unit to TCP port 4318 | See the next table |
| `nobby-agent step` from the unit, which states `nobby.run_id` | Stored |
| `journalctl NOBBY_TELEMETRY=rejected` after a restart of the service | Four entries, one for each key below |
| `nobby telemetry list` | "Requests rejected for the agent name or an attribute of the harness they state: 4" |

| The span states | Answer |
|---|---|
| None of the keys | 200 |
| `nobby.run_id`, the invocation ID | 200 |
| `nobby.run_id`, another value | 400 |
| `nobby.unit`, `agent-ot.service` | 200 |
| `nobby.network.limited` `false` | 400 |
| `nobby.network.limited` `true` | 200 |
| `nobby.network.allowed_hosts` 1 | 200 |
| `nobby.network.allowed_hosts` 9 | 400 |
| `nobby.agent.kind` `hermes`, for a unit with no kind | 400 |

## Implementation steps 2 to 4: a receiver on the same machine as the backend

The same machine, with `python3-opentelemetry-proto` 1.39.1-2 installed. A program of the
trial listened on a loopback port, parsed each request it was sent, OTLP/JSON with `json` and
OTLP/protobuf with `python3-opentelemetry-proto`, and recorded the resource attributes of
each span. `sudo nobby telemetry export trial --address http://127.0.0.1:PORT` selected it.
`agent-hand.service` is a unit written by hand, with no `NOBBY_AGENT` and no sandbox.

| Sent | Received by the backend: resource attributes |
|---|---|
| `nobby-agent step` from `agent-ot.service` (OTLP/JSON) | `service.name`, `gen_ai.agent.name` `ot`, `nobby.unit`, `nobby.run_id`, `nobby.version`, `nobby.agent.mode`, `nobby.network.limited` `true`, `nobby.memory.max`, `nobby.network.allowed_hosts` 1, `host.name` |
| One OTLP/protobuf span from the same run of the unit, with `service.name` only | The same keys and values; `nobby.network.limited` a bool, `nobby.memory.max` and `nobby.network.allowed_hosts` integers; the same `nobby.run_id` |
| The run span of that run | `service.name`, `host.name` |
| One OTLP/JSON span from `agent-hand.service`, with no resource and no agent name | `gen_ai.agent.name` `hand`, `nobby.unit` `agent-hand.service`, `nobby.run_id`, `nobby.version`, `nobby.network.limited` `false`, `host.name` |
| The first three again after `sudo nobby telemetry export trial --no-host-name` | The same without `host.name` |

- `sudo nobby check` printed "telemetry is exported to "trial", with this machine's host
  name as host.name", and after `--no-host-name` "without host.name".
- In the run for step 2, before an export was set, the journald entry of the
  `nobby-agent step` span had `RESOURCE_NOBBY_UNIT` and `RESOURCE_NOBBY_RUN_ID`, and the
  entry of the run span had neither. Whether an entry has `RESOURCE_HOST_NAME` with an
  export set was not read on a machine; the offline tests cover it.
- `tests/test_otlp_protobuf.py` in that machine: 31 tests, none skipped.

## Implementation step 5: export to Honeycomb

Machine: the virtual machine of `trials/honeycomb.md`, with the test build
0.8.5-0ppa1~test202612192005 installed and `nobby_harness/` of commit fd99fa9 copied over it
for the run. The installed modules were copied back afterwards. Backend: the Honeycomb
environment of that record. `sudo nobby telemetry export honeycomb` read the ingest key from
a file readable by root only.

Agent `ctx`: scheduled, adopted with `nobby adopt`. One run of the unit called
`nobby-agent step` and sent one OTLP/protobuf span with `service.name` `agents` and no other
attribute.

| Observation | Result |
|---|---|
| `nobby telemetry export honeycomb` | "The backend accepted the key (status 200)", and the line that `host.name` is added |
| Journald entries `not-exported`, `rejected`, `not-added` during the run | None |
| The egress proxy | Three connections of the telemetry proxy to `api.honeycomb.io:443`, allowed |
| Honeycomb, spans with `nobby.run_id` equal to the invocation ID | Two: the `nobby-agent step` span and the OTLP/protobuf span |
| Both, in Honeycomb | `gen_ai.agent.name` `ctx`, `nobby.unit` `agent-ctx.service`, `nobby.version` `0.8.6`, `nobby.agent.mode` `scheduled`, `nobby.network.limited` `true`, `nobby.memory.max` 536870912, `host.name` the machine's host name |
| Honeycomb, spans with `gen_ai.agent.name` `ctx` | Three: those two and the run span, which has `nobby.source` `harness` and `host.name` |

Observed and not designed for: the run span has no attribute `nobby.run_id`. Its trace ID is
the invocation ID. A filter on `nobby.run_id` returns the spans of the agent's own process
and not the run span.

## Not run

- Ubuntu 26.10.
- The rule for a stated key in OTLP/protobuf, logs and metrics, on a machine. Offline tests
  cover them.
- The Hermes Agent plugin and a `claude -p` child with these changes.
- A daemon agent. Each run above is of a scheduled agent.
- A request with more than 1,024 resources, on a machine.
- An installed package of release 0.8.6: no package was built.
