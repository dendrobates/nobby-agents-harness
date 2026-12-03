# An agent that stays up

Decided by the maintainer 2026-11-26. Built, released in 0.8.0.

Some agents do not run and finish. They start, listen, and stay: OpenClaw's gateway and Hermes
Agent's gateway are two that many people run. `nobby-agent adopt` gives such an agent a unit
that keeps it running, in the same sandbox, and changes nothing in the agent.

## What its owner types

    sudo nobby-agent adopt openclaw --stays-up -- /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789

Without the option, `adopt` asks one more fact, before the timer question:

    Does it run and finish, or stay up? "finishes" or "stays" [finishes]: stays
    The most memory it may use [2G]:

For an agent that stays up it does not ask how often. Every other question is as it is in
`existing-agent.md`. It shows the unit, asks `Write it? [y/N]`, writes it, starts the agent,
waits a few seconds, and says whether it is still running.

`--stays-up` gives the first fact as an option and `--memory SIZE` the second. `--yes` takes
"finishes" when `--stays-up` is not given.

## What the unit holds

The unit of an agent that finishes is unchanged. The unit of one that stays differs in these
lines:

| Today | For an agent that stays | Why |
|---|---|---|
| `Type=oneshot` | `Type=exec` | systemd waits for a oneshot to exit |
| `TimeoutStartSec=600` | left out | a oneshot still running after ten minutes is killed |
| `MemoryMax=512M` | what its owner said, `2G` unless told | OpenClaw used about 1.5 GB at start |
| no restart | `Restart=always`, `RestartSec=5` | it is meant to be up. `on-failure` until 0.8.0: an agent that ends by itself to be started again then stayed down |
| a timer, not enabled | no timer; `WantedBy=multi-user.target`, not enabled | it starts with the machine once its owner enables it |
| | `Delegate=yes` | OpenClaw asks for it, to isolate what it runs; harmless to an agent that does not |
| | `TimeoutStopSec=90` | time to shut down before systemd kills it |
| `sandbox \` | `sandbox --stays-up \` | the clean stop, below |

## A clean stop

Today a stop kills the agent before it can shut down. The sandbox starts bubblewrap with
`--die-with-parent`; on a stop bubblewrap exits and the agent is killed with it. An agent that
keeps databases is then stopped uncleanly every time.

`sandbox --stays-up` leaves that one option out. systemd signals every process of the unit, the
agent shuts down, and systemd kills whatever is left after `TimeoutStopSec`. The option is off
by default, so a manual run and an agent on a timer behave as now.

## The other commands

- `nobby-agent run NAME` restarts it and follows its output until Ctrl-C. The agent keeps
  running.
- `nobby-agent see NAME` is unchanged.
- `nobby-agent remove NAME` stops it, disables it and removes the unit, as now.
- At the end `adopt` prints `sudo systemctl enable --now agent-NAME.service` in place of the
  timer line.

## What it does not do

- It does not record or limit the port the agent listens on. Every port on 127.0.0.1 is open to
  every agent, whether or not its network is limited (`private-network.md`); a port in the unit
  would grant and deny nothing.
- It does not take away the service the agent installed for itself. OpenClaw and Hermes Agent
  each write a user unit of their own; `adopt` says it is still there.
- It does not install Node, Python or the agent.
- `nobby-agent new` does not make an agent that stays up. That is a starter of its own, later.

## Proven, and not

Shown on 2026-11-26 in a trial, on Ubuntu 24.04, as an ordinary user, through a copy of
`libexec/sandbox` with its commands unchanged and with no systemd:

- OpenClaw 2026.11.10 ran with its code and Node read-only and its own folder under the home
  folder writable, listened, and answered a health check from outside the sandbox. With no
  grants it did not start.
- Hermes Agent 0.19.0 ran from a Python virtual environment left in place, with its own folder
  under the home folder writable, and could not see OpenClaw's folder, which belonged to the
  same user.
- Hermes Agent shut down uncleanly when the sandbox was signalled, alone or together with every
  other process. With `--die-with-parent` left out and every process signalled, it shut down
  cleanly, twice.

Proven by the tests, 2026-11-26. `tests/test_sandbox.py`, with real bubblewrap on Ubuntu 26.04:
without `--stays-up` a stop kills an agent before it has shut down, and with it the agent shuts
down and nothing is left running; every process is signalled at once, which imitates systemd
and is not a run under it. `tests/test_agent_cli.py`, with stand-ins for systemctl and
journalctl: the unit each kind of agent gets, that the unit of one that finishes is unchanged,
the two questions, the start and what is said after it, the options that are refused, and what
`run` and `remove` ask of systemd. `systemd-analyze verify`, systemd 259, accepted the unit.

When an agent that stays up is not running after its start, `adopt` stops it again, so that
systemd does not start it over and over while its owner reads why.

Shown under systemd on 2026-11-26, on one machine with Ubuntu 26.04 and systemd 259, as a user
unit from a checkout. The unit was the one `adopt` writes for an agent that stays up, made by
the same function, with the two lines a user unit cannot carry (`User=` and `Group=`) left out.
The agent was a stand-in that listens on a local port and takes one second to shut down. It
started, listened and answered. A stop took 1.05 seconds and the agent finished shutting down.
The same unit without `--stays-up` was stopped in 0.05 seconds and the agent did not finish;
systemd reported that stop as a success all the same, so nothing would have told its owner.
Killed, the agent was started again by systemd within eight seconds. The unit and everything
of the run were removed afterwards.

Shown by the release of 0.8.0 on 2026-11-27, on the same machine, as root from the installed
package: a stand-in agent that takes a second to shut down was adopted in place with
`--stays-up`. systemd started it as a system unit running as its owner, and it had no timer. A
stop let it shut down. Killed, it was started again by systemd. Removed, it was not running, and
the folder it was in was not touched. Every release repeats this (`packaging/release.sh`).

Shown with the two agents themselves on 2026-11-30, on the same machine, Ubuntu 26.04 and
systemd 259, with 0.8.0 installed from its package. OpenClaw 2026.11.11 and Hermes Agent 0.15.2
were each installed in a folder under a home folder, started by a short script that gives the
agent a home of its own, and adopted in place with `--stays-up` and no model service. Each ran
as a system unit, as its owner, and was still running 15 seconds after its start; OpenClaw
answered on its port. A stop took 0.4 seconds for OpenClaw, whose own log then said that its
shutdown completed cleanly and its database was closed, and 0.1 seconds for Hermes Agent, which
left its own mark of a clean shutdown. Killed, each was started again by systemd. Removed,
nothing of either was left running.

What that run found:

- The memory an owner is offered unless told, 2G, is too little for OpenClaw. It used 1,965 MB
  of 2,048 MB 15 seconds after its start, reached the limit, and was pushed into swap. The
  first trial's figure of 1.5 GB counted one process, not everything in the unit.
- `Delegate=yes` does not have the effect OpenClaw wants. It still says that its isolation of
  what it runs is unavailable, because it also asks for `DelegateSubgroup=gateway`. That line
  is OpenClaw's own and is not in the unit.
- Fifteen seconds after it was killed, OpenClaw was running again and not yet answering on its
  port. It was waiting, by a mark of its own, for the run before it to end, and it was removed
  before that wait was over. That it answers again afterwards is not shown.
- OpenClaw does not start when its home, or a folder above it, can be written by its group or
  by everyone, which is how a new folder is made on Ubuntu unless told otherwise. It says so,
  and says what to change.
- `nobby-agent see` printed the agent's code folder file by file, hundreds of lines for either
  agent, before anything else the agent can reach.

Not shown:

- A model call, a messaging channel, or a task carried out. No keys or accounts were used.
- OpenClaw answering on its port again after it is killed.

## An agent that manages itself (2026-11-30, after 0.8.0)

OpenClaw 2026.11.12 was installed by its own installer on a new Ubuntu 26.04 virtual machine,
set up by its own onboarding with a hosted model and its own service, and then adopted as it
was, with the command from its own unit. The same work was given to it before and after.

With 0.8.0: shell commands, a web fetch, writing and running a script, a scheduled job, a
restart after a kill and a clean stop worked. The person's key file, documents and home were
readable and writable before the adopt, and were not after it. Four things did not work, and
each is now a part of the harness:

| what failed | why | what the harness now has |
|---|---|---|
| its own commands, run from the person's shell (status, settings, installing an addition, restart) | they cannot verify an agent in another process namespace | `nobby-agent in NAME -- COMMAND` runs them inside the agent's sandbox |
| its isolation of what it runs | it reads its control group path and writes the unit's group folder; the sandbox gave it a group namespace and a read-only folder | `adopt --groups NAME`: `DelegateSubgroup=NAME` and `sandbox --groups` |
| its own restart | it ends without a failure and expects to be started again | `Restart=always` |
| its check of itself, and any tool that writes under the home folder | the home folder was empty and read-only | an empty home it may write, in memory (`sandbox --tmp`) |

Its browser needs a setting of OpenClaw's own, `browser.noSandbox true`: the browser's own
sandbox cannot start inside the harness's, which refuses a gain of privilege and a nested user
namespace. The browser then runs inside the harness's sandbox only. A page that takes over the
browser reaches what the agent reaches.

Shown in that machine with the changed sandbox and nobby-agent copied over the installed
0.8.0 ones: the adopt with `--groups gateway`; the five kinds of work, the browser among them;
OpenClaw's isolation reported active; status, settings, the list of models, the install of an
addition and its check of itself through `nobby-agent in`, as root and as the agent's user; its
own restart, back in 7 seconds; a kill, answering again in 14 seconds; a stop in 0.9 seconds
that stayed down; memory at most 2,653 MB of 4,096; and a new agent that runs and finishes,
unchanged.

Not shown: the built package (the two files were copied in); a messaging channel; an update of
OpenClaw by itself; an addition that runs, as opposed to one that installs; the browser with
its own sandbox on.

Hermes Agent 0.23.5 was then installed in the same machine by its own installer, given the
same hosted model with its own commands and its own service, and adopted as it was, with the
command from its own unit, its code folder read-only and the folder around it writable. Its
installer puts the code inside the folder it writes. The same five kinds of work were given to
it through its own API before and after: all five worked both times, its browser among them
with no setting changed, and the person's files were readable before and not after. Its
status, settings, list of additions and restart worked through `nobby-agent in`; its restart
came back in 4 seconds, a kill in 10, and a stop took 0.5 seconds and stayed down. Memory was
at most 598 MB of the 2 GB it gets unless told.

One fault of the harness was found with it: `adopt` listed the code folder before the folder
around it, the sandbox applies grants in order, and so the writable folder covered the
read-only one. The agent could write its own code. `adopt` now lists a folder before the
folders inside it; shown there again, with the code not writable and the same work done, and
with OpenClaw adopted again and its work done.

Not shown for Hermes Agent: a messaging channel, an update by itself, and its check of
itself without complaints (it misses a link in the home folder, which is empty for it).

## `nobby-agent in` and `nobby-agent remove`, run as root (2026-12-03, before 0.8.1)

In a virtual machine, from a built package of each change, each shown to go wrong on the build
before it.

- A stand-in agent that stays up wrote an `nsenter` of its own into its state folder and put
  that folder first on its `PATH`. On the build before, `sudo nobby-agent in` ran the agent's
  `nsenter` as root, outside the sandbox, and the command asked for never ran. On the build with
  the change the agent's `nsenter` did not run, and the command ran as the agent's user with the
  agent's environment. Run by the agent's user it worked too, and text handed to the command
  arrived.
- `nobby-agent in` worked on OpenClaw and on Hermes Agent while they ran, as root, and on Hermes
  Agent as the user it runs as. `nobby-hosts limit --as openclaw`, which runs OpenClaw's own
  commands the same way, set its two settings.
- Entering the namespaces by open files, as root now does, was tried for the agent's user and
  was not permitted. The agent's user enters by the number of the process, after the same checks.
- `nobby-agent remove` removed nothing when systemd did not stop the agent, and said so. For an
  agent that ignores the request to stop it waited the 90 seconds the unit gives and then removed
  it. On the build before, it said "Removed" in both cases with the process still running. The
  stop that fails was brought about by a program put first on root's PATH for that one command.
- `nobby-keys give`, which runs an agent's own commands the same way and hands it the token as
  text to read, gave OpenClaw and Hermes Agent each a new token while they ran.
