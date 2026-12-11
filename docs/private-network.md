# Egress allowlist: `nobby network` and `nobby-host-proxy.service`

An agent in the sandbox with no egress allowlist can connect to any host. An agent with an
egress allowlist can connect to loopback addresses and to the hosts on its allowlist only.

- `nobby adopt` sets an egress allowlist unless given `--network open`.
- `nobby new` sets none
  ([#19](https://github.com/dendrobates/nobby-agents-harness/issues/19)).

Design decisions: `design/private-network.md`. Test record: `trials/private-network.md`.

## Commands

| Command | Effect |
|---|---|
| `sudo nobby network limit NAME [HOST...]` | Sets an egress allowlist for the agent, with these hosts as its first entries |
| `sudo nobby network allow NAME HOST...` | Adds entries. The agent is not restarted |
| `sudo nobby network deny NAME HOST...` | Removes entries |
| `sudo nobby network watch NAME [--hours N]` | Allows every host for 24 hours, or N hours up to 168, and logs each host. Ends without a command |
| `sudo nobby network watch NAME --stop` | Ends the watch |
| `nobby network show NAME` | Prints the allowlist and each host the agent requested today |
| `nobby network list` | Prints each agent with an egress allowlist and its requests today |
| `sudo nobby network open NAME` | Removes the egress allowlist |

## Build an allowlist

An allowlist starts empty. The package ships none.

1. `sudo nobby network watch NAME`. The allowlist is not enforced during the watch.
2. Use the agent.
3. `nobby network show NAME` prints the hosts it requested.
4. `sudo nobby network allow NAME HOST...` for the hosts to keep.

## Allowlist entries

| Entry | Example | Rule |
|---|---|---|
| Exact host name | `api.example.com` | Ports 443 and 80 |
| Wildcard | `*.example.com` | At least two labels after `*`. No entry matches every host |
| Host with port | `api.example.com:8443` | That port only |
| IP address | `192.0.2.10` | Matches only when the entry is the address itself |

A name that resolves to a private address is rejected. A model service on a private network
is listed by its IP address. `nobby adopt` reports when this applies.

## Enforcement

| Layer | Mechanism |
|---|---|
| The agent unit | A drop-in sets `IPAddressDeny=any` and allows `127.0.0.1`, `::1` and one loopback address assigned to the agent, `127.0.1.N`. systemd applies this to every process of the unit. The drop-in also sets the HTTP proxy environment variables to that address |
| `nobby-host-proxy.service` (the egress proxy) | Listens on each agent's `127.0.1.N` address. Forwards a request only when the host is on that agent's allowlist. Runs as its own user, holds no key, has no writable path |

- `limit` tests that the host enforces `IPAddressDeny=` before it writes anything, and
  reports an allowlist as set only after systemd confirms the unit's property. Otherwise it
  reports that no allowlist is set, with the reason.
- After `deny`, or at the end of a watch, open connections to the removed host are closed
  within 30 seconds.

## DNS

DNS is blocked for an agent with an egress allowlist. The egress proxy resolves names.
`limit --dns` allows DNS for an agent that resolves names itself, such as one that runs a
browser. An agent with DNS allowed can exfiltrate data in DNS queries.

## OpenClaw and Hermes Agent

The agent's kind is read from its unit, where `nobby adopt --kind KIND` writes it. For an
agent adopted before 0.8.2, pass `--kind openclaw` or `--kind hermes` to `limit` once.

| Kind | What `limit` also does |
|---|---|
| `openclaw` | Sets OpenClaw's browser proxy to the egress proxy and allows DNS. `open` reverses both |
| `hermes` | Nothing. Hermes Agent reads the HTTP proxy environment variables |

## Capacity

| Limit | Default | Setting in `/etc/nobby-agents/host-proxy.conf` |
|---|---|---|
| Connections per agent | 128 | `connections` |
| Connections in total | 1024 | `total` |
| Idle time while a request is being received | 30 s, then the connection is closed | None |

The per-agent limit keeps one agent from using the total for all agents.

## journald entries

One entry per connection: agent, host, port, and whether it was allowed, watched or refused,
with the reason. No path, header or body.

## Threats not mitigated

- An agent sending data it holds to a host on its allowlist.
- An agent reaching another host at the same IP address as a listed host, through a
  `CONNECT` tunnel. For `CONNECT` the egress proxy authorizes the TCP destination host and
  port. It does not see the TLS server name or the HTTP `Host` header inside the tunnel.
  Where a listed host shares an address with other hosts, as on a CDN, and the server
  accepts a `Host` header that differs from the TLS server name, the agent reaches those
  hosts. For a plain HTTP request the egress proxy sets `Host` from the request target, so
  this does not apply.
- A command run with `nobby exec` by the agent's Unix user, without `sudo`. It is not a
  process of the agent unit. Run with `sudo`, it is, and the allowlist applies.
- An agent with DNS allowed exfiltrating data in DNS queries.
- An agent with an egress allowlist connecting to any listener on `127.0.0.1`.
- A local process that is not an agent connecting to the egress proxy at an agent's
  `127.0.1.N` address.

## Test coverage

Run in one virtual machine, from the built package, with OpenClaw 2026.11.12 and Hermes
Agent 0.23.5: direct connections rejected, listed hosts reached, `watch`, `allow`, `deny`,
the connection limits, and `adopt --yes` setting an allowlist for both before their first
start.

Not tested: any other agent; any host other than that virtual machine; the `adopt` prompt
answered at a terminal.
