# A new agent that already runs

Decided by the maintainer 2026-11-24. Built: `new`, `run` and `see` in 0.6.0, `remove` and the
shorter `see` in 0.6.1.

The slow part of writing an agent was never its own code. It was the unit: the user, the
sandbox grants, the private items, the limits, the timer; then putting the code where the unit
expects it, and finding out by trial what the sandbox lets it reach. `nobby-agent new` does that
part, and leaves a working agent to change.

## What its author types

    sudo nobby-agent new digest

    Made the agent "digest":
      code      /usr/local/share/nobby-agents/digest/agent.py    yours to edit, no sudo
      unit      /etc/systemd/system/agent-digest.service
      timer     /etc/systemd/system/agent-digest.timer    not enabled
      settings  /etc/nobby-agents/digest/
      state     /var/lib/nobby-agents/digest/    made when it first runs
      model     local    the service it asks

    Ran it once, in its sandbox:
    hello from digest
    the model answered: ready
    status 0, 5.6 seconds

    Edit the code, then:    sudo nobby-agent run digest
    See what it can reach:  sudo nobby-agent see digest
    Schedule it:            sudo systemctl enable --now agent-digest.timer

## What it makes

- **The code**, one file. It runs as it is: it prints a line, asks a model when a model service
  is granted, and records one step and one moment of telemetry. The file and its folder belong
  to the person who ran the command, so editing needs no root. The agent reads it and cannot
  write it. `--shell` makes a shell script in place of the Python one.
- **The unit.** The agent runs as the service user, in the sandbox, and may see two folders
  beyond the read-only system: its settings, read-only, and its state, which it may write.
  Every grant is one line with a comment above it, and the lines to add a folder, a private item
  or a model service are there to copy. It has a memory limit and a time limit.
- **A timer**, hourly, not enabled. Its comments give the other forms.
- **The settings folder.** Its state folder is made by systemd when it first runs.

It asks the first model service that is set up, or the one `--model NAME` names, and its unit
is granted that service's key. With no service set up the agent is made without one, and says
how to add one. `--no-run` makes it and starts nothing.

Nothing that is there already is replaced. A name that is taken, by code or by a unit, is
refused, and what is there is not touched.

## Running it again, and seeing what it reaches

    sudo nobby-agent run digest

runs the unit's own command now, in a transient unit with the unit's settings, with its output
on the terminal, and then says its exit status and how long it took. It is `nobby-run-agent
digest`, which now runs the unit's own command when none is given.

    sudo nobby-agent see digest

prints what the sandbox lets the agent see and reach: the probe, started the same way. Every
line is the probe's own, but for two kinds a machine can have a hundred of. The local listeners
and the abstract sockets are counted, one line each:

    listen 103 reachable, 4 no-answer, on 24 ports of this machine; nobby-agent see digest --all lists them
    abstract 30 sockets visible; nobby-agent see digest --all lists them

An agent reaches them all unless its network is limited, and then still those on 127.0.0.1
(`private-network.md`). So the list says little about one agent's grants, and it hid the folders
and grants that do. `--all` prints every line.

## Taking it away

    sudo nobby-agent remove digest

    This removes the agent "digest":
      /etc/systemd/system/agent-digest.service    its unit
      /etc/systemd/system/agent-digest.timer    its timer
      /usr/local/share/nobby-agents/digest/    its code
    and leaves, unless --purge is given:
      /etc/nobby-agents/digest/    its settings
      /var/lib/nobby-agents/digest/    its state
    Remove it? [y/N]:

It lists what it will take away and removes nothing without a yes. On a yes it stops and
disables the timer, stops the agent, removes the unit, the timer, any drop-ins of the unit and
the code, and tells systemd. The settings and the state stay unless `--purge` is given. A model
service and a private item are never touched; it names the private items the unit held, so that
they can be dealt with. The tokens of the key proxy that the agent was given are taken away, with
or without `--purge`, before anything is removed; when they cannot be, nothing is removed
(`key-proxy.md`). `--yes` asks nothing, for a script. Any agent whose unit is in
`/etc/systemd/system` can be removed this way, whoever made it.

## What it does not do

- It does not say what an agent was refused. The sandbox hides a path by making it absent, so a
  refusal looks like a missing file. `see` shows what is there.
- It does not package an agent for other people.
- It does not put the harness on an agent that exists. That is `nobby-agent adopt`
  (`existing-agent.md`).
- It does not ask about the network. An agent it makes reaches any host until its owner limits
  it with `nobby-hosts limit` (`private-network.md`).
- It makes system units only, so it is run as root.

## How it is extended

A starter is a folder holding one file, in `/usr/share/nobby-agents-harness/starters`. The
package ships two, `python` and `shell`. `@NAME@` in the file becomes the agent's name.

## Proven, and not

Proven by `tests/test_agent_cli.py` and `tests/test_run_agent.py`, with stand-ins for systemd:
what `new` writes and with which modes, which model service and key the unit names, that a name
that is taken changes nothing, what `run` and `see` start, and that both starters run as plain
programs.

Shown on one machine from a checkout, 2026-11-24, in folders made for the run and not as root:
`new` made both kinds of agent with a model service named in the unit; `systemd-analyze verify`
accepted the unit and the timer; and each starter, run by hand in the real sandbox with the
grants its unit gives it, printed its line and the answer of a model server on that machine.

Shown on the same machine with the 0.6.0 packages installed, as root through sudo: `new` made
an agent and ran it once, and it printed its line and a model's answer. Its code belonged to the
person who ran the command, who changed it without root, and `run` showed the change. `see`
showed the agent its settings folder and one model service's file read-only, its state folder
writable, no private item, no sign-in, its code read-only, and every local listener reachable,
which is the open network `threat-model.md` describes.

That run showed one thing to put right, since done: `see` printed the probe whole, and on a
machine with many listeners the folders and grants were followed by a hundred lines of them.

Shown on the same machine by the release of 0.6.1, as root from the installed package: an agent
was made, systemd started the agent's own unit, it was run and looked at, and
`remove --purge --yes` took it away and left nothing of it. Every release repeats this.

Not verified:

- The unit started by its timer.
- `remove` answered at a terminal, without `--yes`.
- `--shell` as root with the package installed.
- An agent whose model service has a key.
