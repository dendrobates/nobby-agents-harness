# The run span: an `invoke_agent` span for each run, sent by the harness

Status: a proposal for
[#27](https://github.com/dendrobates/nobby-agents-harness/issues/27), written 2026-12-07.
Four decisions are made (see "Decided"); one is open. Step 1 of the build order is built;
steps 2 and 3 are not. It is a feature of 0.8.3. The trigger was changed from `ExecStopPost=`
to `OnSuccess=` and `OnFailure=` on 2026-12-07
([#47](https://github.com/dendrobates/nobby-agents-harness/issues/47)).

## The problem

The root span of a run, `invoke_agent NAME`, is sent by `nobby_harness.otel` from inside the
agent's process, in an `atexit` handler. So:

- An agent in any other language has no root span. Each span it records with
  `nobby-agent step` and `nobby-agent note` has no parent.
- A run that ends with a signal, an OOM kill or a `TimeoutStartSec=` timeout has no root
  span, in any language. The process that would have sent it is dead.
- Every attribute of the root span is the agent's own claim. Nothing on it is recorded
  outside the agent's process.

## The design in short

When an agent unit becomes `inactive` or `failed`, systemd starts a template unit of the
harness, and that unit's process sends the run span. The agent's code is not involved, and no
process is started with the agent unit's environment.

- **The package ships one drop-in**,
  `/usr/lib/systemd/system/agent-.service.d/10-nobby-run-span.conf`, which systemd applies to
  every unit whose name starts with `agent-`:

      [Unit]
      OnSuccess=nobby-run-span-success@%n.service
      OnFailure=nobby-run-span-failure@%n.service

- **Two template units**, `nobby-run-span-success@.service` and
  `nobby-run-span-failure@.service`, identical but for the name. Their `ExecStart=` is
  `/usr/libexec/nobby-agents-harness/run-span %i`, and `%i` is the agent unit's name.
- **systemd sets `$MONITOR_UNIT`, `$MONITOR_INVOCATION_ID`, `$MONITOR_SERVICE_RESULT`,
  `$MONITOR_EXIT_CODE` and `$MONITOR_EXIT_STATUS`** in the environment of a unit started
  through `OnSuccess=` or `OnFailure=` (systemd 251 and later). It sets them only when one
  dependency type leads to the triggered unit, which is why there are two template units and
  not one. `$MONITOR_SERVICE_RESULT` is `success`, `exit-code`, `signal`, `oom-kill`,
  `timeout`, and so on.
- **The template unit has its own environment and sandboxing.** It runs as UID 0 with
  `CapabilityBoundingSet=CAP_DAC_OVERRIDE`, `NoNewPrivileges=yes`, `ProtectSystem=strict`,
  `RestrictAddressFamilies=AF_UNIX` and `IPAddressDeny=any`. The agent unit's `Environment=`
  and `EnvironmentFile=` do not apply to it.
- **`run-span` sends one span** to the telemetry proxy: `invoke_agent NAME`. Its status is
  `ERROR` unless `$MONITOR_SERVICE_RESULT` is `success`.
- **It connects to a Unix domain socket**, `/run/nobby-telemetry/harness.sock`, and not to
  TCP port 4318. The socket is in the telemetry proxy's `RuntimeDirectory=`, mode 0700, owned
  by the user `nobby-telemetry`. The telemetry proxy reads the peer's UID with `SO_PEERCRED`
  and accepts UID 0 only.
- **No unit file is edited.** An agent created or adopted before the upgrade, and a unit
  written by hand, get the run span at their next run.
- **`nobby run AGENT`, as root, gets one too.** It runs the unit's `ExecStart=` command in a
  transient unit (`systemd-run`), which the drop-in does not apply to, so `libexec/run-agent`
  passes the same `OnSuccess=` and `OnFailure=` properties to that transient unit. `nobby run
  AGENT -- COMMAND` runs another command, is not a run of the agent, and gets no run span.

## Start and end times

`run-span` runs after the agent unit has stopped, so the unit may already hold another
invocation.

1. `systemctl show` of `$MONITOR_UNIT`: when its `InvocationID` is still
   `$MONITOR_INVOCATION_ID`, the times are `ExecMainStartTimestampMonotonic` and
   `ExecMainExitTimestampMonotonic`, converted from `CLOCK_MONOTONIC`.
2. Otherwise the unit has restarted, or it was the transient unit of `nobby run AGENT` and is
   unloaded. The times are then the first and last `__REALTIME_TIMESTAMP` of PID 1's journal
   entries with `INVOCATION_ID=$MONITOR_INVOCATION_ID`: the unit's `Starting` or `Started`
   entry, and its `Deactivated` or `Failed` entry.
3. With neither, start and end are both the current time.

## Span and trace ids

systemd gives every start of a unit an invocation ID, 128 bits. The harness already uses it
as the trace id. The run span's span id is the first 16 hex characters of the invocation ID.
Any process of the run can compute the run span's id before the span exists, with no IPC.

| Sender | What changes |
|---|---|
| `nobby-agent step` and `nobby-agent note`, from any language | A span with no enclosing step sets `parentSpanId` to the run span's id |
| `nobby_harness.otel`, under a unit | The same. Its `atexit` handler no longer sends a root span |
| `nobby_harness.otel`, with no `$INVOCATION_ID` | As today: its own root span, sent at exit |
| An agent's own OpenTelemetry SDK | `libexec/sandbox` sets `TRACEPARENT` (W3C Trace Context) to the run's trace id and the run span's id. An SDK that reads `TRACEPARENT` from the environment joins the trace. One that does not is unchanged |

The library's root span carried three counters: `calls`, `steps` and `errors`. Under a unit
they are no longer on the root span. A backend counts the spans of the trace.

## What `run-span` reads

- Its one argument, the agent unit's name.
- The five `MONITOR_` variables, set by systemd. It reads no other variable from its
  environment.
- `/usr/bin/systemctl show` of the agent unit, for the `Environment` property: `NOBBY_AGENT`,
  `NOBBY_OTEL` and `NOBBY_OTEL_SERVICE`. That property holds the unit's `Environment=` lines.
  The content of an `EnvironmentFile=` is not in it, so a file an agent can write sets none
  of the three.
- `/usr/bin/systemctl show` of `$MONITOR_UNIT` and `/usr/bin/journalctl`, for the times.

Both programs are run by absolute path with an empty environment. `libexec/run-span` starts
Python with `-I`.

## The `nobby.source` attribute

- **In the journal:** the entry of a span received on the Unix domain socket has the field
  `NOBBY_SOURCE=harness`. The telemetry proxy never sets that field for a span received on
  TCP port 4318.
- **In a backend:** the span has the attribute `nobby.source` with the value `harness`. On
  TCP port 4318 the telemetry proxy rejects, with HTTP 400, an OTLP/JSON request in which
  any resource, scope, span, span event or span link has an attribute with the key
  `nobby.source`.

The key proxy and the egress proxy use the same socket when they send spans
([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)).

## `gen_ai.agent.name`

`run-span` takes the name from `NOBBY_AGENT` in the unit's `Environment=` lines, and
otherwise from the unit name: `agent-NAME.service` gives `NAME`. So the run span always has
`gen_ai.agent.name` (part of
[#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)), including for a unit
the harness did not write (decision 3).

## A long-running agent

A unit with `Type=exec` and `Restart=` gets one run span each time its main process exits or
it is stopped. With the default `RestartMode=normal` the unit passes through `failed` or
`inactive` before systemd restarts it, and `OnFailure=` or `OnSuccess=` is triggered each
time. The run span is a trace of its own: a turn recorded by the Hermes Agent plugin has its
own trace id and is not a child of it. Each restart has a new invocation ID, and so its own
run span.

When a unit is stopped while it waits in `auto-restart`, systemd triggers `OnFailure=` a
second time for the same invocation. The telemetry proxy remembers the last 4096 trace id and
span id pairs it received on the socket. A request whose spans were all received before is
answered 200, and is neither written to the journal nor forwarded.

## Attributes of the run span

| Attribute | Value |
|---|---|
| `gen_ai.operation.name` | `invoke_agent` |
| `gen_ai.agent.name` | The agent's name |
| `gen_ai.conversation.id` | The trace id |
| `nobby.source` | `harness` |
| `process.exit.code` | `$MONITOR_EXIT_STATUS`, when `$MONITOR_EXIT_CODE` is `exited` |
| `error.type` | `$MONITOR_SERVICE_RESULT`, when it is not `success` |

The status message is `$MONITOR_SERVICE_RESULT` with the exit status or the signal name, such
as `oom-kill: signal KILL`. What else the harness knows about a run
([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)) is decision 5:
`MemoryMax=` and the other resource limits, the model service, whether `IPAddressDeny=` is
set, `NRestarts`, `MemoryPeak`.

## What it does not prevent

- **An agent sending a span with the run span's span id first.** The id is computable, and
  every agent can connect to TCP port 4318. Both spans are written to the journal. The
  agent's has no `NOBBY_SOURCE` field and no `nobby.source` attribute. The harness's has
  both.
- **An agent setting `nobby.source` in an OTLP/protobuf request.** The telemetry proxy does
  not parse protobuf (`telemetry-delivery.md`, decision 6): it forwards the request body to
  the backend unchanged. It writes no journal entry for such a request, so no journal entry
  has `NOBBY_SOURCE=harness` unless it came over the Unix domain socket. A check that has to
  be certain reads the journal, not the backend.
- **An agent sending spans with another agent's `gen_ai.agent.name`.** `nobby.source` says a
  harness process sent a span. It says nothing about which agent sent any other span: all
  agents run as one UID, and a TCP connection to 127.0.0.1 carries no peer credentials
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)).
- **A run with no run span.** When the telemetry proxy is not running, `connect()` fails and
  nothing is written. A unit with `Environment=NOBBY_OTEL=off` gets no run span. So the
  absence of a run span does not prove the unit did not run: the unit's own journal entries
  show that it ran, and its unit file shows `NOBBY_OTEL=off`.

## What it does not do

- With no telemetry proxy on the machine, because the owner disabled
  `nobby-telemetry-proxy.service` or runs an OpenTelemetry Collector on TCP port 4318, the
  Unix domain socket does not exist and no run span is sent. A collector does not reject
  `nobby.source` from an agent, so the attribute would prove nothing there.
- It does not cover an agent started outside systemd, such as a script run from a shell.
  `nobby_harness.otel` sends its own root span there, as today.
- It does not delay or fail a run. The template unit is started after the agent unit is
  already `inactive` or `failed`, as a separate job, and its result does not affect the agent
  unit. The run span is therefore written a short time after the unit stops, not before.
- A unit with `RestartMode=direct` does not pass through `failed` or `inactive` on restart,
  and systemd skips `OnSuccess=` and `OnFailure=`. Such a unit gets a run span only when it
  finally stops.
- A unit that is stopped by system shutdown may get no run span: systemd may not run the
  template unit's job before it exits.
- It needs systemd 251 or later, for the `MONITOR_` variables. Ubuntu 24.04 has 255.

## Decided

2026-12-07:

1. The run span is sent from outside the agent's process, by a process systemd starts when
   the unit stops, through a drop-in the package ships for every `agent-*.service`. It has to
   work for an agent in any language, and for a run that was killed. The alternatives were:
   `libexec/sandbox` as the parent process (today it calls `exec` on bubblewrap; after an OOM
   kill systemd stops the unit, `OOMPolicy=stop`, which kills it too; and it never sees the
   service result); a wrapper command in `ExecStart=` (the same losses, and every unit file
   edited); and a line in the guide.

   Amended the same day
   ([#47](https://github.com/dendrobates/nobby-agents-harness/issues/47)): the trigger is
   `OnSuccess=` and `OnFailure=` with two template units, not `ExecStopPost=` with the `+`
   prefix. A `+` command runs as UID 0 with the agent unit's environment. For a unit with an
   `EnvironmentFile=` its agent can write, that gave the agent code execution as root through
   `PATH` and `LD_PRELOAD`. `/usr/bin/env -i` as the `ExecStopPost=` command does not close
   it: the dynamic loader processes `LD_PRELOAD` in `env` itself before `env` clears the
   environment, and systemd has no per-command option to drop the unit's environment.
2. A reader can tell a span the harness sent from a span an agent sent, in the journal and
   in a backend. `run-span` runs as UID 0 in a unit of the harness and connects to a Unix
   domain socket on which only UID 0 is accepted (`SO_PEERCRED`); the journal entry has
   `NOBBY_SOURCE` and the span has `nobby.source`; and the telemetry proxy rejects
   `nobby.source` on TCP port 4318. A record an agent could have written is no evidence of
   what the agent did, and checking what an agent did against what its owner declared needs
   that evidence. The alternatives were the journal field without the rejection on the port,
   and a documented limitation. The cost: the telemetry proxy now rejects some requests on
   the port, where before it accepted every well-formed one.
3. Every unit named `agent-*.service` gets the run span, whoever wrote the unit file. A unit
   an owner wrote by hand is observed with nothing to set up, and a run always has
   `gen_ai.agent.name`, from the unit name. The alternative was to send only for a unit that
   sets `NOBBY_AGENT`. The cost: a unit of other software with such a name is listed as an
   agent, until its owner sets `NOBBY_OTEL=off` in it (decision 4).
4. A unit with `Environment=NOBBY_OTEL=off` gets no run span. One setting disables telemetry
   for an agent: what its own process sends, and what the harness sends about it. The
   setting is read from the unit's `Environment=` lines, which only root can write, so an
   agent cannot set it for itself. The alternative was to send the run span anyway.

## Decisions still to make

| # | Question | Recommendation | Why | Other choice |
|---|---|---|---|---|
| 5 | Which attributes the run span has beyond the ones above ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)) | Decide with #43, before step 2 | One list, documented once | Only the attributes above in 0.8.3 |

## Build order

Each step stops for review, and each is run in the trial virtual machine.

1. `run-span`, the drop-in, the two template units and the Unix domain socket: the run span
   with its name, times, status and `nobby.source`. Run for exit status 0, a non-zero exit
   status, `SIGKILL`, an OOM kill and a `TimeoutStartSec=` timeout, and checked that an agent
   inside bubblewrap cannot connect to the socket and that `nobby.source` is rejected on TCP
   port 4318. Built (`trials/run-span.md`).
2. `parentSpanId`: `nobby-agent step` and `note`, `nobby_harness.otel` under a unit,
   `TRACEPARENT` from `libexec/sandbox`. Run with a shell agent and a Python agent, and
   checked in a backend.
3. `telemetry.md`, the man page, and the row in `threat-model.md`.

## Not proven

Step 1 was run in one virtual machine, Ubuntu 26.04.1, systemd 259, and against a hosted
backend. `trials/run-span.md` has what was run and what was not.

Not run:

- A second trigger for a unit while the template unit's instance for it is still running.
  systemd merges a start job into one that is already queued, so that run could get no run
  span.
- An agent adopted with `--in-place`, and one with `--cgroup`.
- systemd 255, on Ubuntu 24.04.
- Whether a given OpenTelemetry SDK reads `TRACEPARENT` from its environment. Claude Code
  does.
