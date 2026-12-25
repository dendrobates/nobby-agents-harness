# Project direction: scope, decisions and status

What this project is for, what has been decided, and what has not. Read it before proposing a
design. Decisions are the maintainer's; a design rule that has not been signed off is marked so.

## Intent

nobby-agents-harness is an open source, Ubuntu-first harness for unattended AI agents, for other
people to use and extend.

The thesis: an agent is a service. Linux already schedules, confines, credentials, logs and
packages services. The harness lets someone declare an agent once and get
all of that applied. Projects exist that sandbox an interactive coding agent on a developer's
machine. Running agents as scheduled, confined, credentialed, packaged system services is the
gap this fills.

What it is not:

- Not an agent framework. The harness has no SDK an agent must link, and it requires no change
  to an agent's code.
- Not a container platform. It builds no image and runs no container daemon or control plane.
  It adds no supervisor: systemd starts, restarts and stops an agent.
- An outside specification is adopted only when it is an open standard that other tools
  already read. OTLP and the OpenTelemetry GenAI semantic conventions are adopted.

Two goals decide what is built and in what order:

- **Easy to use.** A feature works with nothing to set up. A larger setup is a setting.
- **Observability first.** The harness is a reference platform for observing unattended
  agents. What an agent did is recorded without work by its author, as spans that follow the
  OpenTelemetry GenAI semantic conventions, and can be read on the machine or in a backend.
  There are two sources. The agent's own process sends spans from inside the sandbox: steps,
  turns and tool calls, which only the agent knows. The harness's processes, outside the
  sandbox, record the traffic they proxy: the key proxy each model API request, and the egress
  proxy each connection. Those are journald entries in 0.8.3, and also spans in the agent's trace in 0.8.5 ([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13),
  built and in no release). A unit of the harness sends a span for each run when the agent's unit stops ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27)), and
  it is the root span of the run's trace. A span the harness sent has
  the attribute `nobby.source` with the value `harness`, and the telemetry proxy rejects a span
  with that attribute on port 4318, the port agents send to (`design/run-span.md`).

It is a platform with three parts:

- **Containment.** The sandbox, per-unit grants, secrets, the service user, and an egress
  allowlist for each agent (`private-network.md`, in 0.8.1).
- **Shared services for agents.** Model calls, settings, notifications, approvals.
- **Telemetry.** The two sources above; the telemetry proxy, which receives OTLP on
  `127.0.0.1:4318` and writes each span to journald; and `nobby telemetry export`, which
  forwards them to a backend the owner names ([#23](https://github.com/dendrobates/nobby-agents-harness/issues/23), in 0.8.3).

The rule for every shared service: an agent asks for it and never learns how it is delivered. A
shared service that holds a secret belongs outside the containment boundary, with agents calling
in. The approval service is the first built that way.

Scope: unattended agents. Interactive coding agents are out of scope (recommended; not yet
confirmed by the maintainer).

## Design decisions

- Ubuntu first. Others can port it. Build so that a port stays possible.
- Test targets: the current Ubuntu LTS release and the current Ubuntu interim release. On
  2026-12-09 those are Ubuntu 26.04 (systemd 259) and Ubuntu 26.10 (systemd 261). A test
  record for another release or another distribution goes in `docs/trials/`. Decided by the
  maintainer, 2026-12-09.
- The harness and any one owner's agents are separate repositories. The harness is the long-term
  project; an owner's agents are theirs.
- License: Apache 2.0.
- The names stay: `nobby-agents-harness`, the module `nobby_harness`, the `NOBBY_*` variables,
  `/etc/nobby-agents`, `/var/lib/nobby-agents`, the `nobby-agents` user.
- Debian packaging guidelines apply. Purge leaves nothing behind. Data that must survive a purge,
  or is shared across packages, belongs to its own package.
- Everything in this repository is read by strangers: no hostnames, network details, personal
  identifiers or secrets, in files or in examples.
- Mechanism, not policy. Everything is the owner's decision; the harness provides the means and
  does not impose a policy on its users.
- Easy to extend and modular. The core knows nothing about any specific service; each module
  has one job and one documented entry point; a new option never requires a change to an agent
  or a unit; an addition is a new file, not an edit to the core; one shared settings loader, not
  a parser per feature. First applied in `design/notifications.md`.
- No dashboard in the core. It may become an optional add-on.
- `nobby-desktop` is the graphical interface for configuring and managing agents on one
  machine. It is a separate, optional package and a client of the command line: every
  operation it offers is a `nobby` command, or the `systemctl` command that `nobby show AGENT`
  prints, and the command line stays complete without it. A `nobby` command the window runs
  validates as it does at a terminal and is authorized through `pkexec`; a `systemctl` command
  is authorized by systemd's own polkit actions. It holds no state and runs no service. The
  agent's unit remains the only place its policy is stored, and systemd starts, restarts and
  stops agents. Release 0.8.5 has its read-only views; release 0.8.6 adds the operations that
  change an agent (`design/desktop-operations.md`). Decided by the maintainer, 2026-12-13;
  amended 2026-12-20. See `design/desktop.md`.
- bwrap is kept, beside systemd's own confinement.
- The harness's shared services stay consistent with the direction of a declarative way to
  state what an agent may do: the owner states what, the platform honours it. Settings are
  written so that such a declaration can later be compiled into them. See `design/approvals.md`.
- The confinement baseline is on for every agent: an empty `/run` and the agent's own PID, IPC,
  UTS and cgroup namespaces. An agent that needs something back says so in its unit. See
  `design/confinement-baseline.md`.
- A shared service that runs outside the sandbox is a declaration and a program in a directory
  the harness owns. Agents call it over a socket under `/run` that their unit adds back, one
  socket per agent. See `design/services.md`.
- Each agent runs as a Unix user of its own, and a harness service identifies the calling
  agent by the peer's systemd unit, read from its cgroup. Released in 0.8.4. The socket for
  each agent, the key-proxy token and the loopback address for each agent remain and identify
  no agent; their removal is [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73). Decided by the maintainer, 2026-12-09 to
  2026-12-12. See `design/agent-identity.md`.
- The sandbox hides the state and configuration roots whether or not a unit names them. A unit
  adds back what its agent needs. See `design/measured-baseline.md`.

## Design rules (direction accepted; not each rule signed off)

Raise a conflict with the maintainer; do not silently pick.

- systemd is the dependency, the security module is the plug-in. Every grant is enforced by
  systemd or the kernel first. AppArmor is a second layer on Ubuntu, never the only thing
  holding a grant. A port to a distribution without AppArmor then loses depth, not correctness.
- The probe (`sandbox-probe`) becomes the conformance test: a backend or a port is correct when
  the probe's output matches what the agent was granted.
- Upstream source and packaging stay separate (`packaging/`). Standard install paths. No
  Debian-only assumptions in harness code. Python standard library only where possible; a
  dependency must be in the distribution's archive.

## Constraints on current design

- An agent's policy is in its systemd unit: file grants and model services in `ExecStart=`,
  secrets in `LoadCredential=`, limits in the unit's resource directives, the schedule in its
  timer. Its egress allowlist is the drop-in `20-hosts.conf` and
  `/etc/nobby-agents/hosts/AGENT.conf` (`design/private-network.md`). Which agents a shared
  service, the key proxy or an approval rule serves is in that service's own settings. No
  policy in a wrapper script, and no second file that restates the unit.
- A third-party agent will be a separate package that drops its definition into a directory the
  harness owns, with the owner's overrides in `/etc`. Lay out directories so that is
  possible without a redesign.
- Agent code is read-only at run time; state is in a separate writable location.
- Agents do not hold the owner's model sign-in. The service user has its own. An agent reaches
  a model through a model service its unit names, with its own client or `model.ask`
  (`model-access.md`). `claude_call.py` and `local_call.py` remain for agents that already use
  them.
- The service user is in no privileged group.
- Telemetry (OpenTelemetry GenAI spans, journald) stays on by default and stays in the harness,
  not in each agent.

## Known weaknesses of the sandbox today

`threat-model.md` is the full statement:
for each property an owner would expect, whether it is enforced, held only by an agent's good
behaviour, or open.

Since the confinement baseline (`design/confinement-baseline.md`) the sandbox gives an agent an empty
`/run` and its own PID, IPC, UTS and cgroup namespaces. The sockets under `/run`, the system
D-Bus socket among them, and the host's processes are out of its reach unless its unit adds them
back. That is tested with bwrap on Ubuntu 24.04 in a container, and with real agents on one
machine with Ubuntu 26.04.

Still open inside the sandbox:

- An agent's egress is unrestricted unless its owner sets an egress allowlist with
  `nobby network limit` (`private-network.md`, in 0.8.1). `nobby adopt` sets one unless told
  otherwise; `nobby new` does not ask.
- Every port on 127.0.0.1 and every abstract socket is reachable by every agent, with or
  without an egress allowlist.
  The probe lists what each agent reaches (`design/measured-baseline.md`).
- There is no seccomp filter.
- Every agent that calls Claude can read and change the service user's sign-in.
- An agent that needs the user's systemd manager cannot have its own PID namespace, so
  `--systemd` keeps the host's process view for it.

## Not verified; do not assume

- That systemd's own confinement in a system unit (`ProtectSystem`, `PrivateNetwork`,
  `IPAddressAllow`, `SystemCallFilter`) is sufficient for agents that drive a browser or run a
  model CLI.
- An egress allowlist on any machine but the one virtual machine it was tested in
  (`private-network.md`).
- On Ubuntu 26.10 (systemd 261): Hermes Agent, OpenClaw, approvals and export to Honeycomb.
  What `design/agent-identity.md` builds, the telemetry proxy, the run span, the key proxy,
  the egress proxy and a shared service were run there and on Ubuntu 26.04.1, each in one
  virtual machine (`trials/agent-identity.md`).
- The minimum systemd version. `libexec/run-span` reads the `MONITOR_` variables, which
  systemd sets from version 251 (`design/run-span.md`). No version other than 259 and 261 was
  tested.

## The next release

Release 0.8.7. Listed by the maintainer, 2026-12-23, and changed on 2026-12-24: network
segregation moved to release 0.8.8.

Its features, in the order they are built:

- Authority ends when an agent is removed
  ([#118](https://github.com/dendrobates/nobby-agents-harness/issues/118),
  `design/agent-removal.md`). Built.
- What is known of an agent, in four kinds of evidence: what the unit's files declare, what
  systemd has loaded, what an invocation started with, and what the kernel has in force
  (`design/agent-configuration.md`). Each value is reported with its kind, its source and its
  time. It includes an agent whose unit a package installs
  ([#85](https://github.com/dendrobates/nobby-agents-harness/issues/85)), how an agent runs when
  its unit runs no sandbox
  ([#119](https://github.com/dendrobates/nobby-agents-harness/issues/119)), `nobby run AGENT`
  starting the agent's own unit
  ([#7](https://github.com/dendrobates/nobby-agents-harness/issues/7)), the cgroup namespace in
  `nobby exec`, and a command the harness runs for its own purpose, which runs in a transient
  unit and reads nothing of the agent's process
  ([#114](https://github.com/dendrobates/nobby-agents-harness/issues/114)). Built, steps 1 to 11.

Its corrections, all built:

- With the removal feature: `nobby remove --purge` leaves no approval directory of the agent, and
  a request filed again within 14 days is posted
  ([#111](https://github.com/dendrobates/nobby-agents-harness/issues/111)); a name that is refused
  after a package purge ([#106](https://github.com/dendrobates/nobby-agents-harness/issues/106)).
- `nobby-key-proxy.service` and `nobby-host-proxy.service`: a refused connection holds no
  connection slot of all agents while it is closed
  ([#109](https://github.com/dendrobates/nobby-agents-harness/issues/109)).
- `nobby-host-proxy.service`: bytes after a plain request are not relayed
  ([#108](https://github.com/dendrobates/nobby-agents-harness/issues/108)).
- `nobby show AGENT` and `nobby run AGENT -- COMMAND` no longer remove the runtime directory of
  a running agent on the machine. An agent in a sandbox was not affected
  ([#157](https://github.com/dendrobates/nobby-agents-harness/issues/157)).

Open before the release: whether `nobby network open` reverts an agent's own settings for a
stopped agent, in place of `--stopped`
([#158](https://github.com/dendrobates/nobby-agents-harness/issues/158)).

Release 0.8.8, listed by the maintainer, 2026-12-24. Its main feature is network segregation: an
agent with an egress allowlist reaches on localhost only what its unit grants. A prototype on
Ubuntu 26.04 and Ubuntu 26.10, with OpenClaw and Hermes Agent, precedes its design note. Its test
reads what is in force with the reader of 0.8.7.

Corrections that wait for a feature:

- An ID-mapped mount that follows a symbolic link
  ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107)), whose design note is
  not written.
- For approvals that the harness enforces
  ([#154](https://github.com/dendrobates/nobby-agents-harness/issues/154)):
  `nobby-approval-service` blocked by one request
  ([#102](https://github.com/dendrobates/nobby-agents-harness/issues/102)).
- For a check of `hermes auth add` on an install of Hermes Agent: the key proxy token given to
  Hermes Agent as an argument
  ([#110](https://github.com/dendrobates/nobby-agents-harness/issues/110)).

Not started before the network segregation of 0.8.8 is decided, because each depends on how an
agent reaches a service of the harness: the removal of the socket for each agent, the key proxy's
token and the loopback address for each agent
([#73](https://github.com/dendrobates/nobby-agents-harness/issues/73)); model access through
`nobby-key-proxy.service` by default; capacity reserved for the harness's own spans; and approvals
that the harness enforces, whose first case is a host outside an agent's egress allowlist
([#154](https://github.com/dendrobates/nobby-agents-harness/issues/154)).

Defects of systemd found, to be reported to systemd and not worked around: `systemd-run --wait`
reports success when the start job failed
([#155](https://github.com/dendrobates/nobby-agents-harness/issues/155)); `systemctl show` prints
a command's arguments unquoted
([#156](https://github.com/dendrobates/nobby-agents-harness/issues/156)).

Release 0.8.6.1, 2026-12-23, had corrections and no feature (`releases/0.8.6.1.md`).

Moved out of 0.8.6 by the maintainer on 2026-12-22, and not built: storing a span
received as OTLP/protobuf ([#66](https://github.com/dendrobates/nobby-agents-harness/issues/66)), and the copy of a packaged unit before a change, the
second step of [#85](https://github.com/dendrobates/nobby-agents-harness/issues/85).

Release 0.8.4 had one feature, [#46](https://github.com/dendrobates/nobby-agents-harness/issues/46). Moved
out of that issue:

- The admission of the key proxy and the egress proxy on `harness.sock`, to
  [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13), where its first senders
  are. Built there, for release 0.8.5.
- Not built: a command that brings a unit of an earlier release to the current form, and the removal of
  the socket for each agent of a shared service, the key proxy's token and the loopback
  address for each agent, to
  [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73). None of the three
  identifies an agent any more.

Every service identifies its peer by unit, so work that has to identify the calling agent is
no longer waiting for it. That is the spans from the key proxy and the egress proxy
([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)), which take the agent's
name and the run's trace id from that lookup. The agent's name on the spans of an agent's own
process ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)) is verified by
the telemetry proxy against the peer's unit.

## Released

- 0.8.6: two features, and corrections. [#86](https://github.com/dendrobates/nobby-agents-harness/issues/86): `nobby-desktop` operations that change an
  agent (adopt, paths, run, remove, and the `systemctl` controls), with `nobby paths add`
  and `nobby paths remove`, and `--preview`, `--expect` and `--json` on the commands the
  window runs (`design/desktop-operations.md`, `trials/desktop-operations.md`). Telemetry:
  spans from an agent's own process carry what the harness knows about the agent
  ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43), [#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)); a unit that sets `NOBBY_OTEL=off` is reported, and
  `NOBBY_OTEL=harness` keeps the harness's own spans ([#83](https://github.com/dendrobates/nobby-agents-harness/issues/83)); a telemetry proxy that is
  not running is stated where traces are shown ([#84](https://github.com/dendrobates/nobby-agents-harness/issues/84)). Corrections from two outside code
  reviews ([#87](https://github.com/dendrobates/nobby-agents-harness/issues/87) to [#97](https://github.com/dendrobates/nobby-agents-harness/issues/97)) and a security review, one of them to a defect of releases
  through 0.8.5 (`releases/0.8.6.md`, "Security").
- 0.8.5: two features.
  [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13):
  `nobby-key-proxy.service` sends one span for each model API request and
  `nobby-host-proxy.service` one span for each connection, in the agent's trace, with the
  attribute `nobby.source=harness` (`design/proxy-spans.md`, `trials/proxy-spans.md`).
  [#78](https://github.com/dendrobates/nobby-agents-harness/issues/78): the package
  `nobby-desktop` with its read-only views, and `--json` on `nobby list`, `nobby show AGENT`,
  `nobby network show AGENT` and `nobby telemetry show AGENT` (`design/desktop.md`,
  `trials/desktop.md`).
- 0.8.4.1: fixes to two defects of `nobby user set` in release 0.8.4
  ([#76](https://github.com/dendrobates/nobby-agents-harness/issues/76),
  [#77](https://github.com/dendrobates/nobby-agents-harness/issues/77)). No feature.
- 0.8.4: a Unix user for each agent, `_nobby-agent-NAME`, created by `nobby new` and `nobby
  adopt`; `nobby user set` and `nobby user list`; and shared services,
  `nobby-telemetry-proxy.service`, `nobby-key-proxy.service` and `nobby-host-proxy.service`
  identify the calling agent by its systemd unit
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46), `design/agent-identity.md`,
  `new-agent.md`, `existing-agent.md`). An agent that release 0.8.3 installed keeps working
  after the upgrade with no action by its owner (`trials/agent-identity.md`).
- 0.8.3: `nobby-telemetry-proxy.service`, which stores each span in journald with no
  configuration; `nobby telemetry list`, `show` and `export`
  ([#23](https://github.com/dendrobates/nobby-agents-harness/issues/23), `telemetry.md`, `design/telemetry-delivery.md`); and the run span, sent from
  outside the sandbox for an agent in any language
  ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27), `design/run-span.md`).
- 0.8.2: a plugin that gives an adopted Hermes Agent telemetry through Hermes Agent's own
  plugin interface (`telemetry.md`, `design/hermes-plugin.md`); and one command, `nobby`, for
  the owner, in place of eight, with `nobby-agent` for an agent's own code
  (`design/commands.md`). Approvals through the plugin are later ([#34](https://github.com/dendrobates/nobby-agents-harness/issues/34)).
- 0.8.1.1: what was fixed since 0.8.1, the documentation rewritten as guides, and a package
  that installs the documentation and the examples.
- 0.8.1: an agent that manages itself (`daemon-agents.md`); the key proxy, which holds a
  model service's key so that an agent holds none (`key-proxy.md`); and an egress allowlist for
  each agent (`private-network.md`).
- 0.8.0: `nobby adopt` for a daemon agent, such as a gateway that listens
  (`daemon-agents.md`). It was tested with a mock agent, and since with OpenClaw and Hermes
  Agent.
- 0.7.0: `nobby adopt` for an agent that already exists (`existing-agent.md`).

## The four functions and the status of each

The harness has four functions. Work is prioritized by which function it advances.

### 1. Shared services an agent can rely on

An agent asks for a service and never learns how it is delivered.

Built and released:

- Telemetry. `otel.step` and `otel.note` in Python; `nobby-agent step` and `nobby-agent note` from
  any other language. A model call made through `nobby_harness.model` sends a span with no code
  in the agent.
- Model access for any model, local or remote, with no address and no key in an agent's code
  (`model-access.md`, in 0.6.0): `nobby model add`, `list` and `ask`, `model.ask`, and
  `sandbox --model`, which lets an agent's own client work unchanged. A call made through the
  library is one telemetry record.
- Keeping a key away from the agent that uses it (`key-proxy.md`, in 0.8.1): the key proxy
  (`nobby keys`) holds the key, and an agent is given a per-agent token instead.
- Notifications to a person, on the channels that person chooses.
- Approvals. An agent asks before an action with an effect outside itself.
- Settings and secrets, one format and one loader.
- A contract for adding a service: a declaration and a program, no change to the harness.

To build:

- A service that acts for an agent, such as sending a message, behind an approval.

### 2. A record of each agent's activity

There are two sources, and they are kept apart: what the agent's own process sends, and what
the harness's processes record outside the sandbox.

Sent by the agent's own process. Released:

- One run of a unit is one trace. The trace id is the run's systemd invocation ID, and
  `journalctl _SYSTEMD_INVOCATION_ID=ID` finds the run's log (0.5.1).
- Spans with the OpenTelemetry GenAI attribute names: model calls made through the library,
  and steps and notes from `otel.step`, `otel.note`, `nobby-agent step` and `note` (0.5.1).
- For an adopted Hermes Agent, a plugin sends a span for each turn, model call and tool call.
  One conversation is one trace (0.8.2).

Recorded outside the sandbox. Released:

- The key proxy writes one journald entry for each model API request, and the egress proxy
  one for each connection (0.8.1). They are not spans and are in no trace.

Built, in 0.8.3 ([#23](https://github.com/dendrobates/nobby-agents-harness/issues/23)):

- The telemetry proxy listens on `127.0.0.1:4318` and stores each span as one journald entry.
  Before it, a span was dropped unless the owner ran a collector.
- `nobby telemetry list` and `show AGENT` read those entries. `nobby telemetry export BACKEND`
  forwards each request to an OTLP backend, with the backend's key held outside every agent.

Built, in 0.8.3 ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27), `design/run-span.md`):

- The run span: one `invoke_agent` span for each run of a unit named `agent-*.service`, sent
  by a unit of the harness that systemd starts through `OnSuccess=` or `OnFailure=`, with the
  attribute `nobby.source=harness`. It has systemd's result for the run and the unit's
  settings, and it is the root span of the trace of the agent's own spans.

Built, in 0.8.4 ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28),
implementation steps 5 and 6 of `design/agent-identity.md`): the telemetry proxy verifies
`gen_ai.agent.name` against the systemd unit of the sender, in OTLP/JSON and OTLP/protobuf.
A stored span with an installed agent's name came from that agent's unit.

Built, for release 0.8.5
([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13),
`design/proxy-spans.md`): spans from the key proxy and the egress proxy, in the agent's
trace. The admission of the two services on `harness.sock`, the key proxy's span of each
request with the token counts of the response, the egress proxy's span of each connection,
the response ID on the harness's own model call spans, and the changes to
`nobby telemetry list` and `show`.

Open: a process in no agent's unit can send a span under a name that no installed agent has,
and when another program has TCP port 4318 no name is verified (`threat-model.md`).

Shown in one virtual machine, Ubuntu 26.04.1: a Python agent started by systemd, and Hermes
Agent with the plugin, each stored by the telemetry proxy (`trials/telemetry-proxy.md`). Honeycomb
accepted both agents' spans unchanged (`trials/honeycomb.md`). The run span was shown there for
a Python agent, a shell agent, units written by hand and runs that were killed
(`trials/run-span.md`). Storage and the run span were also run on Ubuntu 26.10
(`trials/agent-identity.md`). Not shown there: Hermes Agent and Honeycomb.

### 3. An easy way to write a new agent

Built, in 0.6.0 (`new-agent.md`). `nobby new NAME` makes an agent that already runs:
confined, with a timer, recording telemetry, and asking a model when a model service is set up.
Its author edits a running thing. `nobby run` runs it again with its output on the
terminal, and `nobby show` prints what its sandbox lets it reach.

### 4. Putting the harness on an agent that already exists

Built, in 0.7.0 (`existing-agent.md`). `nobby adopt NAME -- COMMAND` gives an agent that
already runs a unit: the sandbox, a timer, a model service its own client finds, and a first
run. It asks its owner for facts and looks at nothing, shows the unit before writing it, and
changes nothing in the agent. Since 0.8.0 it also takes a daemon agent: `--daemon` gives
it a unit that keeps it running and lets it shut down on a stop (`daemon-agents.md`).
