# Network limits: design decisions

Why the limited network is built the way it is. Decided by the maintainer 2026-12-02; built
and released in 0.8.1. The guide is `private-network.md`.

## Decided

| Question | Decision | Why |
|---|---|---|
| The name service | Shut for a limited agent; opened for one agent with `limit --resolver`, or by its agent file | An agent can send data out in the names it looks up. The egress proxy looks names up, so most agents need no name service |
| How the egress proxy knows the agent | An address for each agent, enforced by the agent's unit | Another agent cannot claim it. A program outside the harness can ask at any address; such a program is not confined by the harness at all |
| The first list | Empty. No list is shipped | A shipped list is policy, and goes out of date. `watch` is how a list is made |
| `watch` | An explicit choice, 24 hours unless told, 168 at most; ends by itself | A watch left on by mistake would leave the agent open |
| `adopt` | Asks limited or open. Enter and `--yes` take limited. It says what the limit means before it writes | The default is the limited network |
| One service or two | Two. The egress proxy is not the key proxy: its own unit, its own user, no keys | The service that carries every agent's traffic holds no keys |
| The list | Exact names and `*.name` of two parts or more. No line allows everything | A line that allows everything removes the limit |
| Ports | 443 and 80 for a listed host; another port is written with the host | |
| A numeric address | Reached only when written out | |
| A name that leads to a private address | Refused | Otherwise a listed name could be pointed at a machine on the private network |

## An agent the harness knows

An agent's file in `nobby_harness/agents` may say two things about the network:

- `network(way)`: the agent's own commands that send a part of it through the egress proxy, where that
  part does not go by the proxy variables.
- `RESOLVER = True`: it looks names up itself, so its unit lets it reach the name service.

OpenClaw's file has both. Its browser is given the egress proxy as an argument and OpenClaw's own
setting that lets it browse through a proxy; and OpenClaw looks a page's name up before its
browser opens it. Hermes Agent's file has neither: its parts go by the variables.

