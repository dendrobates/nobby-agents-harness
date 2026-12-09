# Network limits: trial record

The dated runs behind `private-network.md`: what was tested, on what, and what was not. The
text below is as it was written at the time of each run, with the egress proxy called by that
name.

## Test results

In a virtual machine, from the built package, with OpenClaw 2026.11.12 and Hermes Agent 0.23.5:

- From inside a limited agent: a direct request by name and by address, another agent's address
  of the egress proxy, and a name lookup are each refused. Its own address of the egress proxy answers for a listed host.
- With an empty list, the work that fetches a page fails and the rest passes. After
  `allow`, all five kinds of work pass, with nothing started again.
- `watch` lets an unlisted host through and writes it down; after `watch --stop` it is refused.
- `adopt --yes` limits both agents before their first start. OpenClaw is given its browser's
  settings and the name service; `open` takes the settings back.
- The egress proxy, inside its unit, may write to no directory and no file, and cannot read a key or
  the key proxy's tokens.

On 2026-12-03, in the same virtual machine, from a built package of each change. Each was shown
to go wrong on the build before the change and to hold on the build with it. A mock agent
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
- A plain request with a body of 400 million bytes arrived whole, and the egress proxy used 18 MiB.
  On the build before, the egress proxy was killed at its memory limit and another agent had
  no egress proxy for about 30 seconds.
- Of 300 connections at once from one agent, 128 were held and the rest refused at once. A
  connection that sent nothing was dropped.
- 1024 connections held at once, by one mock whose own number was raised for it, used about
  80 MiB. Another agent was answered until then, and refused at 1024. On the build before, about
  500 connections used up the open files and another agent got no answer.
- A plain request sent in pieces was answered 400.
- No agent can be named `hosts`. On the build before, `nobby-agent remove hosts --purge` took
  away the lists of OpenClaw and Hermes Agent.
- After each change: the release's own checks as root, OpenClaw and Hermes Agent limited again
  while they ran, and Hermes Agent's five kinds of work, one of which fetches a page.

## Test coverage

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

## Not implemented

- A model service on the owner's own network, reached by name, is refused by the egress proxy,
  because the name leads to a private address. It has to be named and listed by its numeric
  address. `adopt` says so when it limits an agent that is given such a service.
- `nobby-agent new` does not ask about the network: an agent it makes is open.
