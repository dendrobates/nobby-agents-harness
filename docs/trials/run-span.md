# The run span: trial record

The dated runs behind `design/run-span.md`: what was run, on what, and what was not. The text
below is as it was written at the time of each run.

## Run

2026-12-07, one virtual machine, Ubuntu 26.04.1, amd64, systemd 259. A test build of 0.8.3
with step 1, installed with `dpkg -i` over an earlier test build of 0.8.3. Every command was
run as root.

### After the install

| Check | Result |
|---|---|
| `nobby-telemetry-proxy.service` | Active. Its first journal line names `/run/nobby-telemetry/harness.sock` |
| `/run/nobby-telemetry` | Mode 0700, owner and group `nobby-telemetry` |
| `IPAddressAllow=` and `IPAddressDeny=` of the unit, from `systemctl show` | Unchanged: `127.0.0.0/8 ::1/128`, and deny all |
| `systemd-analyze security` | 3.6, unchanged |
| `agent-hermes.service`, written before this install | `DropInPaths` lists `agent-.service.d/10-nobby-run-span.conf`, and `ExecStopPost` is `run-span agent-hermes.service` |

### One run span for each run

Seven unit files written by hand, named `agent-*.service`, with `User=nobby-agents` and no
`NOBBY_AGENT`, and two agents created by `sudo nobby new`, one Python and one shell.

| The unit | `$SERVICE_RESULT` | The run span in the journal |
|---|---|---|
| A Python agent, run once by `sudo nobby new` | `success` | Status unset, `process.exit.code` 0 |
| A shell agent, run once by `sudo nobby new` | `success` | The same |
| `ExecStart=/bin/sh -c "exit 3"` | `exit-code` | Status `ERROR`, message `exit-code: exit status 3`, `process.exit.code` 3 |
| `ExecStart=/bin/sh -c "kill -9 $$$$"` | `signal` | Status `ERROR`, `signal: signal KILL` |
| A 400 MB allocation with `MemoryMax=30M`, `MemorySwapMax=0` | `oom-kill` | Status `ERROR`, `oom-kill: signal KILL`. The kernel log has the cgroup OOM kill |
| `ExecStart=/bin/sleep 30` with `TimeoutStartSec=2` | `timeout` | Status `ERROR`, `timeout: signal TERM`, duration 2.1 s |
| `IPAddressDeny=any` | `success` | Status unset |
| `Type=exec`, `sleep infinity`: start, `systemctl stop` after 3 s, start, stop after 1 s | `success` twice | Two spans, 3.0 s and 1.0 s, status unset, no `process.exit.code` |
| `Environment=NOBBY_OTEL=off` | `success` | No span |

Every run span had the journal field `NOBBY_SOURCE=harness` and the attribute
`nobby.source` = `harness`. Its trace id was the unit's invocation ID, and its span id the
first 16 hex characters of it. `gen_ai.agent.name` was the unit name without `agent-` and
`.service`. No unit's journal had a line from `run-span`.

`sudo nobby run AGENT` wrote a run span for that run. `sudo nobby run AGENT -- /bin/true`
wrote none.

### What an agent cannot do

| From | Tried | Result |
|---|---|---|
| Inside the agent's bubblewrap sandbox, UID 103 | `connect()` to `/run/nobby-telemetry/harness.sock` | `ENOENT`: `/run/nobby-telemetry` does not exist in the sandbox's mount namespace |
| Inside the sandbox | `POST /v1/traces` to `127.0.0.1:4318` with a span that has `nobby.source` | HTTP 400, `nobby.source is an attribute only the harness sends, and not on this port`. No journal entry |
| Outside a sandbox, as `nobby-agents` and as `nobody` | `connect()` to the socket | `EACCES` |

Within 60 seconds the telemetry proxy wrote one journal line: `not kept on this machine: 1
requests refused on the port for carrying nobby.source`.

### In a backend

`sudo nobby telemetry export honeycomb`, with the ingest key read from a file that only root can
read. The Python agent was run once with `sudo nobby run`. In Honeycomb, the real
service, the trace had five spans. One `invoke_agent` span had `nobby.source` = `harness`
and `process.exit.code` 0, and its span id was the first 16 hex characters of the trace id.
The other four, sent by the agent's process to TCP port 4318, had no `nobby.source`.

A span with `nobby.source` was then sent to TCP port 4318 with `curl`: HTTP 400, and a query
for its trace id in Honeycomb returned nothing. Afterwards `sudo nobby telemetry export off`.

### Every run writes its run span

Units with `StartLimitIntervalSec=0`, so that systemd's start rate limit refused none.

| Runs | Run spans in the journal |
|---|---|
| 100 of a unit that exits with status 3 | 100 |
| 100 of a unit that exits with status 0, in sequence | 100 |
| 10 `TimeoutStartSec=` timeouts | 10 |
| 20 units started by one `systemctl start` | 20 |

The first run of this count found a bug, and not only in the new code. About 8 in 100 runs
had no run span, and no log line said so: `run-span` had received HTTP 200. `run-span` read
the first 64 bytes of the response and called `close()`. The telemetry proxy writes the
journal entry after it has written the response. When the client had closed the connection
before the response body was written, the `write()` raised `EPIPE` (`BrokenPipeError`), the
handler ended, and the journal entry was never written. The same happened on TCP port 4318
for any client that closes early. The telemetry proxy now catches `OSError` from writing the
response and writes the journal entry regardless, and `run-span` reads the response to EOF.

A second bug: `sudo nobby new` and `sudo nobby run AGENT` run the agent in a transient unit
(`systemd-run`), which the `agent-.service.d` drop-in does not apply to, so those runs had no
run span. `libexec/run-agent` now passes the same `ExecStopPost=` property to the transient
unit. `run-span` reads the name of the unit it runs in from `/proc/self/cgroup`, to ask
`systemctl show` for that unit's timestamps.

### Regressions checked

`sudo nobby check` and its telemetry line, `nobby list`, `sudo nobby run AGENT`, `nobby
telemetry list` and `show`, `nobby telemetry export`. `show` prints "sent by the harness" on
the run span. Afterwards the agents and the hand-written unit files were removed,
`nobby-telemetry-proxy.service` was active, and `systemctl --failed` listed nothing.

## Seen, and part of step 2

A Python agent's trace has two `invoke_agent` spans, one from `nobby_harness.otel` and the
run span. A shell agent's spans do not have the run span as parent. Both are step 2 of the
build order.

## Not run

- A package install on a machine that never had the harness, and an upgrade from the
  released 0.8.2 with agents running.
- A unit with `Restart=on-failure` that systemd restarts after a failure.
- An agent adopted with `--in-place`, which runs as its owner's UID, and one with `--groups`.
- An adopted Hermes Agent or OpenClaw, stopped and started.
- A unit with `EnvironmentFile=` pointing at a file its agent can write.
- `nobby.source` set in an OTLP/protobuf request, which the telemetry proxy does not parse.
- The renamed journal field `NOBBY_NOT_KEPT_REFUSED`. It was `NOBBY_NOT_KEPT_CLAIMED` in the
  build that was run; the offline tests cover the new name.
- systemd 255 on Ubuntu 24.04, arm64, and any other machine.
