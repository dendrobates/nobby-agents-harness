# Where `nobby` reads an agent's unit file, and what it does with one a package installed

Status: design for [#85](https://github.com/dendrobates/nobby-agents-harness/issues/85),
2026-12-20. Implementation step 1 (reading) is built. Step 2 (a command that changes a
packaged unit copies it first) is not built. Decision 1 is final.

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

`nobby remove`, `nobby user set`, `nobby approvals on` and `off`, `nobby telemetry on` and
`off`. `nobby new NAME` and `nobby adopt NAME` refuse a name that a packaged unit has.

In implementation step 1 each of them, for a packaged agent, changes nothing, prints one
sentence with the path of the unit and the command that copies it, and exits with status 1:

    the unit of the agent "NAME" is /usr/lib/systemd/system/agent-NAME.service, which a package
    installed, and nobby changes no file there. Nothing was changed. To change this agent with
    nobby, copy its unit first: sudo cp /usr/lib/systemd/system/agent-NAME.service
    /etc/systemd/system/ && sudo systemctl daemon-reload

In implementation step 2 (decision 1) the command makes that copy itself.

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

## Design decisions

2026-12-20, by the maintainer:

1. A command that changes the unit file of a packaged agent first copies the file to
   `/etc/systemd/system`, which is what `systemctl edit --full` does, and then changes the
   copy. It states that before it asks for a yes. `nobby show` and `nobby check` state that
   the copy overrides the package's unit. The alternatives were to refuse, which leaves a
   packaged agent unchangeable with `nobby`, and to write drop-ins only, which is a change
   to how every grant is written. The copy does not prevent drop-ins later.

## Implementation steps

1. Reading. `unit_file.py`: `UNIT_DIRS`, `dirs()`, `find()`, `source()`, `packaged()`,
   `names()`, `dropins()`. The readers in `agent_state.py`, `users.py`, `agents/`,
   `hosts_cli.py`, `keys_cli.py`, `telemetry_cli.py`, `telemetry_read.py` and
   `agent_cli.py` use them. `cli.py` refuses the commands that change a unit file for a
   packaged agent. Built.
2. The copy before a change, the sentence before the yes, and the lines in `nobby show` and
   `nobby check` for a unit in `/etc/systemd/system` that overrides one in
   `/usr/lib/systemd/system`. Not built.

## Test coverage

Covered by offline tests (`tests/test_unit_location.py`): a unit in each of three
directories and in two at once; the order; drop-ins of one name in two directories; the
names of a machine; `nobby list --json` and `nobby show AGENT --json` for a packaged agent;
the Unix user of a packaged agent and the agents that share it; each command that changes
a unit file, which writes nothing in any directory and exits with status 1; `nobby new` and
`nobby adopt` with the name of a packaged agent.

Not tested: any command on a machine with a packaged agent. Implementation step 1 has offline
tests only, and there is no test record.
