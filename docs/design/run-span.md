# A span for the run, for an agent in any language

Status: a proposal for issue #27, written 2026-12-07. Four decisions are made (see "Decided");
one is open. Nothing is built. It is a feature of 0.8.3.

## The problem

The run's span, `invoke_agent NAME`, is sent by the Python library, from inside the agent, when
the process exits normally. So:

- An agent written in any other language has none. Each step and note it records with
  `nobby-agent step` and `note` is a root of its own.
- A run ended by a signal, a memory stop or a timeout has none, in any language. The process
  that would have sent it is gone.
- What the span says is what the agent says. Nothing in it comes from outside the agent.

## The design in short

systemd starts a program of the harness after every run of every agent, and that program
sends the run's span. The agent's code has no part in it.

- **The package ships one drop-in**, `agent-.service.d/`, which systemd applies to every unit
  named `agent-*.service`. It holds one line, an `ExecStopPost`.
- **After a run ends, however it ended**, systemd runs that line as root, not as the agent's
  user, outside the sandbox, and gives it the run's id, the result (`success`, `exit-code`,
  `signal`, `oom-kill`, `timeout`), and the exit status or the signal's name.
- **The program sends one span** to the telemetry proxy: `invoke_agent NAME`, from the start
  of the run to its end, an error unless the result is `success`.
- **It hands the span over on a Unix socket that only root can open**, and not on port 4318.
  The telemetry proxy marks what arrives there as the harness's own.
- **No unit is edited.** An agent made or adopted before the upgrade, and a unit written by
  hand, get the span at their next run.

## What makes the run's span the parent

One run of a unit has one id from systemd, `INVOCATION_ID`. It is the trace id today. The
run's span id is the first 16 characters of it. Anything in the run can work that out before
the span exists, with nothing passed between processes.

| Sender | What changes |
|---|---|
| `nobby-agent step` and `note`, from any language | A step or note with no step around it names the run's span as its parent |
| The Python library, under a unit | The same. It no longer sends a root of its own |
| The Python library, outside systemd | As today: its own root, sent at exit |
| An agent's own OpenTelemetry library | The sandbox sets `TRACEPARENT` to the run's trace and span. A library that reads it joins the trace. One that does not is unchanged |

The Python root carried three counts: `calls`, `steps` and `errors`. Under a unit they are no
longer on the root. A backend counts the spans of the trace.

## What marks the harness's own span

The program reads nothing an agent wrote: what systemd gives it, and the unit's own settings,
which only root writes.

- **On the machine:** the journal entry of a span that came over the socket carries a field
  saying so. The telemetry proxy writes that field for no span that came over the port.
- **In a backend:** the span carries one attribute that says the harness wrote it. On port
  4318 the telemetry proxy refuses a span it can read that carries that attribute, so an agent
  cannot claim it there.

The same socket is for the key proxy and the egress proxy, when they send spans (#13).

## The agent's name

The program takes the name from the unit: `agent-NAME.service` gives `NAME`. `NOBBY_AGENT`
wins when the unit sets it. So the run's span always has a name (part of #28). That holds for
a unit the harness did not write too (decision 3).

## A long-running agent

Its span is sent at each stop and covers the time it was up. It is a trace of its own: a turn
recorded by the Hermes Agent plugin is its own trace and is not put under it. Each restart is
a run with its own id, and so its own span.

## What the span carries

The agent's name, the times, the result, and the exit status or the signal. What else the
harness knows about a run (#43) is a decision of its own: the limits, the model service,
whether the network is limited, the restart count, peak memory.

## What it does not prevent

- **An agent sending a span with the run's span id first.** The id can be worked out, and
  every local port is open to every agent. Both spans are kept. The agent's has no mark, and
  the harness's has.
- **An agent claiming the mark in a request the telemetry proxy cannot read.** A request as
  protobuf is sent on to a backend as it came (`telemetry-delivery.md`, decision 6), the
  attribute in it. On the machine such a request is not kept, so the journal has no entry with
  a mark that the harness did not write. A check that has to be certain reads the journal.
- **An agent sending spans under another agent's name.** The mark says the harness wrote a
  span. It says nothing about which agent sent any other span: all agents run as one user and
  the port does not say who connects (#46).
- **A run that leaves no span.** When the telemetry proxy is not running the send fails and
  nothing is kept. A run whose unit sets `NOBBY_OTEL=off` sends none. So no span is not proof
  that an agent did not run: the run's own log in the journal says that it ran, and the unit
  says that telemetry is off.

## What it does not do

- It does not cover an agent started outside systemd, such as a script run from a terminal.
  The Python library's own root is the only one there, as today.
- It does not delay or fail a run. The send has a short time limit, and the program's own
  failure is not the unit's.

## Decided

2026-12-07:

1. The run's span is written from outside the agent, by a program systemd starts after the
   run, through a drop-in the package ships for every `agent-*.service`. It has to work for an
   agent in any language, and for a run that was killed. The other choices were the sandbox
   launcher (it is replaced by the sandbox today, a memory stop ends it with the agent, and it
   never learns systemd's result), a command in the unit's start line (the same losses, and
   every unit edited), and a line in the guide.
2. A reader can tell the harness's own span from one an agent sent, on the machine and in a
   backend. The program runs as root and hands its span to the telemetry proxy on a socket
   only root can open; the entry and the span are marked; and the telemetry proxy refuses the
   mark on the port. A record an agent could have written is no evidence of what the agent
   did, and a check of what an agent did against what its owner declared needs that evidence.
   The other choices were a mark on the machine only, and a stated limit. The cost: the
   telemetry proxy now refuses something on the port, where before it took every request.
3. Every unit named `agent-*.service` gets the run's span, whoever wrote the unit. A unit an
   owner wrote by hand is observed with nothing to set up, and a run always has a name, the
   unit's. The other choice was to send only for a unit that sets `NOBBY_AGENT`. The cost: a
   unit of other software that has such a name is listed as an agent, until its owner turns
   telemetry off in that unit (decision 4).
4. A run whose unit sets `NOBBY_OTEL=off` gets no span. One setting turns off telemetry for an
   agent, what its own process sends and what the harness sends about it. The setting is in the
   unit, which only root writes, so an agent cannot set it for itself. The other choice was to
   send the span anyway.

## Decisions still to make

| # | Question | Recommendation | Why | Other choice |
|---|---|---|---|---|
| 5 | What the span carries beyond the result (#43) | Decide with #43, before step 2 | One list, documented once | The result alone in 0.8.3 |

## Build order

Each step stops for review, and each is shown in the trial machine.

1. The program, the drop-in and the socket: the span with its name, times, result and mark.
   Shown for a normal end, a failure, a signal, a memory stop and a timeout, and that an
   agent in the sandbox cannot open the socket or claim the mark on the port.
2. The parent: `nobby-agent step` and `note`, the Python library under a unit, `TRACEPARENT`
   from the sandbox. Shown with a shell agent and a Python agent, in a backend.
3. `telemetry.md`, the man page, and the threat model's row.

## Not proven

Shown, 2026-12-07, one virtual machine, Ubuntu 26.04.1, systemd 259: a drop-in in
`agent-.service.d` ran after three units named `agent-*` ended, as each unit's user. It was
given `success`; `exit-code` with status 3; and `signal` with `KILL`; and the run's id each
time. `systemctl show` gave it the start time, the restart count, peak memory and CPU time.

Not shown:

- A memory stop and a timeout.
- A program started by the drop-in with systemd's own privilege, and a path to the telemetry
  proxy that an agent in the sandbox cannot reach.
- A send to port 4318 from `ExecStopPost`, for an agent with a limited network.
- The start time to better than a second.
- A long-running agent, and a restart.
- systemd on Ubuntu 24.04.
- That an OpenTelemetry library reads `TRACEPARENT` from its environment. Claude Code does.
