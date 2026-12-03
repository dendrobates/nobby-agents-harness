# Putting the harness on an agent that already exists

Decided by the maintainer 2026-11-25. Built, in 0.7.0.

Someone has an agent that runs: a script, or a Python project with a virtual environment, in a
folder of their own, started by cron or by hand, with its own client for a model. `nobby-agent
adopt` gives it a unit: the sandbox, a timer, a model service its client finds, and a first run.
It changes nothing in the agent.

## What its owner types

    sudo nobby-agent adopt mailbot -- /home/someone/mailbot/.venv/bin/python /home/someone/mailbot/run.py

After `--` is the command that starts the agent today. It looks at nothing; it asks for facts:

    The folder its code is in [/home/someone/mailbot]:
    It can run as you (someone), with its code left where it is, or as the service user (nobby-agents),
    with its code copied to /usr/local/share/nobby-agents/mailbot. Code that has a Python virtual environment has to stay where it is.
    Run it as "you" or "copy" it [you]:
    Other folders or files it reads, with spaces between (empty for none):
    Folders or files it writes, with spaces between (empty for none): /home/someone/mailbot/state
    The model service it asks: hosted, local, or none [hosted]:
    How often its timer runs it, as systemd writes it [hourly]: Mon..Fri 08:00

Then it shows the whole unit it would write and asks `Write it? [y/N]`. On a yes it writes the
unit and a timer that is not enabled, tells systemd, and runs the agent once in its sandbox.

Each fact can be given as an option in place of its question: `--code`, `--in-place` or `--copy`,
`--ro`, `--rw`, `--model` or `--no-model`, `--every`. `--yes` writes without asking and takes,
for any fact not given, what pressing Enter would have. `--no-run` starts nothing.

Since 0.8.1 it asks one more fact: whether the agent's network is limited or open. Limited, the
agent reaches this machine and the hosts on a list of its own, which starts empty. Enter and
`--yes` take limited; `--limited` and `--open` give the fact as an option (`private-network.md`).

## The two ways it can run

- **As its owner, with its code left where it is.** The unit runs it as the person who ran the
  command. Its code folder is added back read-only, because the sandbox empties `/home`. It gets
  no state folder of the harness's; what it writes is what its owner said it writes. This is the
  way for code that cannot be moved, such as a Python virtual environment, whose paths are fixed
  when it is made.
- **As the service user, from a copy.** Its code folder is copied to
  `/usr/local/share/nobby-agents/NAME`, and the command and the grants are rewritten to the
  copy. The copy belongs to its owner, who can edit it; the service user's group can read it;
  no one else can, whatever the folder it came from allowed. It gets a state folder as a new
  agent does. The first folder is not touched.

Either way the sandbox applies, and so does everything `threat-model.md` says of it.

## What its own client needs

Nothing. The unit names the model service to the sandbox, which sets the variables the official
clients read, and grants the service's key (`model-access.md`). A key the agent kept in a file
or in its own environment is no longer needed for that service.

## When the first run fails

It often does, on a folder or file nobody thought to grant: inside the sandbox `/home`, `/srv`
and `/run` are empty but for what the unit adds back. `adopt` then says so, and how to go on:

    sudo nobby-agent see mailbot                 what it can reach
    add a line to ExecStart in its unit          --ro PATH or --rw PATH
    sudo systemctl daemon-reload && sudo nobby-agent run mailbot

## What it does not do

- It does not look into the agent's code to find what it needs. Its owner says.
- It does not move a secret the agent reads from its own files or environment, other than the
  key of a model service. Such a secret is granted like any private item, by a `LoadCredential`
  line, and the agent then reads it from the folder systemd gives it; or the file it is in is
  added back read-only.
- It does not carry over what the agent's environment held when cron or a shell started it. A
  variable it needs is an `Environment=` line in the unit.
- It does not take away what started the agent before. That cron line or unit is still there,
  and it says so.
- A command with a space or a quote inside one of its words is refused: put it in a small
  script.
- It replaces nothing: a name that is taken is refused.

`nobby-agent run`, `see` and `remove` work on an adopted agent as on a new one. `remove` takes
away the unit, the timer and a copy; code that was left where it is is not touched.

## Proven, and not

Proven by `tests/test_agent_cli.py`, with stand-ins for systemd, in folders the tests made: the
unit each way writes, that the first folder is not touched, the order of the grants, the
questions and that nothing is written without a yes, the model service and its key, the command
lines that are refused, and what is said when the first run fails.

Shown on one machine from a checkout, 2026-11-25, in folders made for the run and not as root:
an agent that makes its own request, with an address and a key taken from the usual variables,
and keeps a file between runs, was adopted in place. `systemd-analyze verify` accepted the unit
and the timer. The unit's own command, run by hand as the person the unit names, in the
installed sandbox, was answered by a model server on that machine through the model service the
unit names; the file it keeps was there on the second run; and of `/home` it saw only the way to
its own folder.

Shown on the same machine by the release of 0.7.0, as root from the installed package: an agent
under the home folder was adopted in place, ran as its owner, was started by systemd from its
own unit, and kept its file between the two runs; adopted as a copy, it ran as the service user
from the copy, and the copy belonged to its owner; both were removed, and the folder the agent
was in to begin with was not touched. Every release repeats this.

Not verified:

- An agent with a real Python virtual environment, and one whose client is an official one.
- `adopt` answered by questions at a terminal as root: the release gives it its facts as
  options.
- An adopted agent with a model service: the release adopts one that asks no model.
