# The run span: an `invoke_agent` span for each run, sent by the harness

Status: a proposal for
[#27](https://github.com/dendrobates/nobby-agents-harness/issues/27), written 2026-12-07.
Six decisions are made (see "Design decisions"); none is open. The four steps of the build order
are built. It is a feature of 0.8.3. The trigger was changed from `ExecStopPost=`
to `OnSuccess=` and `OnFailure=` on 2026-12-07
([#47](https://github.com/dendrobates/nobby-agents-harness/issues/47)).

## Defect: the root span is sent from inside the agent's process

The root span of a run, `invoke_agent NAME`, is sent by `nobby_harness.otel` from inside the
agent's process, in an `atexit` handler. So:

- An agent in any other language has no root span. Each span it records with
  `nobby-agent step` and `nobby-agent note` has no parent.
- A run that ends with a signal, an OOM kill or a `TimeoutStartSec=` timeout has no root
  span, in any language. The process that would have sent it is dead.
- Every attribute of the root span is the agent's own claim. Nothing on it is recorded
  outside the agent's process.

## Mechanism: `OnSuccess=` and `OnFailure=` template units

When an agent unit becomes `inactive` or `failed`, systemd starts a template unit of the
harness, and that unit's process sends the run span. The agent's code is not involved, and no
process is started with the agent unit's environment.

- **The package ships one drop-in**,
  `/usr/lib/systemd/system/agent-.service.d/10-nobby-run-span.conf`, which systemd applies to
  every unit whose name starts with `agent-`:

      [Unit]
      OnSuccess=nobby-run-span-success@%n.service
      OnFailure=nobby-run-span-failure@%n.service

      [Service]
      Environment=NOBBY_RUN_SPAN=1

- **Two template units**, `nobby-run-span-success@.service` and
  `nobby-run-span-failure@.service`, identical but for the name. Their `ExecStart=` is
  `/usr/libexec/nobby-agents-harness/run-span %i`, and `%i` is the agent unit's name, or that name followed by `.run-ID` for a run by
  `nobby run AGENT`.
- **systemd sets `$MONITOR_UNIT`, `$MONITOR_INVOCATION_ID`, `$MONITOR_SERVICE_RESULT`,
  `$MONITOR_EXIT_CODE` and `$MONITOR_EXIT_STATUS`** in the environment of a unit started
  through `OnSuccess=` or `OnFailure=` (systemd 251 and later). It sets them only when one
  unit names the triggered unit as its handler, through one dependency type
  (`systemd.exec(5)`). That is why there are two template units and not one, and why only
  the agent's own unit names the instance `agent-NAME.service`. `$MONITOR_SERVICE_RESULT` has the values of
  `$SERVICE_RESULT` in `systemd.exec(5)`: `success`, `exit-code`, `signal`, `oom-kill`, `timeout` and others.
- **The template unit has its own environment and sandboxing.** It runs as UID 0 with
  `CapabilityBoundingSet=CAP_DAC_OVERRIDE`, `NoNewPrivileges=yes`, `ProtectSystem=strict`,
  `RestrictAddressFamilies=AF_UNIX` and `IPAddressDeny=any`. The agent unit's `Environment=`
  and `EnvironmentFile=` do not apply to it.
- **`run-span` sends one span** to the telemetry proxy: `invoke_agent NAME`. Its status is
  `ERROR` unless `$MONITOR_SERVICE_RESULT` is `success`.
- **It connects to a Unix domain socket**, `/run/nobby-telemetry/harness.sock`, and not to
  TCP port 4318. The socket is in the telemetry proxy's `RuntimeDirectory=`, mode 0755, owned
  by the user `nobby-telemetry`, and has mode 0666. The telemetry proxy reads the peer's UID
  with `SO_PEERCRED` and accepts UID 0. It also accepts a peer whose systemd unit is
  `nobby-key-proxy.service` or `nobby-host-proxy.service` (`design/proxy-spans.md`), and
  closes every other connection before it reads a request.
- **No unit file is edited.** An agent created or adopted before the upgrade, and a unit
  written by hand, get the run span at their next run.
- **`nobby run AGENT`, as root, gets one too.** It runs the unit's `ExecStart=` command in a
  transient unit (`systemd-run`) named `agent-NAME.run-ID.service`, with a random ID for
  each run. The drop-in applies to that name, so `libexec/run-agent` passes no `OnSuccess=`
  or `OnFailure=`. `run-span` takes the agent's unit name from the instance name, and adds
  `nobby.run.trigger` with the value `manual`. The transient unit is the only unit that
  names its template unit instance as a handler, which systemd requires before it sets the
  `MONITOR_` variables
  ([#58](https://github.com/dendrobates/nobby-agents-harness/issues/58)). `nobby run
  AGENT -- COMMAND` runs another command in `agent-NAME.cmd-ID.service`, is not a run of
  the agent, and gets no run span: `run-span` sends nothing for that name
  (`design/agent-identity.md`, decision 21).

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

The harness sets `NOBBY_RUN_SPAN=1` in the environment of a run for which it tells systemd to
start `run-span`: the drop-in sets it for every unit named `agent-*.service`, which includes
the transient unit of `sudo nobby run AGENT`. In the transient unit of `nobby run AGENT --
COMMAND`, `libexec/run-agent` sets it to `0` in the command's environment. A process uses
the run span as its parent only with that variable and a valid `$INVOCATION_ID` (decision 6).

| Sender | With `NOBBY_RUN_SPAN=1` and `$INVOCATION_ID` | Without |
|---|---|---|
| `nobby-agent step` and `nobby-agent note`, from any language | A span with no enclosing step has the run span's id as its `parentSpanId` | No `parentSpanId`, as before |
| `nobby_harness.otel` | The same, for a step, a note and a model call. Its `atexit` handler sends no root span | Its own root span, `invoke_agent NAME`, sent at exit, as before |
| A process started by `nobby-agent step NAME -- COMMAND` | Its spans are under that step, and it sends no root span | Its own root span, under that step, as before |
| An agent's own OpenTelemetry SDK | `libexec/sandbox` sets `TRACEPARENT` (W3C Trace Context) to the run's trace id and the run span's id, unless the agent is a daemon or `TRACEPARENT` is already set. An SDK that reads `TRACEPARENT` from the environment joins the trace | `TRACEPARENT` is not set |

Without the variable: a unit with another name, a user unit, `nobby run AGENT -- COMMAND`,
and a process started outside systemd. The harness sends no run span for those.

`nobby_harness.otel` and `nobby-agent` ignore `TRACEPARENT`. They take a trace id and a
parent span id from `AGENT_TRACE_ID` and `AGENT_PARENT_SPAN` ([#59](https://github.com/dendrobates/nobby-agents-harness/issues/59)).

`TRACEPARENT` is not set for a daemon agent. Its run span is sent when it stops, and
each unit of its work, such as a turn of the Hermes Agent plugin, is a trace of its own with
the attribute `nobby.run_id`. With `TRACEPARENT` set, every span of an SDK in the agent would
be in one trace with no root span until the agent stops.

The root span that `nobby_harness.otel` sent had three attributes, `calls`, `steps` and
`errors`, and an error status when any step or model call had failed. With the run span as
root they are on no span, and the root span's status is `ERROR` only when
`$MONITOR_SERVICE_RESULT` is not `success`. A backend counts the spans of the trace.

## Inputs of `libexec/run-span`

- Its one argument: the agent unit's name, or that name followed by `.run-ID`, where the ID
  is 16 hexadecimal digits. With any other argument it sends nothing.
- The five `MONITOR_` variables, set by systemd. It reads no other variable from its
  environment.
- `/usr/bin/systemctl show` of the agent unit, for the `Environment` property: `NOBBY_AGENT`,
  `NOBBY_OTEL`, `NOBBY_OTEL_SERVICE` and `NOBBY_AGENT_KIND`. That property holds the unit's `Environment=` lines.
  The content of an `EnvironmentFile=` is not in it, so a file an agent can write sets none
  of them.
- `/usr/bin/systemctl show` of `$MONITOR_UNIT` and `/usr/bin/journalctl`, for the times.
- `/usr/bin/systemctl show` of the agent unit, for `ExecStart`, `User`, `MemoryMax` and
  `IPAddressDeny`; and of `$MONITOR_UNIT`, when it still holds the invocation, for
  `MemoryPeak`, `CPUUsageNSec` and `NRestarts` (decision 5).
- `/etc/nobby-agents/hosts/AGENT.conf`, the agent's egress allowlist, when the unit's
  `IPAddressDeny` is set: the number of entries in `names` (decision 5). Only root can write
  that file. The path is a constant in `run_span.py` and is not taken from the environment.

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
([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)). The admission of
those two units by their systemd unit is decision 18 of `design/agent-identity.md`, built as
implementation step 1 of `design/proxy-spans.md`. Neither service sends a span yet.

## `gen_ai.agent.name`

`run-span` takes the name from `NOBBY_AGENT` in the unit's `Environment=` lines, and
otherwise from the unit name: `agent-NAME.service` gives `NAME`. So the run span always has
`gen_ai.agent.name` (part of
[#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)), including for a unit
the harness did not write (decision 3).

## A daemon agent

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
| `nobby.run_id` | The invocation ID, which is the trace id. Added in release 0.8.6 (`span-context.md`) |
| `nobby.source` | `harness` |
| `process.exit.code` | `$MONITOR_EXIT_STATUS`, when `$MONITOR_EXIT_CODE` is `exited` |
| `error.type` | `$MONITOR_SERVICE_RESULT`, when it is not `success` |

The status message is `$MONITOR_SERVICE_RESULT` with the exit status or the signal name, such
as `oom-kill: signal KILL`.

Decision 5 adds what the harness and systemd know about the run
([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)). Built (step 2):

| Attribute | Value | Source |
|---|---|---|
| `nobby.version` | The harness's version, such as `0.8.3` | `nobby_harness.__version__` |
| `nobby.unit` | The agent unit's name, `agent-NAME.service` | The argument of `run-span` |
| `nobby.agent.kind` | The agent's kind, such as `hermes`. Omitted when not set | `NOBBY_AGENT_KIND` in the unit's `Environment=` lines |
| `nobby.agent.mode` | `daemon`, `scheduled`, `triggered` or `manual`. Omitted when systemd gave no answer | `agent_config.how()`: the option `--daemon` of `libexec/sandbox`, `TriggeredBy=` and `Restart=` (`agent-configuration.md`, since 0.8.7) |
| `nobby.model.service` | The model service the unit names. More than one: the names joined with commas, in the unit's order. Omitted when it names none | Each `--model NAME` given to `libexec/sandbox` in `ExecStart=` |
| `nobby.network.limited` | `true` or `false` | Whether the unit's `IPAddressDeny` property is set |
| `nobby.network.allowed_hosts` | The number of entries in the agent's egress allowlist. Omitted when `nobby.network.limited` is `false`, when the file cannot be parsed, and while its `watch` allows every host | `names` in `/etc/nobby-agents/hosts/AGENT.conf` |
| `nobby.memory.max` | Bytes. Omitted when the unit has no `MemoryMax=` | `MemoryMax` of the agent unit |
| `nobby.settings.kind` | `started` or `loaded_after_run`: whether the unit's settings on this span are those of the start record of the invocation or were read after the run (`agent-configuration.md`, step 7) | The start record, when there is one |
| `nobby.memory.peak` | Bytes | `MemoryPeak` of `$MONITOR_UNIT` |
| `nobby.cpu.time` | Seconds of CPU time | `CPUUsageNSec` of `$MONITOR_UNIT` |
| `nobby.restarts` | The unit's count of automatic restarts when this run ended | `NRestarts` of `$MONITOR_UNIT` |
| `process.owner` | The Unix user the unit runs as, and `root` when it has no `User=` | `User` of the agent unit |

- `process.owner` is the name in the OpenTelemetry semantic conventions (1.41.0, stability
  `development`). The conventions have no attribute for the others, so they are under `nobby.`.
- `service.version` is not used for the harness's version. It is the version of the service
  the span belongs to, which is the agent.
- An attribute whose value cannot be attributed to this invocation is omitted. `MemoryPeak`,
  `CPUUsageNSec` and `NRestarts` are read only when the `InvocationID` of `$MONITOR_UNIT` is
  still `$MONITOR_INVOCATION_ID`. A unit in `auto-restart` still holds the invocation that
  ended, until the restart.
- `MemoryMax`, `IPAddressDeny`, `ExecStart`, `User` and the egress allowlist are the unit's
  settings when `run-span` reads them, after the run. They are not the settings at the run's
  start.
- Through 0.8.6.1 `nobby.agent.mode` was omitted for a unit that does not run `libexec/sandbox`, and
  `nobby list` printed `scheduled` for such a unit. Since 0.8.7 both state how the unit runs
  (`agent-configuration.md`).
- `nobby.model.service` is one string. A query for an exact name does not match a unit that
  names two model services.
- A failure to read any of these leaves the run span with the six attributes of the first
  table.

Two attributes of decision 5 are not sent as decided, because systemd 259 does not report the
value for a finished invocation (`trials/run-span.md`). `nobby.run.trigger` is sent with one
value, `manual`, on the run span of `sudo nobby run AGENT`, which the harness knows from the
transient unit's name. It is omitted from every other run span.

- `nobby.run.trigger`. The unit's `ActivationDetails` property has the timer that started
  a run, and it is not cleared: after a start by `systemctl start` it still names the timer
  of the earlier run.
- `nobby.tasks.peak`. systemd has no such property, and `TasksCurrent` is not set for a
  unit that has stopped.

## Threats not mitigated

- **An agent sending a span with the run span's span id first.** The id is computable, and
  every agent can connect to TCP port 4318. Both spans are written to the journal. The
  agent's has no `NOBBY_SOURCE` field and no `nobby.source` attribute. The harness's has
  both.
- **An agent setting `nobby.source` in a protobuf field that the telemetry proxy does not
  inspect.** The telemetry proxy refuses `nobby.source` on TCP port 4318 in every attribute list
  of OTLP 1.44.0, in OTLP/JSON and OTLP/protobuf (`agent-identity.md`, decision 10). A later
  version of OTLP may add an attribute list it does not inspect. No journal entry has
  `NOBBY_SOURCE=harness` unless it came over the Unix domain socket. A check that has to be
  certain reads the journal, not the backend.
- **An agent sending spans with another agent's `gen_ai.agent.name`.** `nobby.source` says a
  harness process sent a span. It says nothing about which agent sent any other span: all
  agents run as one UID, and a TCP connection to 127.0.0.1 carries no peer credentials
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)).
- **A run with no run span.** When the telemetry proxy is not running, `connect()` fails and
  nothing is written. A unit with `Environment=NOBBY_OTEL=off` gets no run span. So the
  absence of a run span does not prove the unit did not run: the unit's own journal entries
  show that it ran, and its unit file shows `NOBBY_OTEL=off`.

## Not implemented

- With another program on TCP port 4318, such as an OpenTelemetry Collector,
  `nobby-telemetry-proxy.service` does not start and the Unix domain socket does not exist.
  `run-span` then sends the run span to `127.0.0.1:4318` over TCP, so that program receives
  each trace with its root span ([#60](https://github.com/dendrobates/nobby-agents-harness/issues/60)). That request has no `nobby.source`
  attribute: no program checks who sent it, and a collector does not reject `nobby.source`
  from an agent, so the attribute would prove nothing there. An agent can send a span with
  the run span's name and span id to that program, and nothing distinguishes the two.
  The machine stores no span in this arrangement.
- With nothing on TCP port 4318, because the owner disabled
  `nobby-telemetry-proxy.service`, no run span is sent and nothing is logged. The spans of
  the agent's own process are not received by any program either.
- `run-span` does not use a unit's `NOBBY_OTEL_ENDPOINT`. An agent whose unit sends its
  spans to another address gets its run span at the telemetry proxy, or at TCP port 4318,
  and not at that address. The trace at that address has no root span. `nobby check` names
  each agent unit that sets `NOBBY_OTEL_ENDPOINT`, `OTEL_EXPORTER_OTLP_ENDPOINT` or
  `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`. The supported route to another address is
  `nobby telemetry export` ([#61](https://github.com/dendrobates/nobby-agents-harness/issues/61)).
- It does not cover an agent started outside systemd, such as a script run from a shell.
  `nobby_harness.otel` sends its own root span there, as today.
- It does not delay or fail a run. The template unit is started after the agent unit is
  already `inactive` or `failed`, as a separate job, and its result does not affect the agent
  unit. The run span is sent after the unit stops, when systemd runs the template unit's job.
- The attributes of decision 5 are on the run span only. A daemon agent gets a run span
  when it stops or restarts, and the spans of its turns, model calls and tool calls are in
  other traces. No query on those spans can filter by these attributes. Spans from the key
  proxy and the egress proxy
  ([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)) are sent on the same
  socket and can have them. The telemetry proxy now identifies the sender of a request by its
  systemd unit (`design/agent-identity.md`). Adding these attributes to every span of an
  agent needs the proxy to rewrite requests, and is
  [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43), not built.
- A unit with `RestartMode=direct` does not pass through `failed` or `inactive` on restart,
  and systemd skips `OnSuccess=` and `OnFailure=`. Such a unit gets a run span only when it
  finally stops.
- A unit that is stopped by system shutdown may get no run span: systemd may not run the
  template unit's job before it exits.
- It needs systemd 251 or later, for the `MONITOR_` variables. Ubuntu 26.04 has 259 and
  Ubuntu 26.10 has 261.

## Design decisions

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
   Amended 2026-12-21 for release 0.8.6
   ([#83](https://github.com/dendrobates/nobby-agents-harness/issues/83)): a second value,
   `NOBBY_OTEL=harness`, disables what the agent's own process sends through
   `nobby_harness.otel` and `nobby-agent` and keeps the run span, the spans of the key proxy
   and the egress proxy, and `TRACEPARENT`. `off` is unchanged. Both values are reported by
   `nobby show`, `nobby list`, `nobby check` and `nobby-desktop`. The reason: with `off` a
   packaged or hand-written unit removed the record that the unit ran, and nothing said so.
   The table is in `docs/telemetry.md`, "What `NOBBY_OTEL` in an agent unit leaves".

2026-12-08:

5. The run span has what the harness and systemd know about the run: the attributes in
   the second table of "Attributes of the run span". Fourteen were decided and twelve are
   sent: systemd does not report `nobby.run.trigger` or `nobby.tasks.peak` for a finished
   invocation. An owner can then query a backend for the
   failed runs of agents with an egress allowlist, or the runs that were OOM killed and their
   `MemoryMax=`. The values come from systemd and root-owned files, on a span with
   `nobby.source`, so they are evidence and not unverified telemetry that the agent supplies.
   The alternatives were the six attributes of the first table only, and all of
   [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43) in 0.8.3: the same
   attributes as resource attributes on every span the agent's own process sends, and
   `host.name`. Those stay in [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43). The costs: `run-span`, a UID 0 process, reads one file that
   is not systemd's, the agent's egress allowlist; and for a daemon agent the
   attributes are on no span of a turn, a model call or a tool call (see "Not implemented").
6. A process uses the run span as its parent only where the harness says a run span is sent,
   with `NOBBY_RUN_SPAN=1` set by the drop-in and by `libexec/run-agent`, beside the
   `OnSuccess=` and `OnFailure=` they set. The note's first rule was a valid `$INVOCATION_ID`
   alone. A process has one in every systemd unit, and the harness sends a run span only for
   a unit named `agent-*.service` and for `sudo nobby run AGENT`: in a unit with another
   name, a user unit and `nobby run AGENT -- COMMAND`, an agent's spans would have named a
   parent span that is never sent, and `nobby_harness.otel` would have stopped sending the
   root span it sends there today. The cost: one more variable in an agent's environment. An
   agent that sets it for itself changes only the parent of its own spans.

## Unresolved design decisions

None.

## Implementation steps

Each step stops for review, and each is run in the trial virtual machine.

1. `run-span`, the drop-in, the two template units and the Unix domain socket: the run span
   with its name, times, status and `nobby.source`. Run for exit status 0, a non-zero exit
   status, `SIGKILL`, an OOM kill and a `TimeoutStartSec=` timeout, and checked that an agent
   inside bubblewrap cannot connect to the socket and that `nobby.source` is rejected on TCP
   port 4318. Built (`trials/run-span.md`).
2. The attributes of decision 5. Run for a scheduled agent, a daemon agent that
   restarts, an OOM kill at `MemoryMax=`, and an agent with and without an egress allowlist.
   Built (`trials/run-span.md`).
3. `parentSpanId`: `nobby-agent step` and `note`, `nobby_harness.otel` under a unit,
   `TRACEPARENT` from `libexec/sandbox`. Run with a shell agent and a Python agent, and
   checked in a backend. Built (`trials/run-span.md`).
4. `telemetry.md` with the list of attributes, the man page, and the row in
   `threat-model.md`. Written.

## Test coverage

Steps 1 to 3 were run in one virtual machine, Ubuntu 26.04.1, systemd 259, and against a hosted
backend. `trials/run-span.md` has what was run and what was not.

Not run:

- A second trigger for a unit while the template unit's instance for it is still running.
  systemd merges a start job into one that is already queued, so that run could get no run
  span.
- An agent adopted with `--in-place`, and one with `--cgroup`.
- The attributes of decision 5 on systemd 261. That systemd reports `MemoryPeak` and
  `CPUUsageNSec` for a unit that has stopped was shown on systemd 259 only.
- A unit that names more than one model service, and a unit whose `watch` has ended.
- The attributes of the run span on systemd 261. On Ubuntu 26.10 a run span was stored for
  each run of an agent from `nobby new` and of a unit written by hand
  (`trials/agent-identity.md`); its attributes were not read there.
- Whether a given OpenTelemetry SDK reads `TRACEPARENT` from its environment. Claude Code
  does. No SDK was run in an agent with the `TRACEPARENT` that `libexec/sandbox` sets.
- A user unit, and a daemon Python agent that uses `otel.step`.
