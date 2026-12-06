# Nobby

**Linux as a platform for autonomous agents.**

An agent is a daemon. Linux already knows how to start, schedule, confine and observe
daemons, and how to give them credentials. Nobby uses those mechanisms and adds what is
specific to agents.

Nobby contains agents and gives them shared services. The owner decides what each
agent may see, reach and hold. Agents can use shared model access, credential brokerage,
network controls, approvals and notifications. The key and egress proxies log the requests
they mediate outside the agent, without relying on the agent to report them.

Nobby runs existing agents as ordinary Linux services. It requires no container runtime or
agent framework. Ubuntu is the first target.

## Install

On Ubuntu 26.04:

```sh
sudo add-apt-repository ppa:dendrobates/nobby
sudo apt update
sudo apt install nobby-agents-harness
```

## Run an agent you already have

Use `sudo nobby-agent adopt NAME -- COMMAND` for an agent that runs and finishes.
Use `--stays-up` for a gateway or other long-running agent.

Before adopting a gateway, read the command from its existing unit. Stop that unit separately
with `systemctl --user stop UNIT` for a user service, or `sudo systemctl stop UNIT` for a
system service. Disable its old startup entry if it would start again at login or boot.
Adoption leaves the old service in place and normally starts the new one as soon as you
approve its unit.

For example, to adopt an OpenClaw gateway installed under a home directory:

```sh
sudo nobby-agent adopt openclaw --stays-up --groups gateway --memory 4G --in-place --no-model --open -- \
    /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789
```

Use your existing launch command and paths. This example keeps OpenClaw's own model
configuration and leaves its network open. Review the code directory and the read-only and
writable paths when prompted. You may need to restore environment variables, grant access to
configuration or state, or change agent settings. See the
[persistent agent guide](docs/agent-that-stays-up.md) for the OpenClaw and Hermes Agent trials,
including OpenClaw's browser setting, and the
[adoption guide](docs/existing-agent.md) for grants and troubleshooting.

A command under `/snap/bin` does not work with `adopt` today. See
[issue #18](https://github.com/dendrobates/nobby-agents-harness/issues/18).

To start the adopted gateway at boot, use `sudo systemctl enable --now agent-openclaw.service`.

## Create a new agent

```sh
sudo nobby-agent new NAME
sudo nobby-agent see NAME
```

The starter runs once in its sandbox. Use `sudo nobby-agent run NAME` to run it again.
Use `sudo nobby-model setup` to configure a shared model. See the
[new agent guide](docs/new-agent.md).

## What Nobby provides

| Capability | Mechanism |
|---|---|
| Scheduling, restart and resource limits | systemd units, timers and resource controls |
| Filesystem and process containment | Bubblewrap and Linux namespaces |
| Per-agent network limits | `nobby-hosts` and an egress proxy (`nobby-host-proxy.service`) |
| Shared model access | `nobby-model` and a named model service |
| Model credentials held outside the agent | `nobby-keys` and the key proxy when configured |
| Independent records of mediated activity | Key proxy requests and egress proxy connections logged to journald |
| Model usage and application telemetry | OpenTelemetry GenAI |
| Human approval of actions | `nobby-approve` and the approval service. Agents cooperate by asking and honoring the answer |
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
    Owner[Owner] --> Unit[systemd unit and bubblewrap]
    Unit --> Agent[Agent]
    Agent --> Model[Shared model service]
    Agent --> Keys[Key proxy]
    Keys --> Model
    Agent --> Egress[Egress proxy]
    Agent --> Approval[Cooperative approval service]
    Keys --> Journal[journald]
    Egress --> Journal
    Agent --> Telemetry[Application telemetry]
```

The proxies record the traffic they mediate. Application telemetry comes from the
application, and approval enforcement by services that hold the capability is planned.

## Status

Early, and in use. It runs its author's own agents. Release 0.8.1 is packaged for Ubuntu.
An agent runs from a plain systemd unit, written by `nobby-agent` or by hand.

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
- `libexec/` helpers that units run: `sandbox`, `sandbox-probe`, `notify.sh`, `approval-service`,
  `run-service`, `key-proxy`, `host-proxy`
- `units/` the harness's own units: the approval service, the key proxy, the egress proxy, and one
  template for every shared service
- `bin/` commands for a person: `nobby-agent`, `nobby-run-agent`, `nobby-approve`, `nobby-service`, `nobby-model`,
  `nobby-keys`, `nobby-hosts`;
  and one for an agent, `nobby-telemetry`
- `starters/` the agents `nobby-agent new` begins from, one file each
- `examples/` two example agents to read and copy: a watcher with no model, and a Gmail triage
  and digest pair; an example shared service; and example model services in `examples/models/`
- `docs/` design notes; `docs/direction.md` is what the project is for and what is decided; `docs/oversight.md` is a proposal, not built; `docs/approvals.md` and
  `docs/approval-service.md` are decided, built and released; `docs/notifications.md` is the design of the alerts;
  `docs/confinement-baseline.md` is decided, built and released in 0.3.0; `docs/services.md` is
  decided, and its first three steps are built and released in 0.4.0; `docs/threat-model.md` is decided, and says what is enforced, what
  holds only by an agent's good behaviour and what is open; `docs/measured-baseline.md` is
  decided and built; `docs/model-access.md`, `docs/new-agent.md`, `docs/existing-agent.md` and `docs/agent-that-stays-up.md` are decided, built and released;
  `docs/key-proxy.md` and `docs/private-network.md` are decided, built and released in 0.8.1
- `tests/` run each with `python3 tests/<file>`; nothing in them leaves the machine
- `packaging/` how the harness is packaged for a distribution: `packaging/debian/` for Debian and
  Ubuntu. It is not part of the source tarball; see `packaging/README.md`

## License

Apache License 2.0. See `LICENSE`.
