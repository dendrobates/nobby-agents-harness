# Documentation index

Each guide documents one feature: its commands, the resulting behavior, the threats it does
not mitigate, and its test coverage.

## Agents

| Guide | Subject |
|---|---|
| [new-agent.md](new-agent.md) | `nobby new`: create a scheduled agent from a starter |
| [existing-agent.md](existing-agent.md) | `nobby adopt`: write a unit for a scheduled agent that already exists |
| [daemon-agents.md](daemon-agents.md) | `nobby adopt --daemon`: OpenClaw, Hermes Agent and other gateways |
| [desktop.md](desktop.md) | `nobby-desktop`: the graphical interface. Agents, their permissions and their activity; adopting, changing and removing an agent |

## Confinement and credentials

| Guide | Subject |
|---|---|
| [private-network.md](private-network.md) | `nobby network`: an egress allowlist per agent |
| [key-proxy.md](key-proxy.md) | `nobby keys`: a per-agent token in place of a model API key |
| [approvals.md](approvals.md) | `nobby approvals`: approval requests and rules. Cooperative, not enforced |

## Shared services

| Guide | Subject |
|---|---|
| [model-access.md](model-access.md) | `nobby model`: model services |
| [telemetry.md](telemetry.md) | `nobby telemetry`: span storage, export, the run span |
| [notifications.md](notifications.md) | `nobby-agent notify`: ntfy, Slack and Pushover channels |
| [writing-a-service.md](writing-a-service.md) | The declaration file and program of a new shared service |

## Security

- [threat-model.md](threat-model.md): each security property and whether it is enforced
  outside the agent, cooperative, or open.

## Project

| Path | Content |
|---|---|
| [direction.md](direction.md) | Scope, final decisions, and the features of the next release |
| `releases/` | Release notes per version, breaking changes first |
| `design/` | Design notes: specification and design decisions per feature |
| `trials/` | Test records: dated runs per feature |
| `diagrams/` | Architecture diagrams |

Installed path: `/usr/share/doc/nobby-agents-harness/docs/`. Files that the package
compresses are read with `zless`.
