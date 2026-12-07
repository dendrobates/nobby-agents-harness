# A span for the run, for an agent in any language

Status: a proposal for issue #27, written 2026-12-07. One decision is made (see "Decided");
the rest are open. Nothing is built. It is a feature of 0.8.3.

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
- **After a run ends, however it ended**, systemd runs that line as the unit's user, outside
  the sandbox, and gives it the run's id, the result (`success`, `exit-code`, `signal`,
  `oom-kill`, `timeout`), and the exit status or the signal's name.
- **The program sends one span** to the telemetry proxy: `invoke_agent NAME`, from the start
  of the run to its end, an error unless the result is `success`.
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

## The agent's name

The program takes the name from the unit: `agent-NAME.service` gives `NAME`. `NOBBY_AGENT`
wins when the unit sets it. So the run's span always has a name (part of #28).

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
  every local port is open to every agent. Both spans are kept, and as designed above nothing
  on them says which one the harness sent. Decision 5 is about that. Spans from the two
  proxies (#13) have the same limit.
- **A run that leaves no span.** When the telemetry proxy is not running the send fails and
  nothing is kept. The run's own log in the journal is unaffected.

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

## Decisions still to make

| # | Question | Recommendation | Why | Other choice |
|---|---|---|---|---|
| 2 | What the span carries beyond the result (#43) | Decide with #43, before step 2 | One list, documented once | The result alone in 0.8.3 |
| 3 | A unit named `agent-*` that the harness did not write | Send for it too | It is an agent's unit by its name, and #28 gives it a name | Send only when `NOBBY_AGENT` is set |
| 4 | A run with `NOBBY_OTEL=off` in its unit | No span | The owner turned telemetry off for that agent | Send it anyway |
| 5 | How a reader tells a span the harness wrote from one an agent sent | The program runs with systemd's own privilege, not as the agent's user, and hands its span to the telemetry proxy by a path no agent can reach. The entry it keeps is marked as the harness's | A record that an agent could have written proves nothing about the agent. A check of what an agent did against what its owner declared needs a record the agent did not write. The same path serves the key proxy and the egress proxy (#13) | Leave it as a stated limit: the program runs as the agent's user and posts to the port every agent can reach |

Decision 5 has to be made before step 1 is built: it changes which user the program runs as
and how the span reaches the telemetry proxy.

## Build order

Each step stops for review, and each is shown in the trial machine.

1. The program and the drop-in: the span with its name, times and result. Shown for a normal
   end, a failure, a signal, a memory stop and a timeout.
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
