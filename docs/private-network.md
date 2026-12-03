# A limited network: the hosts an agent may reach

Decided by the maintainer 2026-12-02. Built, in 0.8.1, not released.

An agent in the sandbox could reach any host. An agent that is limited reaches this machine and
the hosts on a list of its own, and no other machine. `nobby-agent adopt` limits an agent unless
its owner says open.

## What its owner types

    sudo nobby-agent adopt NAME ... -- COMMAND        asks: limited or open; Enter takes limited
    sudo nobby-hosts limit NAME [HOST...]             limit an agent that exists
    sudo nobby-hosts allow NAME api.example.com       add a host; nothing is started again
    sudo nobby-hosts deny NAME api.example.com
    sudo nobby-hosts watch NAME                       let every host through for a day, written down
    nobby-hosts list NAME                             its list, and each host it asked for today
    sudo nobby-hosts open NAME                        take the limit away

## How the limit is enforced

Two parts. The unit blocks every direct route; the way out decides which hosts get through.

1. The agent's unit. A drop-in sets `IPAddressDeny=any` and allows 127.0.0.1, ::1 and one more
   address of this machine, the agent's own (127.0.1.N). systemd enforces it for every process
   of the unit. The same drop-in sets the proxy variables to the agent's own address.
2. The way out, `nobby-host-proxy.service`. It listens at each limited agent's address, lets a
   request through when the host is on that agent's list, and refuses it otherwise. It runs as
   its own user, holds no key, and may write nowhere.

`nobby-hosts limit` says an agent is limited only when systemd confirms it. Before it writes
anything it tries whether this machine enforces a unit's address rules, with a short transient
unit that may reach no address; systemd accepts the rules on a machine that cannot enforce them.
After it writes, it asks systemd whether it holds the limit for the agent's unit, whether the
unit may reach no more addresses than the limit gives it (another drop-in can add some), and
whether an agent that runs began again, which it tells by the id systemd gives each start. Only
an answer systemd gave counts: one it did not give is not read as "it does not run". Where one
is not so, it says the agent is not limited yet, and why. The try of the machine asks at
127.0.0.1 and, where the machine has it, at ::1. It takes the unit as kept from an address only
when the unit got no answer or was told it is not permitted, having reached the same address a
moment before without the rule.

A connection is let through for as long as its host is. The way out asks about each open
connection again every few seconds, by the agent's list and its watch as they are then, and ends
it when the host is no longer let through: a host taken off the list with `deny`, and a watch
that has ended, end the connections made under them. The same holds while the body of a plain
request is passed on. It is ended within a few seconds; where a write to a side that does not
take it is held up, or the agent sends its body a little at a time, within about half a minute.

One agent can take little from the others.

- Each agent has its own listener and may hold 128 connections at once (`connections` in
  `/etc/nobby-agents/host-proxy.conf`). One more is refused at once.
- All agents together may hold 1024 (`total`), and never more than the open files the service
  may have allow, two for each connection. The unit gives it 4096 files. A connection held costs
  the service about 120 KiB, measured: 1024 of them are about half of the memory its unit gives
  it. It takes eight agents at their most to fill it, never one.
- A connection that is silent for half a minute while its request arrives is dropped. An agent
  that sends its request a little at a time holds one of its own connections and no other's.
- The body of a plain request is passed on in pieces, never held whole.
- A plain request gives its length once, with Content-Length. One sent in pieces
  (Transfer-Encoding), or with two lengths, is refused.

The way out knows which agent is asking by the address it was asked at. An agent's unit may reach
no other agent's address, so it cannot use another agent's list.

## Decided

| Question | Decision | Why |
|---|---|---|
| The name service | Shut for a limited agent; opened for one agent with `limit --resolver`, or by its agent file | An agent can send data out in the names it looks up. The way out looks names up, so most agents need no name service |
| How the way out knows the agent | An address for each agent, enforced by the agent's unit | Another agent cannot claim it. A program outside the harness can ask at any address; such a program is not confined by the harness at all |
| The first list | Empty. No list is shipped | A shipped list is policy, and goes out of date. `watch` is how a list is made |
| `watch` | An explicit choice, 24 hours unless told, 168 at most; ends by itself | A watch left on by mistake would leave the agent open |
| `adopt` | Asks limited or open. Enter and `--yes` take limited. It says what the limit means before it writes | The default is the limited network |
| One service or two | Two. The way out is not the key proxy: its own unit, its own user, no keys | The service that carries every agent's traffic holds no keys |
| The list | Exact names and `*.name` of two parts or more. No line allows everything | A line that allows everything removes the limit |
| Ports | 443 and 80 for a listed host; another port is written with the host | |
| A numeric address | Reached only when written out | |
| A name that leads to a private address | Refused | Otherwise a listed name could be pointed at a machine on the private network |

## An agent the harness knows

An agent's file in `nobby_harness/agents` may say two things about the network:

- `network(way)`: the agent's own commands that send a part of it through the way out, where that
  part does not go by the proxy variables.
- `RESOLVER = True`: it looks names up itself, so its unit lets it reach the name service.

OpenClaw's file has both. Its browser is given the way out as an argument and OpenClaw's own
setting that lets it browse through a proxy; and OpenClaw looks a page's name up before its
browser opens it. Hermes Agent's file has neither: its parts go by the variables.

## What the way out writes

One line for each connection: the agent, the host and port, and whether it was allowed, watched
or refused and why. Never a path, a header or any content.

## What it does not prevent

- An agent sending what it holds to a host on its own list.
- A command run inside the agent with `nobby-agent in`: it is not a process of the unit.
- An agent whose name service is open sending data out in the names it looks up.
- A program on this machine that is not a limited agent asking at an agent's address.
- While an agent is watched, it is not limited to its list.
- A limited agent still reaches everything that listens on 127.0.0.1 of this machine.

## Proven

In a virtual machine, from the built package, with OpenClaw 2026.11.12 and Hermes Agent 0.23.5:

- From inside a limited agent: a direct request by name and by address, another agent's way
  out, and a name lookup are each refused. Its own way out answers for a listed host.
- With an empty list, the work that fetches a page fails and the rest passes. After
  `allow`, all five kinds of work pass, with nothing started again.
- `watch` lets an unlisted host through and writes it down; after `watch --stop` it is refused.
- `adopt --yes` limits both agents before their first start. OpenClaw is given its browser's
  settings and the name service; `open` takes the settings back.
- The way out, inside its unit, may write to no folder and no file, and cannot read a key or
  the key proxy's tokens.

On 2026-12-03, in the same virtual machine, from a built package of each change. Each was shown
to go wrong on the build before the change and to hold on the build with it. A stand-in agent
that tries an outside address every two seconds showed what an agent could reach.

- `nobby-hosts limit` does not call an agent limited when systemd did not read its units again,
  when another drop-in of the unit lets it reach every address, or when systemd does not say
  whether it runs. On the builds before, it said "is limited" in each case, and in the first two
  the agent reached an outside address. The drop-in was a real one. The other two were brought
  about by a program put first on root's PATH for that one command.
- The try of the machine: a transient unit that may reach no address got no answer at 127.0.0.1
  and at ::1, and reached both without the rule.
- A connection made under a watch, and one to a host then taken off with `deny`, were ended
  within 12 seconds. On the build before, both still answered.
- The body of a plain request that was under way when its host was taken off was ended 2 seconds
  after. On the build before, 9.9 MB more of it reached the host in the next 15 seconds.
- A plain request with a body of 400 million bytes arrived whole, and the way out used 18 MiB.
  On the build before, the way out was killed at its memory limit and another agent had no way
  out for about 30 seconds.
- Of 300 connections at once from one agent, 128 were held and the rest refused at once. A
  connection that sent nothing was dropped.
- 1024 connections held at once, by one stand-in whose own number was raised for it, used about
  80 MiB. Another agent was answered until then, and refused at 1024. On the build before, about
  500 connections used up the open files and another agent got no answer.
- A plain request sent in pieces was answered 400.
- No agent can be named `hosts`. On the build before, `nobby-agent remove hosts --purge` took
  away the lists of OpenClaw and Hermes Agent.
- After each change: the release's own checks as root, OpenClaw and Hermes Agent limited again
  while they ran, and Hermes Agent's five kinds of work, one of which fetches a page.

## Not proven

- The question `adopt` asks, typed at a terminal. The offline tests cover it.
- A model service on another machine given with `--model`. The offline tests cover it.
- A direct request from inside an agent after `open`.
- Any agent but the two named, and any machine but the virtual one.
- A machine that does not enforce a unit's address rules. It was stood in for by a `systemd-run`
  that dropped the rule: `limit` then refused and wrote nothing.
- Whether a run that is under way when the limit is put on is limited. On this machine the
  rules held for a unit that already ran as soon as systemd had read its units again, with no
  restart. `limit` does not go by that, and says such a run is not limited.
- That a connection is ended within about half a minute when a write is held up. The offline
  tests and the runs above cover a connection that flows and one that is silent.

## Not built

- A model service on the owner's own network, reached by name, is refused by the way out,
  because the name leads to a private address. It has to be named and listed by its numeric
  address. `adopt` says so when it limits an agent that is given such a service.
- `nobby-agent new` does not ask about the network: an agent it makes is open.
