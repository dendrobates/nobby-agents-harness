# Limit an agent's network

By default an agent in the sandbox can reach any host. A limited agent can reach this
machine and the hosts on its own list, and nothing else. `nobby-agent adopt` limits an
agent unless you say `--open`. `nobby-agent new` does not (issue #19).

## Commands

    sudo nobby-hosts limit NAME [HOST...]       limit an agent; its list starts with these hosts
    sudo nobby-hosts allow NAME HOST...         add hosts; the agent is not restarted
    sudo nobby-hosts deny NAME HOST...          remove hosts
    sudo nobby-hosts watch NAME                 allow every host for 24 hours and record each
    sudo nobby-hosts watch NAME --stop          end the watch now
    nobby-hosts list NAME                       its list, and each host it asked for today
    sudo nobby-hosts open NAME                  remove the limit

## Build a list

The list starts empty, and the harness ships no lists.

1. `sudo nobby-hosts watch NAME`. The agent reaches every host for 24 hours, and each one
   is recorded. `--hours N` sets another length, up to 168. The watch ends by itself.
2. Use the agent as you normally do.
3. `nobby-hosts list NAME` shows what it asked for.
4. `sudo nobby-hosts allow NAME HOST...` for the ones you accept.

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
  address and passes a request only when the host is on that agent's list. It runs as its
  own user, holds no keys and can write nowhere.

`limit` reports an agent as limited only when systemd confirms it. Before writing
anything it tests that this machine enforces address rules. If it cannot confirm the
limit, it says the agent is not limited yet, and why.

Removing a host with `deny`, or the end of a watch, closes open connections to that host
within seconds, and within about 30 seconds in the worst case.

## DNS

DNS is closed for a limited agent. The egress proxy resolves names, so most agents need
none. `limit --resolver` opens it for an agent that resolves names itself, as a browser
does. An agent with DNS open can send data out in the names it looks up.

## OpenClaw and Hermes Agent

Add `--as openclaw` or `--as hermes` to `limit`, or to `adopt`.

- **OpenClaw:** the harness points its browser at the egress proxy and opens DNS, which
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
- A command run with `nobby-agent in`. It is not a process of the unit.
- An agent with DNS open sending data out in DNS lookups.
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
