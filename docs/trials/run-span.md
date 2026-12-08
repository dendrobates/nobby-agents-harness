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

## Run: `ExecStopPost=-+` replaced by `OnSuccess=` and `OnFailure=`

2026-12-07, later, the same virtual machine, for
[#47](https://github.com/dendrobates/nobby-agents-harness/issues/47). Every command was run
as root. The section above describes the build with `ExecStopPost=`; this one supersedes its
mechanism, not its results.

### The defect, on the build with `ExecStopPost=-+`

`agent-e47.service`, written by hand: `Type=oneshot`, `User=nobby-agents`,
`EnvironmentFile=-/var/lib/e47/env`. Its main process, UID 103, wrote that file and a shell
script named `systemctl` into a directory it owns. The file set `PATH` to that directory
first, `LD_PRELOAD` to a path with no file, `E47_MARKER`, and `NOBBY_AGENT`.

| Check | Result |
|---|---|
| The agent's `systemctl` | Executed by `run-span` as UID 0, with the arguments of `run-span`'s `systemctl show`. The file it wrote is owned by root |
| `PATH`, `LD_PRELOAD`, `E47_MARKER` in that process | As the agent wrote them |
| `LD_PRELOAD` | Processed by the dynamic loader in the UID 0 processes: `ERROR: ld.so: object '/var/lib/e47/absent.so' from LD_PRELOAD cannot be preloaded` in the unit's journal. No shared object was loaded, because none existed |
| The run span | `invoke_agent renamed-by-the-agent`, with `nobby.source` = `harness` |

### Why `/usr/bin/env -i` does not fix it

A unit with the same `EnvironmentFile=` and
`ExecStopPost=-+/usr/bin/env -i PATH=/usr/sbin:/usr/bin /bin/sh -c ...`. The shell had no
`LD_PRELOAD` and the given `PATH`. The unit's journal had two `ld.so` errors for the
`LD_PRELOAD` path, one for each dynamically linked process started with the unit's
environment: the main process, and `/usr/bin/env` as UID 0. The dynamic loader processes
`LD_PRELOAD` before `env` runs.

### `OnSuccess=` and `OnFailure=`, before it was built

Units with the same `EnvironmentFile=`, and `OnSuccess=` and `OnFailure=` naming template
units whose `ExecStart=` is `/usr/bin/env`.

| Check | Result |
|---|---|
| Environment of the triggered unit | No `LD_PRELOAD`, no `E47_MARKER`, no `NOBBY_AGENT`. `PATH` is systemd's default |
| One template unit named in both `OnSuccess=` and `OnFailure=` | No `MONITOR_` variable is set |
| Two template units, one for each | `MONITOR_UNIT`, `MONITOR_INVOCATION_ID` (equal to the unit's `InvocationID`), `MONITOR_SERVICE_RESULT`, `MONITOR_EXIT_CODE`, `MONITOR_EXIT_STATUS` are set, for `exit-code`, `signal`, `oom-kill`, `timeout`, and `success` after `systemctl stop` |
| `systemctl show -p Environment -p EnvironmentFiles` | `Environment` has the unit's `Environment=` lines only |

### The fixed build

A test build of 0.8.3 with the drop-in, the two template units and the changed `run-span`.

| Check | Result |
|---|---|
| `agent-hermes.service`, written before this install | `OnSuccess=nobby-run-span-success@agent-hermes.service.service`, `OnFailure=nobby-run-span-failure@agent-hermes.service.service`, and no `ExecStopPost` |
| `systemd-analyze security` of a template unit instance | 3.7 |
| The environment `run-span` is started with (`ExecStartPre=/usr/bin/env` in a trial drop-in) | `INVOCATION_ID`, `LANG`, the five `MONITOR_` variables, systemd's default `PATH`, `USER=root`, and systemd's `JOURNAL_STREAM`, `MEMORY_PRESSURE_*` and `SYSTEMD_EXEC_PID` |

The defect test again, with shell scripts named `systemctl`, `journalctl`, `python3`, `sh`
and `env` in the agent's `PATH` directory, and `NOBBY_OTEL=off` added to the file:

| Check | Result |
|---|---|
| The scripts' record file | Does not exist: none was executed, by any UID |
| `ld.so` errors in the journal of the two template units | 0 |
| The run span, for two runs | `invoke_agent e47` twice. None named `renamed-by-the-agent`, and `NOBBY_OTEL=off` from the file had no effect |

One run span for each result, from unit files written by hand:

| The unit | The run span in the journal |
|---|---|
| `ExecStart=/bin/sleep 0.4` | Status unset, `process.exit.code` 0, 0.41 s |
| `sleep 0.4; exit 3` | Status `ERROR`, `exit-code: exit status 3`, 0.41 s |
| `kill -9 $$$$` | Status `ERROR`, `signal: signal KILL` |
| A 400 MB allocation with `MemoryMax=30M`, `MemorySwapMax=0` | Status `ERROR`, `oom-kill: signal KILL` |
| `sleep 30` with `TimeoutStartSec=2` | Status `ERROR`, `timeout: signal TERM`, 2.2 s |
| `Type=exec`, `sleep infinity`, `systemctl stop` after 3 s | Status unset, 3.0 s |
| `Environment=NOBBY_AGENT=named-in-the-unit "OTHER=a b"` | `invoke_agent named-in-the-unit` |
| `Environment=NOBBY_OTEL=off` | No span |
| `Restart=on-failure`, `RestartSec=1`, `sleep 0.5; exit 5`, stopped after 4 s | 3 `Main process exited` journal lines, 3 run spans, each 0.51 s. Before the telemetry proxy dropped a repeated span id there were 4: the `systemctl stop` during `auto-restart` triggered `OnFailure=` again for the last invocation |
| `Restart=on-failure`, `RestartSec=20ms`, `sleep 0.2; exit 6`, stopped after 2 s | 8 `Main process exited` journal lines, 9 run spans with distinct trace ids, each 0.23 s. Not checked: which invocation the ninth is |

`sudo nobby new` and `sudo nobby run AGENT` each wrote a run span (0.53 s and 0.49 s). After
`nobby run`, the transient unit's `LoadState` was `not-found`, `systemctl show` gave no
timestamps for it, and PID 1's journal entries for the invocation ID gave the start and end.
`sudo nobby run AGENT -- /bin/true` wrote none.

| Runs | Run spans in the journal |
|---|---|
| 51 of a unit that exits with status 3 | 51 |
| 51 of a unit that exits with status 0 | 51 |
| 20 units started by one `systemctl start` | 20 |

`systemctl start` of a `Type=oneshot` unit running `/bin/true` returned after 17 ms: the
template unit is a separate job and the agent unit does not wait for it.

Regressions checked: `sudo nobby check`, `nobby list`, `nobby telemetry show`, `nobby
telemetry export`. Afterwards the agents and unit files were removed, `systemctl --failed`
listed nothing, and no `nobby-run-span-*` unit was loaded.

Not run on the fixed build:

- A hosted backend. The run span's content is unchanged, but the build was not sent to one.
- From inside the bubblewrap sandbox, `connect()` to the socket and `nobby.source` on TCP port
  4318. Neither the socket nor the telemetry proxy's check on the port was changed.
- A second trigger while the template unit's instance for the same agent unit is still
  running.
- A unit with `RestartMode=direct`, and a unit stopped by system shutdown.
- systemd 255 on Ubuntu 24.04. The `MONITOR_` variables need 251.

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
