# Telemetry

Every run of an agent is one trace. The harness sends spans in OpenTelemetry format, with
the GenAI attribute names, so any OTLP backend can show what an agent did, which models
it called, how many tokens it used and what failed. Nothing has to be set up: the spans are
stored on this machine, and one command exports them to a backend.

## Where spans go

The package starts one service, the telemetry proxy (`nobby-telemetry-proxy.service`). It
listens on `127.0.0.1:4318`, the OTLP/HTTP port every agent sends to, and stores each span
as one journal entry. Nothing leaves the machine.

    nobby telemetry list
    nobby telemetry show AGENT

`list` prints one line for each agent that sent a span today: its traces, how many failed, the
tokens its model calls used, and when the last one ended. The column is `TRACES`: for a
scheduled agent a trace is one run of its unit, and for a long-running agent it is one
conversation or task, while the unit runs once. `show` prints one agent's runs,
the latest first, and the spans of each run under its root span. `--since` takes what
`journalctl --since` takes. Both read the system journal: run them as root, or as a member
of the group `adm` or `systemd-journal`.

Every span is in the journal in full, with each attribute as a field of its own. Any other
question is a `journalctl` query:

    journalctl NOBBY_TELEMETRY=span NOBBY_AGENT=NAME
    journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=oom-kill
    journalctl NOBBY_TRACE_ID=ID

`sudo nobby check` has a line for telemetry: whether the telemetry proxy is running, how
many spans it stored today, and where they are exported.

To turn the service off: `sudo systemctl disable --now nobby-telemetry-proxy.service`.

## Export to a backend

    sudo nobby telemetry export honeycomb

The command prompts for the backend's key and does not echo it. It stores the key as a
secret that only the telemetry proxy's unit loads, checks that the backend accepts the key,
and restarts the telemetry proxy. The telemetry proxy then also forwards every request it
accepts to the backend, unchanged, with the key added. The key is in no agent's
environment. A backend on another machine is reached through the egress proxy, which lets
the telemetry proxy reach that backend's host and no other.

The package ships one backend, `honeycomb`. For another OTLP/HTTP backend, or your own
OpenTelemetry Collector, give it a name and a URL:

    sudo nobby telemetry export NAME --address URL --header HEADER
    sudo nobby telemetry export NAME --address http://127.0.0.1:PORT

With `--header` the command prompts for a key and sends it in that header. Without it, no
key is sent.

    nobby telemetry export
    sudo nobby telemetry export off

The first prints where telemetry is exported and lists the backends. The second stops the
export. Spans are stored in the journal either way.

## What is recorded without any code

- The run span: one `invoke_agent NAME` span for every run of a unit named
  `agent-*.service`, and for `sudo nobby run AGENT`. See the next section.
- A model call made through the library: `model.ask`, and the older `claude_call` and
  `local_call`. One span each, with the agent, model, provider, token counts, duration
  and outcome.

A call an agent makes with its own client is not recorded, unless the agent is one the
harness has a plugin for. See "An adopted agent: the plugin for Hermes Agent".

## The run span

When an agent's unit stops, systemd starts a unit of the harness, and that unit sends one
span for the run. The agent's code is not involved. So the run span is there for an agent in
any language, and for a run that was killed by a signal, by the OOM killer or by a timeout.
It is the root span of the run's trace.

| Attribute | Value |
|---|---|
| `gen_ai.operation.name` | `invoke_agent` |
| `gen_ai.agent.name` | `NOBBY_AGENT` from the unit, or the unit's name without `agent-` and `.service` |
| `error.type` | systemd's result for the unit when it is not `success`: `exit-code`, `signal`, `oom-kill`, `timeout` |
| `process.exit.code` | The exit status, when the process exited |
| `nobby.source` | `harness` |
| `nobby.version` | The harness's version |
| `nobby.unit` | The unit's name |
| `nobby.agent.kind` | The agent's kind, such as `hermes`, when the unit has one |
| `nobby.agent.mode` | `scheduled` or `long-running`, for a unit that runs `libexec/sandbox` |
| `nobby.model.service` | The model service the unit names. More than one: the names joined with commas |
| `nobby.network.limited` | `true` when the unit has an egress allowlist |
| `nobby.network.allowed_hosts` | The number of entries in the egress allowlist. Not sent while `nobby network watch` allows every host |
| `nobby.memory.max` | The unit's `MemoryMax=` in bytes, when it has one |
| `nobby.memory.peak` | The run's peak memory in bytes |
| `nobby.cpu.time` | The run's CPU time in seconds |
| `nobby.restarts` | The unit's count of automatic restarts |
| `process.owner` | The Unix user the unit runs as |

The span's status is `ERROR` when systemd's result is not `success`, with a message such as
`oom-kill: signal KILL`. In a backend, a query can filter runs by these attributes, such as
`error.type = oom-kill` with `nobby.memory.max`.

The unit's settings are read when the run has ended. `nobby.memory.peak`, `nobby.cpu.time`
and `nobby.restarts` are sent only when the unit still holds that run: a unit that has
already restarted or is unloaded reports another run's values, and they are left out.

`nobby.source` says that the harness sent the span, and not an agent. The telemetry proxy
accepts that attribute only on a Unix domain socket where it checks that the peer is UID 0,
and rejects it on port 4318 with HTTP 400. The span's journal entry has the field
`NOBBY_SOURCE=harness`, and `nobby telemetry show` prints `sent by the harness`.

For no run span from one unit, and no other telemetry from it, add
`Environment=NOBBY_OTEL=off` to the unit.

## An adopted agent: the plugin for Hermes Agent

An adopted agent does not call the harness's library, so it records nothing of its own
turns. For Hermes Agent the harness ships a plugin that does:

    sudo nobby telemetry on AGENT
    sudo nobby telemetry off AGENT

`on` copies the plugin into the agent's own plugins directory, enables it with Hermes Agent's
own command, grants that directory read-only in the agent's unit, and restarts the agent. For
a stopped agent it does the same without starting it, and the agent loads the plugin at
its next start. `off` reverses all of it. `nobby adopt --kind hermes` offers the same for
a long-running agent, and `--no-telemetry` declines. `nobby remove` removes the plugin.

`nobby list` and `nobby show AGENT` print its state: `on`, `off`, `partly`, or `-` for an
agent the harness has no plugin for.

What is sent: one span for each turn (`invoke_agent`), each model call (`chat`) and each
tool call (`execute_tool`), with ids, the model, the provider, token counts, duration and
status. One conversation is one trace. No prompt, no reply, no tool argument and no tool
result is sent.

What it does not prevent:

- The plugin runs inside the agent, so its spans are unverified telemetry that the agent supplies.
- The agent cannot change the plugin's files. It can turn the plugin off in its own
  settings. `nobby list` then prints `partly`.
- A turn interrupted by a stop sends no span
  ([#33](https://github.com/dendrobates/nobby-agents-harness/issues/33)).
- After a package upgrade the agent still has the old copy. Run `on` again to copy the new
  files in.

## Record your own steps

In Python:

    from nobby_harness import otel

    with otel.step('triage', messages=14) as s:    # duration, and whether it raised
        ...
        s.set(kept=3)
    otel.note('skipped', reason='nothing-new')     # one event

In a shell script, or any other language:

    nobby-agent step triage messages=14 -- ./triage.sh
    nobby-agent note skipped reason=nothing-new

`step` runs the command and records its duration and exit status. Anything the command
records itself is nested under that step. `step` exits with the command's own status.
`note` always exits 0: telemetry never stops an agent.

## Say what kind of work a step is

A step is a span with no `gen_ai.operation.name`. It is in the run's trace. A backend's view of an agent's run, such as
a GenAI timeline, shows the run and its model calls and leaves out a step that has none.

To have a step shown there, name its operation:

    with otel.step('mailbox', operation='retrieval'):
        ...

    nobby-agent step mailbox operation=retrieval -- ./fetch.sh

The step is then sent with `gen_ai.operation.name`, and the span is named
`retrieval mailbox`. The OpenTelemetry GenAI conventions name these operations: `chat`,
`create_agent`, `embeddings`, `execute_tool`, `generate_content`, `invoke_agent`,
`invoke_workflow`, `retrieval`, `text_completion`. Another name is sent as you gave it. A value
that is not lower-case letters, `_` and `.`, or is longer than 64 characters, is not used, and
the step is sent without `gen_ai.operation.name`.

The harness never chooses an operation for a step. A note has none.

## One run, one trace

systemd gives every process of a run the same invocation ID, and the harness uses it as
the trace id. The run span, a Python agent's spans and every `nobby-agent` command of the
run are in one trace, with nothing to set up. The run span is the root span: a step, a note
or a model call that is not inside another step is directly under it. The same id finds the
run's log:

    journalctl _SYSTEMD_INVOCATION_ID=<trace id>

The harness sets `NOBBY_RUN_SPAN=1` in the environment of a run it sends a run span for: a
unit named `agent-*.service`, and `sudo nobby run AGENT`. Without it, a Python agent sends
its own root span, `invoke_agent NAME`, when its process exits, and no run span is sent.
That is the case in a unit with another name, in a user unit, for
`nobby run AGENT -- COMMAND`, and outside systemd, where each process starts its own trace.

An agent that has its own OpenTelemetry SDK: for a scheduled agent, `libexec/sandbox` sets
`TRACEPARENT` (W3C Trace Context) to the run's trace id and the run span's id. An SDK that
reads `TRACEPARENT` from its environment puts its spans in the run's trace, under the run
span. A `TRACEPARENT` the unit sets is kept.

A long-running agent's run ends when the agent stops or restarts, and its run span is sent
then. `TRACEPARENT` is not set for it. The Hermes Agent plugin puts each conversation in a
trace of its own, with the attribute `nobby.run_id`, the invocation ID of the run.

## What is never sent

- No prompt, no model reply and no free text from the harness.
- A failure is an enumerated value in `error.type`, such as `timeout`, `auth` or `http_429`.
  Never a message.
- A step that raises sends the exception's class name, never its text.
- The model a service reports as the one that responded is sent only when it has the form of
  a model name. A model server can report the path of the file it loaded; a path is left out.

The values you pass to `step` and `note` are sent as you gave them, and are stored in the
journal as you gave them. What goes in them is your choice. Text longer than 256 characters
is truncated.

## Settings

Set these in the agent's unit with `Environment=`.

| Variable | What it does |
|---|---|
| `NOBBY_AGENT` | The agent's name on the spans of its own process. `nobby new` and `nobby adopt` write it into the unit. A unit written by hand has to set it: see "What it does not do". |
| `NOBBY_OTEL=off` | Send nothing, and get no run span. |
| `NOBBY_OTEL_ENDPOINT` | A full URL to send spans to, in place of `http://127.0.0.1:4318/v1/traces`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | The standard variable. `/v1/traces` is added. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | The standard variable, used as given. |
| `NOBBY_OTEL_SERVICE`, `OTEL_SERVICE_NAME` | The service name. Default `agents`. |

The harness sets two more. You do not set them.

| Variable | What it is |
|---|---|
| `NOBBY_RUN_SPAN` | `1` where the harness sends a run span for the run. See "One run, one trace". |
| `TRACEPARENT` | Set by `libexec/sandbox` for a scheduled agent, unless the unit sets it. |

`nobby_harness.otel` and `nobby-agent` send OTLP over HTTP as JSON only, and skip a gRPC
endpoint.

## What it does not do

- Sending never raises and waits at most two seconds. A span that cannot be sent is dropped.
- A unit written by hand that does not set `NOBBY_AGENT`: its run span has the agent's name,
  from the unit's name, and the steps, notes and model calls of its process have none. Add
  `Environment=NOBBY_AGENT=NAME` to the unit
  ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)).
- The run span's attributes are on the run span only. A long-running agent gets a run span
  when it stops or restarts, so the spans of its turns, model calls and tool calls do not
  have them.
- The telemetry proxy stores OTLP traces sent as JSON. A request with protobuf, logs or
  metrics is answered, counted and, with an export set, forwarded. It is not stored, so
  `nobby telemetry list` and `show` do not have it. A `claude -p` child started through
  `otel.child_env` is told to send JSON, so its traces are stored, with their token counts,
  under the agent's name. Its logs and metrics are not stored.
- Claude Code reads the `env` block of its settings file, `~/.claude/settings.json` of the
  user the agent runs as, and that block wins over the process environment. A setting there
  for the exporter's protocol or address replaces what the harness gives a `claude -p`
  child, and the child then sends where that file says. An agent that runs as
  `nobby-agents` has no such file unless the owner wrote one.
- When another program has port 4318, such as an OpenTelemetry Collector, the telemetry
  proxy does not start, and its unit is inactive, not failed. That program receives every
  span, the run span included, so each trace has its root span. The run span sent to it
  has no `nobby.source` attribute, because no program there checks who sent it: an agent
  can send a span that looks the same. The machine stores nothing, and
  `nobby telemetry list` shows nothing; `sudo nobby check` says which program has the
  port. To have both, move the collector to another port and export to it:
  `sudo nobby telemetry export NAME --address URL`.
- When the queue to a backend is full, the oldest request is dropped, and a journal line
  reports what was not exported. The span is still in the journal.
- A unit with `RestartMode=direct` gets no run span on restart, and a unit stopped by
  system shutdown may get none. The run span needs systemd 251 or later.
- `nobby_harness.otel` and `nobby-agent` ignore `TRACEPARENT`
  ([#59](https://github.com/dendrobates/nobby-agents-harness/issues/59)).

## What it does not prevent

- An agent sending a span under another agent's name. Every local port is open to every
  agent, and the telemetry proxy does not check the name a span states
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)).
- The spans of an agent's own process are unverified telemetry that the agent supplies. The
  run span is the one span the harness sends. The key proxy and the egress proxy record
  each request and each connection outside the agent, as journal entries and not as spans
  (`key-proxy.md`, `private-network.md`,
  [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)).
- With an export set, an agent with an egress allowlist can send data to the owner's backend
  account in the values of its spans.
- The values an agent's author sends are in the journal, which root and the members of the
  groups `adm` and `systemd-journal` can read.

## Tested

Offline tests: `tests/test_telemetry.py`, `tests/test_telemetry_proxy.py`,
`tests/test_telemetry_export.py`, `tests/test_telemetry_read.py` and `tests/test_run_span.py`.

In one virtual machine, Ubuntu 26.04.1 with systemd 259, as root: the telemetry proxy, the
export to a hosted backend, `list` and `show` (`trials/telemetry-proxy.md`,
`trials/honeycomb.md`), and the run span for a Python agent, a shell agent, units written by
hand, and runs that were killed (`trials/run-span.md`).

Not tested: Ubuntu 24.04 and systemd 255, a user unit, and an OpenTelemetry SDK reading the
`TRACEPARENT` that `libexec/sandbox` sets.

The plugin: offline tests in `tests/test_hermes_plugin.py` and
`tests/test_telemetry_feature.py`. With Hermes Agent 0.23.5 in a virtual machine: `on`,
`off`, `adopt` and `remove`, for a running and a stopped agent (`trials/hermes-plugin.md`),
and its spans in a hosted backend (`trials/honeycomb.md`). Not tested: any other version of
Hermes Agent.
