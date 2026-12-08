# Limit an agent's network

By default an agent in the sandbox can reach any host. A limited agent can reach this
machine and the hosts on its own list, and nothing else. `nobby adopt` limits an
agent unless you say `--network open`. `nobby new` does not (issue #19).

## Commands

    sudo nobby network limit NAME [HOST...]       limit an agent; its list starts with these hosts
    sudo nobby network allow NAME HOST...         add hosts; the agent is not restarted
    sudo nobby network deny NAME HOST...          remove hosts
    sudo nobby network watch NAME                 allow every host for 24 hours and record each
    sudo nobby network watch NAME --stop          end the watch now
    nobby network show NAME                       its list, and each host it asked for today
    nobby network list                            each limited agent, and its requests today
    sudo nobby network open NAME                  remove the limit

## Build a list

The list starts empty, and the harness ships no lists.

1. `sudo nobby network watch NAME`. The agent reaches every host for 24 hours, and each one
   is recorded. `--hours N` sets another length, up to 168. The watch ends by itself.
2. Use the agent as you normally do.
3. `nobby network show NAME` shows what it asked for.
4. `sudo nobby network allow NAME HOST...` for the ones you accept.

While an agent is watched it is not limited.

## What a list entry can be

- An exact name, `api.example.com`, or a wildcard with at least two parts, `*.example.com`.
  No entry allows everything.
- Ports 443 and 80. Another port is written with the host: `api.example.com:8443`.
- A numeric address, only when written out.
- A name that resolves to a private address is refused. A model service on your own
  network must be named and listed by its numeric address. `adopt` tells you when this
  applies.

## How it is enforced

- **The unit.** A drop-in sets `IPAddressDeny=any` and allows 127.0.0.1, ::1 and one
  address of the agent's own, 127.0.1.N. systemd enforces this for every process of the
  unit. The drop-in also sets the proxy variables to the agent's address.
- **The egress proxy,** `nobby-host-proxy.service`. It listens at each limited agent's
  address and forwards a request only when the host is on that agent's list. It runs as its
  own user, holds no keys and can write nowhere.

`limit` reports an agent as limited only when systemd confirms it. Before writing
anything it tests that this machine enforces systemd IP address filtering (`IPAddressDeny=`). If it cannot confirm the
limit, it says the agent is not limited yet, and why.

Removing a host with `deny`, or the end of a watch, closes open connections to that host
within seconds, and within about 30 seconds in the worst case.

## DNS

DNS is blocked for a limited agent. The egress proxy resolves names, so most agents need
none. `limit --dns` allows it for an agent that resolves names itself, as a browser
does. An agent with DNS allowed can exfiltrate data in DNS queries.

## OpenClaw and Hermes Agent

The agent's kind is in its unit, where `nobby adopt --kind KIND` wrote it. For an agent
adopted before 0.8.2, add `--kind openclaw` or `--kind hermes` to `limit` once.

- **OpenClaw:** the harness points its browser at the egress proxy and allows DNS, which
  OpenClaw needs. `open` reverses both.
- **Hermes Agent:** needs nothing extra. It follows the proxy variables.

## Capacity

- Each agent can hold 128 connections at once. All agents together can hold 1024.
  Both are settings in `/etc/nobby-agents/host-proxy.conf`: `connections` and `total`.
- A connection that sends nothing for 30 seconds while its request arrives is dropped.
- One agent cannot use up the proxy for the others.

## What it logs

One line per connection, to the journal: the agent, the host and port, and whether it was
allowed, watched or refused, and why. Never a path, a header or content.

## What it does not prevent

- An agent sending what it holds to a host on its own list.
- An agent reaching another host at the same address as a listed host, through a `CONNECT`
  tunnel. For `CONNECT` the egress proxy authorizes the TCP destination, host and port. It
  does not see the TLS server name or the HTTP `Host` header inside the tunnel. Where a
  listed host shares an address with other hosts, as on a CDN, and the server accepts a
  `Host` header that differs from the TLS server name, the agent can reach those hosts. For
  a plain HTTP request the egress proxy sends a `Host` header built from the request target,
  so this does not apply.
- A command run with `nobby exec`. It is not a process of the unit.
- An agent with DNS allowed exfiltrating data in DNS queries.
- A limited agent reaching anything that listens on 127.0.0.1.
- A program on this machine that is not a limited agent using an agent's address.

## Tested

With OpenClaw 2026.11.12 and Hermes Agent 0.23.5 in one virtual machine, from the built
package: direct requests refused, listed hosts reached, `watch`, `allow` and `deny`,
connection limits, and `adopt --yes` limiting both before their first start.

Not tested: any other agent, any machine but that virtual one, and the `adopt` question
typed at a terminal.

Why it is built this way: `design/private-network.md`. The dated runs:
`trials/private-network.md`.
