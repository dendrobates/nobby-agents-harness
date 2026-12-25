# Where `nobby` reads an agent's unit file, and what it does with one a package installed

Status: design for [#85](https://github.com/dendrobates/nobby-agents-harness/issues/85),
2026-12-20. Implementation step 1 (reading) is built. Step 2 (a command that changes a
packaged unit copies it first) is built for `nobby paths add`, `nobby paths remove` and
`nobby user set`, and not for `nobby approvals` and `nobby telemetry`. Decision 1 is final. "A unit of the same name
elsewhere" is built ([#92](https://github.com/dendrobates/nobby-agents-harness/issues/92), decision 2).

"Agent unit" is `agent-NAME.service`. "Packaged unit" is an agent unit whose file is in no
directory `nobby` writes in: on an installed machine, a file in `/usr/lib/systemd/system`
that a Debian package installed, or in `/run/systemd/system`.

## Behavior through release 0.8.5

Every command read an agent unit from `/etc/systemd/system` only. Observed on a machine with
ten agent units that systemd had loaded, seven of them packaged: `nobby list`,
`nobby list --json`, `nobby user list` and `nobby-desktop` showed three agents;
`nobby show AGENT` and `nobby network show AGENT` for a packaged agent printed "there is no
agent". `nobby-telemetry-proxy.service` and `nobby services` already read three directories.

## Directories and their order

| Order | Directory | Who writes there |
|---|---|---|
| 1 | `/etc/systemd/system` | The administrator, and `nobby` |
| 2 | `/run/systemd/system` | Generators and transient units |
| 3 | `/usr/lib/systemd/system` | Packages |

- The unit file of an agent is the one in the first directory that has
  `agent-NAME.service`, which is the file systemd uses (`systemd.unit(5)`). One function,
  `unit_file.find()`, returns it; `unit_file.UNIT_DIRS` is the list.
- The agents of a machine are the names with a unit file in any of the three.
- Drop-ins of `agent-NAME.service.d` are read from all three, by file name, and of two with
  one name the file of the earlier directory, as systemd applies them.
- `nobby` writes a unit file and a drop-in in `/etc/systemd/system` only. No command writes,
  renames or deletes a file under `/usr/lib` or `/run`.

Not read: `/usr/local/lib/systemd/system`, `/etc/systemd/system.control`, the directories of
`systemd-analyze unit-paths` beyond these three, and the drop-ins of `agent-.service.d`, as
before.

## Commands that read (implementation step 1)

`nobby list`, `nobby show AGENT`, `nobby run AGENT`, `nobby exec AGENT`,
`nobby network show AGENT`, `nobby network list`, `nobby telemetry show AGENT`,
`nobby user list`, `nobby keys list`, `nobby check` and the four `--json` documents find a
packaged agent.

- `nobby show AGENT` prints one more line for a packaged agent: `unit`, the file, "which a
  package installed".
- `nobby show AGENT --json`: the section `agent` gains the key `unit_file`, the path of the
  file systemd uses. An added key; `schema` stays 1.
- "there is no agent" names the three directories.
- `nobby network limit`, `allow`, `deny`, `watch` and `open` write the drop-in
  `20-hosts.conf` in `/etc/systemd/system/agent-NAME.service.d` and the allowlist file. They
  change no unit file, so they apply to a packaged agent as to any other.

## Commands that change a unit file

`nobby remove`, `nobby user set`, `nobby paths add` and `remove`, `nobby approvals on` and
`off`, `nobby telemetry on` and `off`. `nobby new NAME` and `nobby adopt NAME` refuse a name
that a packaged unit has.

`nobby remove`, `nobby approvals on` and `off` and `nobby telemetry on` and `off`, for a
packaged agent, change nothing, print one sentence with the path of the unit and the command
that copies it, and exit with status 1. Through release 0.8.6.1 `nobby user set` and
`nobby paths` did the same.

    the unit of the agent "NAME" is /usr/lib/systemd/system/agent-NAME.service, which a package
    installed, and nobby changes no file there. Nothing was changed. To change this agent with
    nobby, copy its unit first: sudo cp /usr/lib/systemd/system/agent-NAME.service
    /etc/systemd/system/ && sudo systemctl daemon-reload

`nobby_harness/cli.py` makes this refusal for the first word after the verb. In
`nobby telemetry on --kind KIND NAME` that word is `--kind`, so `telemetry_cli.on()` and
`telemetry_cli.off()` test `unit_file.packaged()` themselves for the agent they are given.
In releases through 0.8.6 they did not, and `nobby telemetry on --kind KIND NAME` for a
packaged agent copied the plugin, enabled it, printed the grant as present and restarted the
agent with the plugin's directory writable to it. `paths_cli`, `user_set` and
`agent_cli._remove()` make the refusal themselves as well. `approve_cli.on()` and `off()` do
not: `nobby approvals on` and `off` take the agent as their only argument.

When `unit_file.add()` or `unit_file.remove()` returns `None` in `nobby telemetry on` or
`off`, the command prints the line to add or to take out, does not restart the agent, and
exits with status 1.

## The copy (implementation step 2)

`nobby paths add`, `nobby paths remove` and `nobby user set` change a packaged unit as
follows.

- The unit is read from the file systemd uses, `unit_file.source()`, and written to
  `/etc/systemd/system/agent-NAME.service`, `unit_file.path()`. For a packaged unit those are
  two files. The changed text is written under the name `agent-NAME.service.new` and renamed.
  So the copy and the change are one write: `/etc/systemd/system` never has the copy without
  the change. The copy has the mode of the package's file. Nothing under `/usr/lib` or `/run`
  is written.
- Before the question the command prints both paths:

      This agent's unit is /usr/lib/systemd/system/agent-NAME.service, which a package installed. nobby changes no file there.
      It copies the unit to /etc/systemd/system/agent-NAME.service and changes the copy. systemd then uses the copy,
      and an upgrade of the package no longer changes this agent's unit.

  "which a package installed" and "an upgrade of the package" are printed for a file under
  `/usr/lib` only. For a file under `/run/systemd/system` the sentences state the path and
  "a change to that file".
- Nothing is written before the yes. `--preview` writes nothing.
- `nobby paths add --preview --json` and `remove`: the section `unit` has `path`, the file
  that will be written, and `copy_of`, the packaged file or `null`. The section `effects` has
  `copy_unit` before `write_unit`, with the detail `FILE to FILE`. The effects are part of the
  plan hash, so `--expect` with the hash of a preview made before the copy existed is refused
  once the copy exists. Added keys; `schema` stays 1.
- When a later step fails and the command puts things back, it deletes the copy
  (`unit_file.put_back()` with `copy_of`), and systemd uses the package's file again after
  the reload that follows.
- `unit_file.replace()` compares the text the change was computed from with the file systemd
  uses at that moment. A package's file that changed since, or a unit written in
  `/etc/systemd/system` in the meantime, is refused, and nothing is written.
- `nobby user set` computes the group and, for an agent adopted in place, the lines for its
  mounts after the yes. With the user unchanged it cannot state before the question whether
  a line of the unit changes. It prints "The copy is made only when a line of the unit
  changes." and, at the end, whether the copy was made.
- After the copy the agent has its unit in `/etc/systemd/system` and a unit of its name in
  another directory. "A unit of the same name elsewhere" then applies: `nobby remove` is
  refused, `nobby check` has a note, and `nobby show` states which file is in effect, that a
  change to the other file does not change the agent, and how to return to it by hand:
  compare the two files, delete the file in `/etc/systemd/system`, run
  `systemctl daemon-reload`. No command does that ("Not enforced, and not implemented").

Not built: the copy for `nobby approvals on` and `off` and `nobby telemetry on` and `off`.
Those four ask no question, and decision 1 has the command state the copy before it asks for
a yes. Whether they ask one for a packaged unit is an unresolved design decision.

## A unit of the same name elsewhere

Three facts about an agent are separate, and none follows from another:

| Fact | How `nobby` reads it |
|---|---|
| Which unit file systemd uses | `unit_file.find()`: the first of the three directories that has `agent-NAME.service` |
| Whether that file is in the directory `nobby` writes in | `unit_file.packaged()` is `None` |
| Whether another directory has `agent-NAME.service` or `agent-NAME.timer` | `unit_file.others()` |

Through commit `bee1349`, `nobby remove NAME` asked the second question only. For an agent
with its unit in `/etc/systemd/system` and a unit of the same name in
`/usr/lib/systemd/system`, it deleted the first with its drop-ins, its list of hosts and its
mount units, and printed that the agent was removed. systemd then used the second, without
the limits the first and its drop-ins set.

- `nobby remove NAME` refuses when `unit_file.others()` finds a file. It changes nothing: the
  refusal precedes the stop, the revocation of tokens and every deletion. `--preview` and
  `--expect` get the same refusal, `error.code` `refused`. Exit status 1.
- For this one question every directory of systemd's search path is read, and not the three
  above: the lines of `systemd-analyze unit-paths`, or, when that command fails, the list
  `unit_file.SEARCH`, which is the "System Unit Search Path" of `systemd.unit(5)`. Two names
  of one directory are read once.
- The sentence states the paths. It states nothing about who wrote either file: the unit in
  `/etc/systemd/system` may be a copy of a package's unit, or an agent made before a package
  with a unit of that name was installed.

      the agent "NAME" has its unit in /etc/systemd/system, and a unit of the same name is at
      /usr/lib/systemd/system/agent-NAME.service. Removing the agent would leave that unit in
      effect, without the limits its own unit and drop-ins set. Nothing was removed. Remove
      that unit with what installed it, then run this command again. To find the package
      that owns it: dpkg-query -S /usr/lib/systemd/system/agent-NAME.service

  The last sentence is printed only for a file under `/usr/lib`. No command that deletes a
  file is printed.
- `nobby show NAME` prints a line `unit` with the file in effect and the others of its name.
  `nobby show NAME --json`: the section `agent` has `other_unit_files`, an array of paths,
  empty for most agents. `nobby check` has the part "agents' units", with a note for each
  such agent. A note does not change the exit status.

## Not enforced, and not implemented

- A copy in `/etc/systemd/system` replaces the package's unit for systemd. A later version
  of the package that changes its unit file has no effect while the copy exists. `nobby`
  does not merge the two.
- `nobby remove` of a packaged agent, in either step: the package owns the unit, and
  removing it is the package manager's.
- Changes written as drop-ins in place of a copy. The grants of an agent are options on the
  `ExecStart=` line, so a drop-in would restate the whole line.
- Detection of which package owns a file (`dpkg -S`). "Packaged" is decided by the
  directory.
- `nobby remove` is refused in three cases where the other unit would not run the agent
  unconfined, because `nobby` does not tell them apart: an agent made with `nobby` before a
  package with a unit of its name was installed; a unit another tool left under `/run`; and
  another unit that is masked. The owner removes the other unit and runs the command again.
- No command deletes only the unit in `/etc/systemd/system` and returns the agent to the
  other unit. `systemctl revert` does not know the agent's list of hosts or its mount units.
- No command masks a unit.
- The other commands that change a unit (`nobby paths`, `nobby user set`, `nobby approvals`,
  `nobby telemetry`) change the unit in `/etc/systemd/system` whether or not another of its
  name exists: the changed unit stays the one in effect.
- A unit of the same name in a directory `systemd-analyze unit-paths` does not print.

## Design decisions

2026-12-20, by the maintainer:

1. A command that changes the unit file of a packaged agent first copies the file to
   `/etc/systemd/system`, which is what `systemctl edit --full` does, and then changes the
   copy. It states that before it asks for a yes. `nobby show` and `nobby check` state that
   the copy overrides the package's unit. The alternatives were to refuse, which leaves a
   packaged agent unchangeable with `nobby`, and to write drop-ins only, which is a change
   to how every grant is written. The copy does not prevent drop-ins later.

2026-12-22, by the maintainer:

2. `nobby remove` refuses an agent that has a unit of its name in another directory of
   systemd's search path, because removing it would leave that unit in effect without the
   agent's limits ([#92](https://github.com/dendrobates/nobby-agents-harness/issues/92)). The rule is about what removal leaves, and not about who
   wrote either file. The alternatives were a command that returns the agent to the other
   unit, which loosens an agent and is not a removal; masking the other unit, which outlasts
   a reinstall of its package and which the owner did not ask for; and removing as before
   with a truthful message.

## Unresolved design decisions

1. `nobby approvals on` and `off` and `nobby telemetry on` and `off` ask no question. For a
   packaged unit, whether each asks one before it makes the copy, and takes `--yes`, or
   prints the sentences and makes the copy.

## Implementation steps

1. Reading. `unit_file.py`: `UNIT_DIRS`, `dirs()`, `find()`, `source()`, `packaged()`,
   `names()`, `dropins()`. The readers in `agent_state.py`, `users.py`, `agents/`,
   `hosts_cli.py`, `keys_cli.py`, `telemetry_cli.py`, `telemetry_read.py` and
   `agent_cli.py` use them. `cli.py` refuses the commands that change a unit file for a
   packaged agent. Built.
2. The copy before a change, the sentence before the yes, and the lines in `nobby show` and
   `nobby check` for a unit in `/etc/systemd/system` that overrides one in
   `/usr/lib/systemd/system`. Built for `nobby paths add`, `nobby paths remove` and
   `nobby user set` (`unit_file._write()`, `user_text()`, `put_back()`, `replace()`,
   `copy_said()`; `paths_cli.py`, `user_set.py`). Not built for `nobby approvals` and
   `nobby telemetry`.

## Test coverage

Covered by offline tests (`tests/test_unit_location.py`): a unit in each of three
directories and in two at once; the order; drop-ins of one name in two directories; the
names of a machine; `nobby list --json` and `nobby show AGENT --json` for a packaged agent;
the Unix user of a packaged agent and the agents that share it; `nobby remove`,
`nobby approvals` and `nobby telemetry`, which write nothing in any directory and exit with
status 1; `nobby new` and `nobby adopt` with the name of a packaged agent.

The copy, covered by offline tests (`tests/test_unit_location.py`, and the class `Packaged` of
`tests/test_paths_cli.py` and of `tests/test_user_set.py`; systemd is a mock, so that systemd
then uses the copy is not tested there): the copy's text and mode, and the package's file
unchanged; nothing written for an answer that is not yes and for a preview; the sentences
before the question, for a file under `/usr/lib` and for another; the preview document and
the plan hash; the copy deleted when the reload fails, with and without mounts; a package's
file that changed, and a unit written in the first directory, after the change was computed;
an agent in place, whose code directory and `HOME` are read from the package's file; the
user unchanged, for which no copy is made; the lines of `nobby show` and `nobby check`. 27
wrong changes to the code were made one at a time, and each failed a test.

Covered by offline tests (`tests/test_telemetry_cli.py`, with systemd and the agent's own
commands mocked): `nobby telemetry on` for a packaged agent with `--kind KIND` before the
name, after it and absent, and `nobby telemetry off`, each of which writes nothing, runs
nothing and exits with status 1; `on` and `off` when `unit_file.add()` or
`unit_file.remove()` returns `None`.

Also covered offline: `unit_file.others()` for a service, a timer alone, a masked unit and
one directory under two names; the directories from `systemd-analyze` and the list used
without it; the refusal of `nobby remove` with and without `--preview`, `--expect` and
`--json`, with no file changed and no process started; the lines of `nobby show`,
`nobby show --json` and `nobby check`.

Run on 2026-12-22 on Ubuntu 26.04 and Ubuntu 26.10, with a test build of 0.8.6
(`trials/desktop-operations.md`, "An agent whose unit a package installs"): a package made
with `dpkg-deb` that installs `agent-pk.service` in `/usr/lib/systemd/system`; the commands
that read; each refusal of a command that changes the unit file, after which the file's
SHA-256 was unchanged; `nobby network limit`, which writes a drop-in under `/etc`; and a
second package with a unit of the name of an adopted agent, for which `nobby check` has a
note and `nobby remove` is refused until the package is removed.

The copy, run on 2026-12-24 on Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd
261.3), in virtual machines, with a test build, the same on both. A package made with
`dpkg-deb` installed the units of two agents made with `nobby new` in
`/usr/lib/systemd/system`.

- Before any change: `nobby run` of the packaged agent exited 0, its start record was written,
  and its run span had `nobby.settings.kind` `started`. For a packaged agent that was
  running, `nobby show` printed "11 facts: loaded, started with and in force agree".
- `nobby paths add --preview` as a user who is not root printed both paths and wrote
  nothing; its document had `unit.copy_of` and the effects `copy_unit`, `write_unit`,
  `daemon_reload`. The answer `n` wrote nothing.
- `nobby paths add --yes` wrote the copy. The package's file had the same SHA-256 as before
  and `dpkg --verify` reported nothing. `systemctl show -p FragmentPath` was the copy, the
  copy differed from the package's file in the one line added, and systemd had the grant
  loaded. `nobby show` and `nobby check` printed the lines of "The copy". For the agent that
  was running, `nobby show` reported that the paths loaded differ from those it started
  with, and after a restart that 11 facts agree.
- The next `nobby paths remove` changed the copy and printed no sentence about a copy.
  `nobby remove` was refused. `nobby approvals on` for the other packaged agent was refused
  and wrote nothing.
- `nobby user set` with the same user printed that the copy is made only when a line
  changes, and made none. With the answer `n` it wrote nothing. With `--user nobody --yes`
  it wrote the copy, which differed in `User=` and `Group=` alone; systemd had `nobody`
  loaded, `nobby run` exited 0, and the run span had the owner `nobody`.
- Version 2 of the package, with another `Description=`, changed the package's file and not
  what systemd had loaded. After the copy was deleted by hand and systemd reloaded, systemd
  used the package's file, with version 2's `Description=` and the package's user.

Not tested on a machine: a step that fails after the copy is written, which deletes it
(offline only); an agent adopted in place whose unit a package installed; a unit under
`/run/systemd/system`; a package from a distribution's archive; a drop-in an administrator
wrote for a packaged agent.
