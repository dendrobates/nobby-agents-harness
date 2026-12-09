# The run span: trial record

The dated runs behind `design/run-span.md`: what was run, on what, and what was not. The text
below is as it was written at the time of each run.

## Test run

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

## Run: the attributes of decision 5

2026-12-08, the same virtual machine, Ubuntu 26.04.1, systemd 259. A test build of 0.8.3 from
`main` with step 2 of the build order (the attributes), installed with `dpkg -i`. Every
command was run as root. `systemd-analyze security` of a template unit instance: 3.7.

### Before it was built: what systemd reports for a finished invocation

| Property, from `systemctl show` of a stopped unit | Result |
|---|---|
| `MemoryPeak`, `CPUUsageNSec` | Reported for a unit that is `inactive` or `failed`, and for a unit in `auto-restart` |
| `NRestarts`, with `Restart=always` and `RestartSec=2` | 0 in `auto-restart` after the first run, with the first run's `InvocationID`. 1 after the second run |
| `TasksCurrent` | `[not set]` |
| `TasksPeak` | No such property |
| `ActivationDetails` | `[unprintable]` |
| `ActivationDetails`, from `busctl get-property` | Empty after a start by `systemctl start`. `trigger_unit` and two timestamps after a start by the unit's timer. The same three values after a later start by `systemctl start` |

`nobby.run.trigger` and `nobby.tasks.peak` were not built.

### The run span of each run

Two agents created by `sudo nobby new`, the adopted Hermes Agent, and unit files written by
hand with `User=nobby-agents`. Every run span had `nobby.version` = `0.8.3` and `nobby.unit`.

| The unit | The run span in the journal |
|---|---|
| A Python agent from `sudo nobby new`, started by `systemctl start` | `nobby.agent.mode` `scheduled`, `nobby.model.service` `anthropic`, `nobby.memory.max` 536870912, `nobby.memory.peak` 12451840, `nobby.cpu.time` 0.08633, `nobby.restarts` 0, `nobby.network.limited` `false`, `process.owner` `nobby-agents` |
| `ExecStart=/bin/sleep 0.4`, `MemoryMax=64M` | `nobby.memory.max` 67108864, `nobby.memory.peak` 2093056. No `nobby.agent.mode` and no `nobby.model.service` |
| `ExecStart=/bin/sleep 0.2`, no `User=` | `process.owner` `root`. No `nobby.memory.max` |
| `sleep 0.2; exit 3` | Status `ERROR`, `exit-code: exit status 3`, with the same attributes |
| A 400 MB allocation with `MemoryMax=30M`, `MemorySwapMax=0` | Status `ERROR`, `oom-kill: signal KILL`, `nobby.memory.max` 31457280, `nobby.memory.peak` 31457280 |
| A Python loop that uses 1.0 s of CPU time | `nobby.cpu.time` 1.010838, duration 1.01 s |
| `Environment=NOBBY_OTEL=off` | No span |
| `libexec/sandbox --long-running`, `sleep 1; exit 1`, `Restart=always`, `RestartSec=3`, stopped after 10.5 s | 3 run spans, `nobby.agent.mode` `long-running`, `nobby.restarts` 0, 1 and 2, each with `nobby.memory.peak` and `nobby.cpu.time` |
| The same with the default `RestartSec` (100 ms), stopped after 3.6 s | 3 run spans, `nobby.restarts` 0, 1 and 2, each with `nobby.memory.peak` and `nobby.cpu.time` |
| The adopted Hermes Agent, started and stopped after 6 s | `nobby.agent.kind` `hermes`, `nobby.agent.mode` `long-running`, `nobby.network.limited` `true`, `nobby.network.allowed_hosts` 1, `nobby.memory.max` 2147483648, `nobby.memory.peak` 435449856, `nobby.cpu.time` 3.599401, `process.owner` the adopting user. No `nobby.model.service` |

### The egress allowlist

One Python agent, run once after each command:

| After | `nobby.network.limited` | `nobby.network.allowed_hosts` |
|---|---|---|
| `sudo nobby new` | `false` | Not sent |
| `sudo nobby network limit AGENT api.example.com mail.example.com` | `true` | 2 |
| `sudo nobby network watch AGENT --hours 1` | `true` | Not sent |
| `sudo nobby network watch AGENT --stop`, then `sudo nobby network open AGENT` | `false` | Not sent |

`/etc/nobby-agents/hosts/AGENT.conf` was mode 0644, owner `root`. The template unit read it
with `ProtectSystem=strict`. No template unit's journal had a line from `run-span`.

### In a backend

`sudo nobby telemetry export honeycomb`, then one run of the unit that is OOM killed and one
of the Python agent with one host on its allowlist. Honeycomb had both run spans with their
attributes. `nobby.memory.max`, `nobby.memory.peak`, `nobby.restarts` and
`nobby.network.allowed_hosts` were integers, `nobby.cpu.time` a float and
`nobby.network.limited` a boolean: a query with `error.type = oom-kill`,
`nobby.memory.max < 67108864` and `nobby.network.limited = false` returned the one run.

### `sudo nobby run AGENT`

| State of the agent's unit | Result |
|---|---|
| Not loaded: `sudo nobby new AGENT --no-run`, timer not started | One run span, with `nobby.memory.peak`, `nobby.cpu.time` and `nobby.restarts` 0 from the transient unit, and the settings of the agent's unit |
| Loaded: its timer active | No run span. PID 1 logged `multiple trigger source candidates for exit status propagation` for the template unit instance ([#58](https://github.com/dendrobates/nobby-agents-harness/issues/58)) |

### Regressions checked

`nobby.source` on TCP port 4318 was rejected with HTTP 400. Afterwards the agents and unit
files were removed and `sudo nobby telemetry export off` was run.

Not run on this build:

- A unit that names more than one model service, and a unit whose `watch` has ended.
- A unit whose `/etc/nobby-agents/hosts/AGENT.conf` cannot be parsed.
- A unit that restarts before `run-span` reads it. Every run above still held its invocation
  ID when it was read. The offline tests cover a unit that holds another one.
- systemd 255 on Ubuntu 24.04.

## Run: `nobby run AGENT` with a template unit instance of its own

2026-12-08, the same virtual machine, Ubuntu 26.04.1, systemd 259. Every command was run as
root. [#58](https://github.com/dendrobates/nobby-agents-harness/issues/58).

### The defect, on the build of the run above

`libexec/run-agent` passed the transient unit
`OnSuccess=nobby-run-span-success@agent-AGENT.service.service`, the instance the agent's own
unit names through the drop-in. With `ExecStartPre=/usr/bin/env` in a trial drop-in of the
template units, and the agent's timer active so that its unit was loaded:

| Run | The template unit's environment | PID 1's journal |
|---|---|---|
| A transient unit with that `OnSuccess=` | No `MONITOR_` variable | `multiple trigger source candidates for exit status propagation (agent-i58.service, run-p5266-i5576.service), skipp` |
| `systemctl start agent-i58.service`, six seconds after the transient unit had exited | No `MONITOR_` variable | The same line, naming the transient unit that had exited |
| A transient unit with `OnSuccess=nobby-run-span-success@agent-i58.service.run-5130.service` | All five `MONITOR_` variables, `MONITOR_UNIT` the transient unit | No such line |
| Two transient units at the same time, instances `...run-a1` and `...run-a2` | Each its own `MONITOR_UNIT` and `MONITOR_INVOCATION_ID` | No such line |
| `systemctl start agent-i58.service` after a transient unit with an instance of its own | All five, `MONITOR_UNIT=agent-i58.service` | No such line |

`systemd.exec(5)`: "when multiple services specify the same unit as their OnFailure= or
OnSuccess= handler, those variables will not be passed."

### The fixed build

A test build of 0.8.3 in which `libexec/run-agent` passes the instance name
`agent-AGENT.service.run-ID`, installed with `dpkg -i`. One agent from `sudo nobby new`, with
its timer active and its unit loaded.

| Runs | Run spans in the journal | `multiple trigger source candidates` lines |
|---|---|---|
| `sudo nobby run AGENT`, one second after a run the timer started | 2 | 0 |
| `systemctl start` of the agent's unit afterwards | 1 | 0 |
| Three `sudo nobby run AGENT`, then `systemctl start` of the agent's unit | 4 | 0 |
| Two `sudo nobby run AGENT` at the same time | 2, with distinct trace ids | 0 |
| `sudo nobby run AGENT -- /bin/true` | 0 | 0 |
| A unit written by hand that exits with status 3, loaded in the `failed` state: `sudo nobby run`, then `systemctl start` | 2, both status `ERROR` | 0 |

Every run span had `nobby.unit` = the agent's unit name, and `nobby.memory.peak` and
`nobby.restarts`. PID 1 started seven instances named
`nobby-run-span-success@agent-AGENT.service.run-ID.service` and three named
`nobby-run-span-success@agent-AGENT.service.service`. Afterwards no instance with `.run-` in
its name was loaded, and no template unit's journal had a line from `run-span`.

`tests/test_run_agent.py` passed as root, which runs the test of the instance name that an
unprivileged run skips. `nobby show AGENT`, which starts `libexec/run-agent` with another
command, printed the agent's state.

Not run on this build:

- A machine on which a template unit instance already has a transient unit as a second
  trigger source, from the earlier build. Not checked: what removes it. A later run got its
  run span after `sudo nobby network limit AGENT`, which runs `systemctl daemon-reload`.
- `libexec/run-agent` with `/proc/sys/kernel/random/uuid` unreadable.
- systemd 255 on Ubuntu 24.04.

## Run: the agent's own spans under the run span

2026-12-08, the same virtual machine, Ubuntu 26.04.1, systemd 259. A test build of 0.8.3 with
step 3 of the build order, installed with `dpkg -i`. Every command was run as root.
`systemctl show` of an agent's unit had `NOBBY_RUN_SPAN=1` in its `Environment` property,
from the drop-in.

### One trace for each run

For each run, every span the telemetry proxy stored with the run's trace id.

| The run | Spans | `invoke_agent` spans | Spans whose parent is not in the trace |
|---|---|---|---|
| A Python agent from `sudo nobby new`: its first run, in the transient unit of `nobby new` | 4: the run span, `ask` and `done` under it, `chat MODEL` under `ask` | 1, the run span | 0 |
| The same agent's own unit, by `systemctl start`, its timer active | The same 4 | 1 | 0 |
| `sudo nobby run AGENT` | The same 4 | 1 | 0 |
| A shell agent from `sudo nobby new --shell`, its own unit | The same 4 | 1 | 0 |
| A unit written by hand, `python3` with `otel.step` and `otel.note`, no sandbox, exit status 0 | 4: the run span, `fetch` and `write` under it, `found` under `fetch` | 1 | 0 |
| The same, killed with `SIGKILL` after the two steps | The same 4. The run span has status `ERROR`, `signal: signal KILL` | 1 | 0 |
| The same, with a third step that raises `ValueError`; exit status 1 | 5. The run span has `exit-code: exit status 1`, and the step `broken` has `ValueError` | 1 | 0 |
| The same with `Environment=NOBBY_OTEL=off` | 0 | 0 | 0 |

In every trace the run span's span id was the first 16 hex characters of the trace id, and it
was the one span with `NOBBY_SOURCE=harness`. The hand-written units set no `NOBBY_AGENT`:
their step and note spans have no `gen_ai.agent.name`, and only the run span has it
([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)).

### Where the harness sends no run span

| The run | Result |
|---|---|
| A unit named `s3other.service`, the same Python program | 4 spans: `invoke_agent s3other` sent by `nobby_harness.otel`, with no parent, and the steps under it. No span with `NOBBY_SOURCE=harness` |
| `sudo nobby run AGENT -- /usr/bin/python3 steps.py` | The same: the process's own root span and 0 spans whose parent is not in the trace |

### `TRACEPARENT` inside `libexec/sandbox`

| The unit | `$TRACEPARENT` of the agent's process |
|---|---|
| `ExecStart=libexec/sandbox -- COMMAND` | `00-`, the unit's `$INVOCATION_ID`, `-`, its first 16 characters, `-01` |
| `libexec/sandbox --long-running -- COMMAND` | Not set |
| The first, with `Environment=NOBBY_OTEL=off` | Not set |

### In `nobby telemetry show` and in a backend

`nobby telemetry show AGENT` printed the run span first, marked `sent by the harness`, and the
agent's spans indented under it, for the run that was killed and for the run with a failed
step. With `sudo nobby telemetry export honeycomb`, one run each of the Python agent, the
shell agent, the hand-written unit and the unit that is killed: in Honeycomb each trace had
the run span as its root span, with the agent's spans as its children, and the trace of the
killed run had status `ERROR` on its root span.

No template unit's journal had a line from `run-span`, and PID 1 logged no `multiple trigger
source candidates` line. Afterwards the agents and unit files were removed and the export
was stopped.

Not run on this build:

- An OpenTelemetry SDK in an agent, reading the `TRACEPARENT` that `libexec/sandbox` sets.
- A user unit (`systemctl --user`).
- A real OpenTelemetry Collector on TCP port 4318. The run above used a mock.
- A unit that sets `NOBBY_OTEL_ENDPOINT` to another address.
- A long-running Python agent that uses `otel.step`, and the Hermes Agent plugin.
- systemd 255 on Ubuntu 24.04.

## Run: the upgrade from 0.8.2, and another program on TCP port 4318

2026-12-08, a second virtual machine with no earlier test build: Ubuntu 26.04.1, systemd 259,
`nobby-agents-harness` 0.8.2 installed from the PPA. Every command was run as root. On 0.8.2
an agent was made with `nobby new` and its timer started, and a second unit was written by
hand: Python as `nobby-agents`, two `otel.step` blocks and one `otel.note`. A test build of
0.8.3 was then installed with `apt-get install` of the two package files.

| Check | Result |
|---|---|
| `apt-get install` | Exit status 0. No failed unit |
| `nobby-telemetry-proxy.service` | Enabled and active, listening on `127.0.0.1:4318` |
| The unit file `nobby new` wrote on 0.8.2 | Unchanged (same SHA-256). Its timer still active |
| `systemctl show` of that unit | `DropInPaths` names `10-nobby-run-span.conf`; `OnSuccess` names the template unit |
| `systemctl start` of the agent made on 0.8.2 | 2 spans stored. The run span is the root span. No span has a parent that is not in the trace |
| `systemctl start` of the unit written by hand, not edited | 4 spans stored. The run span is the root span. `fetch` and `write` are its children |
| `sudo nobby run` | 2 spans stored. The run span is the root span |
| `nobby telemetry list`, `sudo nobby check` | Both agents listed; `the telemetry proxy is running` |
| lintian on the two package files | Two `I:` tags. No warning and no error |

Then the telemetry proxy was stopped, a mock collector was started on `0.0.0.0:4318` (a
Python HTTP server that records each span it receives), and the two package files were
installed again. This is the machine of an owner who followed `docs/telemetry.md` of 0.8.2.

| Check | Before the change for [#60](https://github.com/dendrobates/nobby-agents-harness/issues/60) | With it |
|---|---|---|
| `apt-get install` | Exit status 0 | Exit status 0 |
| `nobby-telemetry-proxy.service` | `failed`, exit status 3, listed by `systemctl --failed` | `inactive`, result `success`, no failed unit |
| Its journal line | `127.0.0.1:4318 is in use by another program. That program keeps receiving what agents send, and this service does not start.` | The same |
| `sudo nobby check` | `the telemetry proxy is not running: port 4318 is held by python3` | The same |
| One run of the agent made on 0.8.2 | The collector received 1 span, whose parent is not in the trace. No run span | 2 spans. The run span is the root span |
| One run of the unit written by hand | The collector received 3 spans, 2 with a parent that is not in the trace. No run span | 4 spans. The run span is the root span |
| Run spans in the journal | 0 | 0 |
| Lines logged by `run-span` | 0 | 0 |

Afterwards the mock collector was stopped, the telemetry proxy started and was active, and
the agent and the unit were removed.

Not shown by this run: that the run span the mock collector received had no `nobby.source`
attribute, since the mock recorded names and ids only (the offline tests show it); and that
the template units cannot reach an address other than loopback, which rests on systemd's
`IPAddressDeny=any` and `IPAddressAllow=localhost`.

## Seen, and part of step 2

A Python agent's trace has two `invoke_agent` spans, one from `nobby_harness.otel` and the
run span. A shell agent's spans do not have the run span as parent. Both are step 2 of the
build order.

## Not tested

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
