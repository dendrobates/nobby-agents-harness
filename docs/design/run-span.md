# The run span: an `invoke_agent` span for each run, sent by the harness

Status: a proposal for
[#27](https://github.com/dendrobates/nobby-agents-harness/issues/27), written 2026-12-07.
Four decisions are made (see "Decided"); one is open. Step 1 of the build order is built;
steps 2 and 3 are not. It is a feature of 0.8.3.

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

systemd runs a harness program in `ExecStopPost=` after every run of every agent unit. That
program sends the run span. The agent's code is not involved.

- **The package ships one drop-in**, `/usr/lib/systemd/system/agent-.service.d/`, which
  systemd applies to every unit whose name starts with `agent-`. It has one line:
  `ExecStopPost=-+/usr/libexec/nobby-agents-harness/run-span %n`.
- **The `+` prefix** makes systemd execute that line with full privileges: as root, without
  the unit's `User=`, and outside the unit's sandboxing. The `-` prefix means a non-zero exit
  status of `run-span` does not fail the unit.
- **systemd sets `$INVOCATION_ID`, `$SERVICE_RESULT`, `$EXIT_CODE` and `$EXIT_STATUS`** in
  the environment of `ExecStopPost=`. `$SERVICE_RESULT` is `success`, `exit-code`, `signal`,
  `oom-kill`, `timeout`, and so on.
- **`run-span` sends one span** to the telemetry proxy: `invoke_agent NAME`. Its start and
  end times are the unit's `ExecMainStartTimestampMonotonic` and
  `ExecMainExitTimestampMonotonic`. Its status is `ERROR` unless `$SERVICE_RESULT` is
  `success`.
- **It connects to a Unix domain socket**, `/run/nobby-telemetry/harness.sock`, and not to
  TCP port 4318. The socket is in the telemetry proxy's `RuntimeDirectory=`, mode 0700, owned
  by the user `nobby-telemetry`. The telemetry proxy reads the peer's UID with `SO_PEERCRED`
  and accepts UID 0 only.
- **No unit file is edited.** An agent created or adopted before the upgrade, and a unit
  written by hand, get the run span at their next run.
- **`nobby run AGENT`, as root, gets one too.** It runs the unit's `ExecStart=` command in a
  transient unit (`systemd-run`), which the drop-in does not apply to, so `libexec/run-agent`
  passes the same `ExecStopPost=` property to that transient unit. `nobby run AGENT --
  COMMAND` runs another command, is not a run of the agent, and gets no run span.

## Span and trace ids

systemd gives every start of a unit an invocation ID, `$INVOCATION_ID`, 128 bits. The harness
already uses it as the trace id. The run span's span id is the first 16 hex characters of the
invocation ID. Any process of the run can compute the run span's id before the span exists,
with no IPC.

| Sender | What changes |
|---|---|
| `nobby-agent step` and `nobby-agent note`, from any language | A span with no enclosing step sets `parentSpanId` to the run span's id |
| `nobby_harness.otel`, under a unit | The same. Its `atexit` handler no longer sends a root span |
| `nobby_harness.otel`, with no `$INVOCATION_ID` | As today: its own root span, sent at exit |
| An agent's own OpenTelemetry SDK | `libexec/sandbox` sets `TRACEPARENT` (W3C Trace Context) to the run's trace id and the run span's id. An SDK that reads `TRACEPARENT` from the environment joins the trace. One that does not is unchanged |

The library's root span carried three counters: `calls`, `steps` and `errors`. Under a unit
they are no longer on the root span. A backend counts the spans of the trace.

## The `nobby.source` attribute

`run-span` reads no file and no variable that an agent can write: only what systemd sets in
the `ExecStopPost=` environment, the unit's `Environment=` lines, which only root can change,
and `/proc/self/cgroup`. It runs under `python3 -I`, so `PYTHONPATH` and the other `PYTHON*`
variables of the unit are ignored. A unit that uses `EnvironmentFile=` with a file its agent
can write lets that agent set `NOBBY_AGENT` and `NOBBY_OTEL` for `run-span`; no unit the
harness writes does.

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

`run-span` takes the name from `$NOBBY_AGENT` when the unit sets it, and otherwise from the
unit name: `agent-NAME.service` gives `NAME`. So the run span always has
`gen_ai.agent.name` (part of
[#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)), including for a unit
the harness did not write (decision 3).

## A long-running agent

A unit with `Type=exec` and `Restart=` gets one run span each time it stops, covering the time
from `ExecMainStartTimestamp` to the stop. That span is a trace of its own: a turn recorded by
the Hermes Agent plugin has its own trace id and is not a child of it. Each restart has a new
invocation ID, and so its own run span.

## Attributes of the run span

| Attribute | Value |
|---|---|
| `gen_ai.operation.name` | `invoke_agent` |
| `gen_ai.agent.name` | The agent's name |
| `gen_ai.conversation.id` | The trace id |
| `nobby.source` | `harness` |
| `process.exit.code` | `$EXIT_STATUS`, when `$EXIT_CODE` is `exited` |
| `error.type` | `$SERVICE_RESULT`, when it is not `success` |

The status message is `$SERVICE_RESULT` with the exit status or the signal name, such as
`oom-kill: signal KILL`. What else the harness knows about a run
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
- It does not delay or fail a run. `run-span` always exits 0, the `ExecStopPost=` line has
  the `-` prefix, and `connect()`, `send()` and `recv()` have a 2 second timeout.

## Decided

2026-12-07:

1. The run span is sent from outside the agent's process, by a program in `ExecStopPost=`,
   through a drop-in the package ships for every `agent-*.service`. It has to work for an
   agent in any language, and for a run that was killed. The alternatives were:
   `libexec/sandbox` as the parent process (today it calls `exec` on bubblewrap; after an OOM kill
   systemd stops the unit, `OOMPolicy=stop`, which kills it too; and it never sees
   `$SERVICE_RESULT`); a wrapper
   command in `ExecStart=` (the same losses, and every unit file edited); and a line in the
   guide.
2. A reader can tell a span the harness sent from a span an agent sent, in the journal and
   in a backend. `run-span` runs as root (`+` prefix) and connects to a Unix domain socket
   that only UID 0 is accepted on (`SO_PEERCRED`); the journal entry has `NOBBY_SOURCE` and
   the span has `nobby.source`; and the telemetry proxy rejects `nobby.source` on TCP port
   4318. A record an agent could have written is no evidence of what the agent did, and
   checking what an agent did against what its owner declared needs that evidence. The
   alternatives were the journal field without the rejection on the port, and a documented
   limitation. The cost: the telemetry proxy now rejects some requests on the port, where
   before it accepted every well-formed one.
3. Every unit named `agent-*.service` gets the run span, whoever wrote the unit file. A unit
   an owner wrote by hand is observed with nothing to set up, and a run always has
   `gen_ai.agent.name`, from the unit name. The alternative was to send only for a unit that
   sets `NOBBY_AGENT`. The cost: a unit of other software with such a name is listed as an
   agent, until its owner sets `NOBBY_OTEL=off` in it (decision 4).
4. A unit with `Environment=NOBBY_OTEL=off` gets no run span. One setting disables telemetry
   for an agent: what its own process sends, and what the harness sends about it. The
   setting is in the unit file, which only root can write, so an agent cannot set it for
   itself. The alternative was to send the run span anyway.

## Decisions still to make

| # | Question | Recommendation | Why | Other choice |
|---|---|---|---|---|
| 5 | Which attributes the run span has beyond the ones above ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)) | Decide with #43, before step 2 | One list, documented once | Only the attributes above in 0.8.3 |

## Build order

Each step stops for review, and each is run in the trial virtual machine.

1. `run-span`, the drop-in and the Unix domain socket: the run span with its name, times,
   status and `nobby.source`. Run for exit status 0, a non-zero exit status, `SIGKILL`, an
   OOM kill and a `TimeoutStartSec=` timeout, and checked that an agent inside bubblewrap
   cannot connect to the socket and that `nobby.source` is rejected on TCP port 4318. Built
   (`trials/run-span.md`).
2. `parentSpanId`: `nobby-agent step` and `note`, `nobby_harness.otel` under a unit,
   `TRACEPARENT` from `libexec/sandbox`. Run with a shell agent and a Python agent, and
   checked in a backend.
3. `telemetry.md`, the man page, and the row in `threat-model.md`.

## Not proven

Step 1 was run in one virtual machine, Ubuntu 26.04.1, systemd 259, and against a hosted
backend. `trials/run-span.md` has what was run and what was not.

Not run:

- A unit with `Restart=on-failure` that systemd restarts after a failure.
- An agent adopted with `--in-place`, and one with `--groups`.
- systemd 255, on Ubuntu 24.04.
- Whether a given OpenTelemetry SDK reads `TRACEPARENT` from its environment. Claude Code
  does.
