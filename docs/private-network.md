# Egress allowlist: `nobby network` and `nobby-host-proxy.service`

An agent in the sandbox with no egress allowlist can connect to any host. An agent with an
egress allowlist can connect to loopback addresses and to the hosts on its allowlist only.

- `nobby adopt` sets an egress allowlist unless given `--network open`.
- `nobby new` sets none
  ([#19](https://github.com/dendrobates/nobby-agents-harness/issues/19)).

Design decisions: `design/private-network.md`. Test record: `trials/private-network.md`.

The egress proxy serves an agent's own systemd unit only. It reads the unit of each caller
from the kernel when a connection is accepted (`design/agent-identity.md`). A connection at
an agent's `127.0.1.N` address is served when it comes from that agent's unit, and is
answered 403 otherwise: from a shell, from another service, or from another agent's unit.
A host on the allowlist that does not accept the connection is answered 502, or 504 when the
attempt times out after 30 s; a host that is not on the allowlist is answered 403.
To use an agent's allowlist from a shell, run the command inside the agent:

    sudo nobby exec AGENT -- COMMAND

## Commands

| Command | Effect |
|---|---|
| `sudo nobby network limit NAME [HOST...]` | Sets an egress allowlist for the agent, with these hosts as its first entries |
| `sudo nobby network allow NAME HOST...` | Adds entries. The agent is not restarted |
| `sudo nobby network deny NAME HOST...` | Removes entries |
| `sudo nobby network watch NAME [--hours N]` | Allows every host for 24 hours, or N hours up to 168, and logs each host. Ends without a command |
| `sudo nobby network watch NAME --stop` | Ends the watch |
| `nobby network show NAME [--since WHEN] [--json]` | Prints the allowlist and each host the agent requested today, or since WHEN. `--json` prints one JSON document (`design/desktop.md`) |
| `nobby network list` | Prints each agent with an egress allowlist and its requests today |
| `sudo nobby network open NAME` | Removes the egress allowlist. It then reads the `IPAddressDeny` systemd has for the unit: while that is still `0.0.0.0/0` and `::/0`, or systemd gives no answer, it says the limit is still loaded and exits with status 1. For OpenClaw, whose own settings name the egress proxy, the agent has to be active: its own commands revert them while it runs |
| `sudo nobby network open NAME --stopped` | The same for an OpenClaw agent that is `inactive` or `failed`, such as one that does not start with its allowlist: the allowlist is removed, OpenClaw's own settings are left, and the command prints each `sudo nobby exec NAME -- ...` line that reverts one, to run once the agent is active. Until then OpenClaw's browser sends its requests to an address where `nobby-host-proxy.service` refuses them. Refused when systemd gives no answer for the unit or reports another state |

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
| IP address | `192.0.2.10` | Matches only when the entry is the address itself. An IPv4 address is in dotted decimal with four parts |

A host of one to four parts that are each a decimal, octal (leading `0`) or hexadecimal
(`0x`) number, and that is not an IPv4 address in dotted decimal with four parts, is not
accepted: `3221225994`, `0xc000020a`, `192.0.522` and `0300.0.2.10` are forms that
`inet_aton()` reads as `192.0.2.10`. A request for such a host is refused with
`refused=not-a-host`, also during a watch. An agent file with such an entry is not parsed, so
it allows no host, and `nobby network allow` rejects the entry.

A name that resolves to a private address is rejected. A model service on a private network
is listed by its IP address. `nobby adopt` reports when this applies. An address is accepted
for a name when it is globally reachable by the registries of special-purpose addresses and
is neither multicast nor reserved; an IPv4-mapped IPv6 address is judged as its IPv4 address.
From release 0.8.6 that excludes `100.64.0.0/10`, the shared address space of RFC 6598,
which overlay networks and cloud networks assign: through 0.8.5 a listed name that resolved
there was reached. A host with such an address is listed by the address.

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
| Connections in total | 1024 | `total`, at most what the unit's `LimitNOFILE=4096` allows at three open files for each connection: 1,258 |
| Connections waiting to be accepted at one address | 128 | None |
| Idle time while a request is being received | 30 s, then the connection is closed | None |

- The per-agent limit keeps one agent from using the total for all agents. A connection that
  is turned away because its caller is not the address's agent holds none of that agent's
  connections and none of the total for all agents. At most 16 such connections are read
  from, for 1 second each, so that the caller receives its answer; one more is answered and
  closed at once.
- When the egress proxy cannot determine the unit of a connection of its own at start, it
  exits with status 4, and the unit is `failed` and is not restarted.
- A package upgrade does not restart the egress proxy. It runs the earlier release's code,
  and serves any caller at an agent's address, until
  `sudo systemctl restart nobby-host-proxy.service`. A restart closes the connections that
  are open through it.

## journald entries

One entry per connection: agent, host, port, and whether it was allowed, watched or refused,
with the reason. No path, header or body. Connections refused before a request is read are
counted in one entry for each agent, reason and unit, at most every 10 s:
`agent=NAME host=- refused=no-agent-unit n=COUNT unit=UNIT`. `nobby network list` counts
them among the refused.

In an entry with `host=-`, `agent=NAME` is the agent whose address the connection arrived
at. With `refused=unidentified` the unit of the peer was not determined: the peer closed
the connection before `nobby-host-proxy.service` looked up its socket. Any process that
reaches that address can cause such an entry, so it is no record of that agent's own
process ([#81](https://github.com/dendrobates/nobby-agents-harness/issues/81)).

`nobby-host-proxy.service` also sends one span for each request of an agent unit, when the
connection closes or the request is refused: the same host, port, verdict and reason, and
the bytes relayed (`design/proxy-spans.md`, `telemetry.md`). No path, header or content.
`nobby telemetry show AGENT` prints it as `CONNECT HOST:PORT` with `sent by the egress proxy`.

- `nobby network list` and `nobby network show NAME` read the journald entries, not the
  spans. The entries are unchanged.
- At most 16 spans for refused requests of one agent in 10 s. Each refusal still has its
  journald entry. A connection refused before a request is read has no span.
- An agent unit with `Environment=NOBBY_OTEL=off` has no span. One with `NOBBY_OTEL=harness` has it.
- When the service is stopped, each open connection has its span sent with
  `nobby.end=service-stopped`.

`nobby network list` and `nobby network show NAME` read these entries from the system
journal, which root and members of `adm` and `systemd-journal` read. For any other user they
print the allowlist and state that the counts are not known.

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
- A process that root or the agent's own unit starts inside that unit using the agent's
  allowlist: it is the agent.

## Test coverage

Run in one virtual machine, from the built package, with OpenClaw 2026.11.12 and Hermes
Agent 0.23.5: direct connections rejected, listed hosts reached, `watch`, `allow`, `deny`,
the connection limits, and `adopt --yes` setting an allowlist for both before their first
start.

Not tested: any other agent; any host other than that virtual machine; the `adopt` prompt
answered at a terminal.
