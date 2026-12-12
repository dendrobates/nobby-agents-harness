# Egress allowlist (`nobby network`, `nobby-host-proxy.service`): design decisions

Decided by the maintainer 2026-12-02. Released in 0.8.1. Guide: `private-network.md`. Test
record: `trials/private-network.md`.

## Design decisions

| Subject | Decision | Rationale |
|---|---|---|
| DNS | Blocked for an agent with an egress allowlist; allowed for one agent with `limit --dns`, or by its agent file | An agent can exfiltrate data in the names it resolves. The egress proxy resolves names, so most agents need no DNS access |
| How the egress proxy identifies the agent | An address for each agent, enforced by the agent's unit. Amended 2026-12-12 by `design/agent-identity.md`, decision 14: the agent is the one whose systemd unit the connection comes from, and a connection at an agent's address from any other unit is refused | Another agent cannot use it. Until the amendment, a program outside the harness could connect to any of the addresses |
| The first list | Empty. No list is shipped | A shipped list is policy, and becomes outdated. `watch` is how a list is built |
| `watch` | An explicit choice, 24 hours by default, 168 at most; expires automatically | A watch left on by mistake would leave the agent with no egress allowlist |
| `adopt` | Asks limited or open. Enter and `--yes` select limited. It reports what the limit means before it writes | The default is an egress allowlist |
| One service or two | Two. The egress proxy is not the key proxy: its own unit, its own user, no keys | The service that carries every agent's traffic holds no keys |
| The list | Exact names and `*.name` of two labels or more. No line allows everything | A line that allows everything removes the limit |
| Ports | 443 and 80 for a listed host; another port is listed with the host | |
| A numeric address | Allowed only when listed explicitly | |
| A name that resolves to a private address | Refused | Otherwise a listed name could be pointed at a machine on the private network |

## Per-kind agent files in `nobby_harness/agents`

An agent's file in `nobby_harness/agents` may define two things about the network:

- `network(way)`: the agent's own commands that route a component of it through the egress proxy, where that
  component ignores the proxy environment variables.
- `RESOLVER = True`: it resolves names itself, so its unit allows it to reach DNS.

OpenClaw's file has both. Its browser is given the egress proxy as an argument and OpenClaw's own
setting that allows browsing through a proxy; and OpenClaw resolves a page's host name before its
browser opens it. Hermes Agent's file has neither: its components use the proxy environment variables.

