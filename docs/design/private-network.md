# Egress allowlist (`nobby network`, `nobby-host-proxy.service`): design decisions

Decided by the maintainer 2026-12-02. Released in 0.8.1. Guide: `private-network.md`. Test
record: `trials/private-network.md`. Amended 2026-12-12 by `design/agent-identity.md`,
implementation step 8, released in 0.8.4; its test record is
`trials/agent-identity.md`.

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
| A numeric address, amended 2026-12-23 ([#108](https://github.com/dendrobates/nobby-agents-harness/issues/108)) | Allowed only when listed explicitly. An IPv4 address is accepted in dotted decimal with four parts only: a host of one to four parts that are each a decimal, octal or hexadecimal number is refused in a request (`refused=not-a-host`) and is an entry that is not parsed in an agent file. Releases through 0.8.6 resolved such a host as a name | `getaddrinfo()` returns the address that such a form denotes without a DNS query, so during a watch an agent reached an address that was not listed |
| A name that resolves to a private address | Refused | Otherwise a listed name could be pointed at a machine on the private network |
| A list that is no agent's, added 2026-12-12 | The list `nobby-telemetry`, which `nobby telemetry export` writes, is served for `nobby-telemetry-proxy.service` and no other unit | The telemetry proxy's export is the one use of the egress proxy by the harness itself. The command that sets it up runs in a shell and is refused, so the telemetry proxy sends the test request (`design/telemetry-delivery.md`, decision 8) |
| A listed host that does not accept the connection, amended 2026-12-12 ([#72](https://github.com/dendrobates/nobby-agents-harness/issues/72)) | Answered 502, or 504 when the connection attempt timed out after 30 s. The journal line is `refused=no-answer`, as before. Release 0.8.3 answered 403 | For a plain HTTP request a client cannot tell a 403 of `nobby-host-proxy.service` from a 403 of the host. `nobby-telemetry-proxy.service` retries a request answered 500 or more and drops one answered 403 |
| A connection turned away for its unit, added 2026-12-12 | Answered 403 before a request is read, counted in the journal by agent, reason and unit, and it holds none of the agent's connections | A process outside the agent cannot use up the agent's limit of connections |
| `nobby network open` for an agent that is not running, added 2026-12-23 | `--stopped` removes the limit of an agent whose kind has settings of its own and that is `inactive` or `failed`, leaves those settings and prints the commands that revert them. After every `open` the `IPAddressDeny` systemd has for the unit is read, and a limit that is still loaded is exit status 1 (`agent-removal.md`, "Amendment to `design/private-network.md`") | An agent that could not start with its egress allowlist could not be opened, and the result of `daemon-reload` was not read |
| A plain request, amended 2026-12-23 ([#108](https://github.com/dendrobates/nobby-agents-harness/issues/108)) | After the request and its body the proxy relays from the host to the client only, and does not forward `Upgrade`, `TE` or `Trailer` | The proxy authorized one request of one length. It relayed both ways after it, so bytes sent after the body, a second request with another `Host` among them, reached the host unexamined |
| A connection turned away for its unit, amended 2026-12-23 ([#109](https://github.com/dendrobates/nobby-agents-harness/issues/109)) | It holds none of the connections all agents share. At most 16 such connections are read from, for 1 second in all each, and one more is answered and closed at once | It held one of the total for up to 2 seconds, so a process that opened connections had every agent answered `too-many-connections-total` |

## Per-kind agent files in `nobby_harness/agents`

An agent's file in `nobby_harness/agents` may define two things about the network:

- `network(way)`: the agent's own commands that route a component of it through the egress proxy, where that
  component ignores the proxy environment variables.
- `RESOLVER = True`: it resolves names itself, so its unit allows it to reach DNS.

OpenClaw's file has both. Its browser is given the egress proxy as an argument and OpenClaw's own
setting that allows browsing through a proxy; and OpenClaw resolves a page's host name before its
browser opens it. Hermes Agent's file has neither: its components use the proxy environment variables.

