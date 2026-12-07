# Nobby documentation

Start with the guide for what you want to do. Each guide says what to type, what happens,
and what the feature does not prevent.

## Run an agent

| Guide | Use it to |
|---|---|
| [Write your first agent](new-agent.md) | Create a new agent that already runs |
| [Adopt an existing agent](existing-agent.md) | Put a script or project you already have under the harness |
| [Long-running agents](long-running-agents.md) | Adopt a gateway such as OpenClaw or Hermes Agent |

## Control what it can do

| Guide | Use it to |
|---|---|
| [Limit an agent's network](private-network.md) | Restrict an agent to a list of hosts |
| [Keep model keys out of agents](key-proxy.md) | Give an agent a token instead of a model key |
| [Approvals](approvals.md) | Have an agent ask before it acts |

## Shared services

| Guide | Use it to |
|---|---|
| [Model access](model-access.md) | Set up a model service that any agent can use |
| [Telemetry](telemetry.md) | See what an agent did, as traces |
| [Notifications](notifications.md) | Send notifications to ntfy, Slack or Pushover |
| [Writing a shared service](writing-a-service.md) | Add a service of your own |

## What is and is not protected

- [The threat model](threat-model.md): for each property an owner would expect, whether it
  is enforced, held only by an agent's good behaviour, or open.

## The project

- [Direction](direction.md): what the project is for, what is decided, and what the next
  release holds.
- `releases/`: what changed in each release, breaking changes first.
- `design/`: why each feature is built the way it is.
- `trials/`: the dated test runs behind each guide.
- `diagrams/`: architecture diagrams.

In an installed package these files are under `/usr/share/doc/nobby-agents-harness/docs/`,
and the larger ones are compressed: read them with `zless`.
