# Nobby

**Linux as a platform for autonomous agents.**

An agent is a daemon, and an untrusted one: part of its decisions are made by a model at run
time, from text other people wrote. Linux already knows how to start, schedule, confine and
observe daemons. Nobby uses those mechanisms and adds what is specific to agents.

Nobby contains agents and gives them shared services. The owner decides what each
agent may see, reach and hold. Agents can use shared model access, credential brokerage,
network controls, approvals and notifications. The key and egress proxies log the requests
they mediate outside the agent, without relying on the agent to report them. Telemetry an
agent sends is written by the agent's own process. The proxies' journal entries are written by
processes outside the agent's sandbox, running as other users.

Nobby runs existing agents as ordinary Linux services. `nobby adopt` writes a systemd unit for
the command that already starts the agent. The agent's code is not changed, it links no SDK,
and no container image is built. Ubuntu is the first target.

## Install

On Ubuntu 26.04:

```sh
sudo add-apt-repository ppa:dendrobates/nobby
sudo apt update
sudo apt install nobby-agents-harness
```

`add-apt-repository` asks for Enter before it adds the PPA. The dated test run is in
[docs/trials/install.md](docs/trials/install.md).

## Run an agent you already have

Use `sudo nobby adopt NAME -- COMMAND` for an agent that runs and finishes.
Use `--long-running` for a gateway or other long-running agent.

Before adopting a gateway, read the command from its existing unit. Stop that unit separately
with `systemctl --user stop UNIT` for a user service, or `sudo systemctl stop UNIT` for a
system service. Disable its old startup entry if it would start again at login or boot.
Adoption leaves the old service in place and normally starts the new one as soon as you
approve its unit.

For example, to adopt an OpenClaw gateway installed under a home directory:

```sh
sudo nobby adopt openclaw --long-running --cgroup gateway --memory 4G --in-place --no-model --network open -- \
    /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789
```

Use your existing launch command and paths. This example keeps OpenClaw's own model
configuration and leaves its network open. Review the code directory and the read-only and
writable paths when prompted. You may need to restore environment variables, grant access to
configuration or state, or change agent settings. See the
[long-running agents guide](docs/long-running-agents.md) for OpenClaw and Hermes Agent,
including OpenClaw's browser setting, and the
[adoption guide](docs/existing-agent.md) for grants and troubleshooting.

A command under `/snap/bin` does not work with `adopt` today. See
[issue #18](https://github.com/dendrobates/nobby-agents-harness/issues/18).

To start the adopted gateway at boot, use `sudo systemctl enable --now agent-openclaw.service`.

## Create a new agent

```sh
sudo nobby new NAME
sudo nobby show NAME
```

The starter runs once in its sandbox. Use `sudo nobby run NAME` to run it again.
Use `sudo nobby model add` to configure a shared model. See the
[new agent guide](docs/new-agent.md).

## The commands

One command, `nobby`, is for the owner of the machine:

```sh
nobby list          # every agent: its kind, whether it runs, its network, its telemetry
nobby help          # every command
man nobby           # the manual; each group has a page, such as nobby-network
```

Starting, stopping and the log are systemd's: `systemctl` and `journalctl` with the unit
`agent-NAME.service`. `sudo nobby show NAME` prints the lines for one agent.
An agent's own code calls `nobby-agent`.

## Documentation

All guides are in [docs/](docs/README.md): running agents, network limits, the key proxy,
approvals, model access, telemetry and notifications. Installed, they are under
`/usr/share/doc/nobby-agents-harness/docs/`.

## What Nobby provides

| Capability | Mechanism |
|---|---|
| Scheduling, restart and resource limits | systemd units, timers and resource controls |
| Filesystem and process containment | Bubblewrap and Linux namespaces |
| Per-agent network limits | `nobby network` and an egress proxy (`nobby-host-proxy.service`) |
| Shared model access | `nobby model` and a named model service |
| Model credentials held outside the agent | `nobby keys` and the key proxy when configured |
| Records written outside the agent's sandbox | One journald entry for each key proxy request and each egress proxy connection |
| Telemetry sent by the agent's own process | OpenTelemetry spans with the GenAI attribute names: the harness's library, `nobby-agent step` and `note`, and the plugin for Hermes Agent |
| Human approval of actions | `nobby approvals` and the approval service. Agents cooperate by asking and honoring the answer |
| Notifications | Owner-configurable notification channels |
| Extensible shared services | Declared services and Unix sockets |
| Installation and updates | Native packages through apt |

## Design principles

- Run agents as daemons. Use the mechanisms Linux already provides.
- Add shared services for what agents need.
- Give owners control over what each agent may do.
- Observe mediated activity outside the agent where possible.
- Adopt existing agents without requiring a new framework.
- Use native packages, standard paths and ordinary service management.

## Architecture

```mermaid
flowchart LR
    Owner[Owner] --> Unit[systemd unit]
    Unit --> Agent
    subgraph Sandbox[bubblewrap sandbox]
        Agent[Agent]
    end
    Agent --> Model[Shared model service]
    Agent --> Keys[Key proxy]
    Keys --> Model
    Agent --> Egress[Egress proxy]
    Agent --> Approval[Cooperative approval service]
    Keys --> Journal[journald]
    Egress --> Journal
    Agent --> Telemetry[OTLP spans]
```

Only the agent runs inside the sandbox. The key proxy and the egress proxy run outside it, as
their own users, and write a journald entry for each request and connection they carry. The
spans are sent by the agent's own process. Approval enforcement by services that hold the
capability is planned.

## Status

Early, and in use. It runs its author's own agents. Release 0.8.2 is packaged for Ubuntu.
An agent runs from a plain systemd unit, written by `nobby` or by hand.

Independent key and egress proxy logs are implemented. Approvals are cooperative today, and
enforcement by a service that holds the capability is planned ([approvals](docs/approvals.md)).
Spans from both proxies are proposed
([issue #13](https://github.com/dendrobates/nobby-agents-harness/issues/13)). See the
[threat model](docs/threat-model.md) for the containment boundary and known gaps, and
[project direction](docs/direction.md) for what is decided.

## Contributing

Nobby is open infrastructure for autonomous agents. Ubuntu is the first target. Contributions
to other Linux distributions, agent integrations, shared services, confinement and independent
observability are welcome.

Read the [project direction](docs/direction.md) before proposing architectural changes.
Open a [GitHub issue](https://github.com/dendrobates/nobby-agents-harness/issues) for a design
discussion, an integration report, a bug or a proposal.

## Layout

- `nobby_harness/` the Python library agents import
- `libexec/` helpers that units run: `sandbox`, `sandbox-probe`, `run-agent`, `notify.sh`,
  `approval-service`, `run-service`, `key-proxy`, `host-proxy`
- `units/` the harness's own units: the approval service, the key proxy, the egress proxy, and one
  template for every shared service
- `bin/` two commands: `nobby` for the owner of the machine, and `nobby-agent` for an agent's
  own code. `nobby-telemetry` is an older name for part of `nobby-agent`, removed in 0.9
- `starters/` the agents `nobby new` begins from, one file each
- `plugins/` what the harness puts into an adopted agent: the telemetry plugin for Hermes Agent
- `examples/` two example agents to read and copy: a watcher with no model, and a Gmail triage
  and digest pair; an example shared service; and example model services in `examples/models/`
- `docs/` guides: what to type and what happens. `docs/direction.md` is what the project is for
  and what is decided. `docs/threat-model.md` says what is enforced, what holds only by an
  agent's good behaviour and what is open
- `docs/design/` the decisions behind each feature, and `docs/trials/` the dated test runs.
  `docs/design/oversight.md` is a proposal, not built
- `tests/` run each with `python3 tests/<file>`; nothing in them leaves the machine
- `packaging/` how the harness is packaged for a distribution: `packaging/debian/` for Debian and
  Ubuntu. It is not part of the source tarball; see `packaging/README.md`

## License

Apache License 2.0. See `LICENSE`.
