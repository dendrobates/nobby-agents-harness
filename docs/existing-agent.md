# Adopt a scheduled agent: `nobby adopt`

`nobby adopt NAME -- COMMAND` writes `agent-NAME.service` and `agent-NAME.timer` for an
agent that already runs from cron or a shell: a script or a Python project with its own
model client. The unit runs COMMAND in the sandbox with a model service set in its
environment. `adopt` does not modify the agent's code.

For a gateway or another agent that does not exit, see `daemon-agents.md`. Test
record: `trials/adopt.md`.

## Command

    sudo nobby adopt mailbot -- /home/someone/mailbot/.venv/bin/python /home/someone/mailbot/run.py

COMMAND is the command that starts the agent today. Its first word must be an absolute
path. `adopt` does not inspect the agent. It prompts:

    The directory its code is in [/home/someone/mailbot]:
    Other directories or files it reads, with spaces between (empty for none):
    Directories or files it writes, with spaces between (empty for none): /home/someone/mailbot/state
    The model service it calls: hosted, local, or none [hosted]:
    Is it scheduled, to run and exit, or a daemon, which keeps running? "scheduled" or "daemon" [scheduled]:
    Its network, "limited" or "open" [limited]:
    How often its timer runs it, as systemd writes it [hourly]: Mon..Fri 08:00

It then prints the unit and prompts `Write it? [y/N]`. On `y` it writes the unit and the
timer, leaves the timer disabled, and runs the agent once in its sandbox.

| Option | Prompt it answers |
|---|---|
| `--code DIR` | The code directory |
| `--copy` | Copy the code and run from the copy. No prompt: without it the code stays where it is. `--in-place` is accepted and selects that default |
| `--user USER` | A user that exists, in place of `_nobby-agent-NAME`. No prompt |
| `--ro PATH`, `--rw PATH` | Paths the agent reads, and paths it writes. Repeatable |
| `--model SERVICE`, `--no-model` | The model service |
| `--network limited`, `--network open` | Egress allowlist or none. Default `limited` (`private-network.md`) |
| `--every WHEN` | The timer's `OnCalendar=` value |
| `--kind KIND` | `openclaw` or `hermes`. Stored in the unit as `NOBBY_AGENT_KIND` |
| `--yes` | Write without the confirmation prompt. Unanswered prompts take their default |
| `--no-run` | Do not run the agent after writing |

## In place, or from a copy

The agent runs as a Unix user of its own, `_nobby-agent-NAME`, which `adopt` creates, or as
the user given with `--user USER`. Its settings directory `/etc/nobby-agents/NAME` is `root`
and the agent's group, mode 0750.

| | In place (default) | `--copy` |
|---|---|---|
| Code | Where it is, with its owner | Copied to `/usr/local/share/nobby-agents/NAME`, owned by the invoking user, in the agent's group |
| Home directory in the sandbox | That of the owner of the code, empty and writable; discarded when the unit stops | Not applicable |
| State | Paths granted with `--rw`, where they are | A state directory created for the agent |
| Original code | Used | Not modified |

Leave a Python virtual environment in place: it cannot be relocated. In both modes the agent
reads only the paths the unit grants.

### What `adopt` writes for an agent in place

The code directory and each granted path stay owned by their owner. For each one the agent's
user cannot use, `adopt` writes a systemd mount unit and binds its mount over the path inside
the agent's unit (`design/agent-identity.md`, "An agent adopted in place").

| File or line | Content |
|---|---|
| `/etc/systemd/system/run-nobby\x2dagents\x2dharness-idmap-NAME-N.mount` | A bind mount of the path at `/run/nobby-agents-harness/idmap/NAME/N`, with `nosuid,nodev` and `X-mount.idmap=`: the path's owner and group are mapped to the agent's user and group |
| `RequiresMountsFor=` in the agent's unit | systemd starts those mounts before the agent, at boot too |
| `BindPaths=` | Each mount, over the path it maps |
| `TemporaryFileSystem=` | An empty directory over the first directory above a mapped path that the agent's user cannot enter, such as a home directory of mode 0750 |
| `Environment=HOME=` | The home directory of the owner of the code |

- On disk no owner, group or ACL changes. A file the agent creates there is its owner's.
- A path is mapped when its owner is neither `root` nor the agent's user and the agent's user
  cannot read it, for `--ro`, or write it, for `--rw`. A path inside a mapped directory gets
  no mount of its own. A file is mapped as a directory is.
- One owner and one group are mapped for each mount. Through the mount the agent cannot
  change an entry that has another owner or group, and it reads one that another user owns
  only where every user can. `adopt` counts those entries and prints the first of them before
  the confirmation prompt. `chgrp` or `chown` on them, by their owner, removes the limit.
- A path that `root` owns is not mapped, and `--rw` for one is refused. The group `root` is
  not mapped: the owner's primary group is.
- `/run/nobby-agents-harness/idmap` is mode 0700 and `root`'s. Outside the agent's unit no
  other user reaches a mount.
- `adopt` starts the mount units and reads each mount back. On a filesystem that does not
  support an ID-mapped mount it removes the mount units, writes no unit for the agent, and
  names the alternatives: `--copy`, and `--user OWNER`.
- `--user OWNER`, with the owner of the directories, runs the agent as that user with no
  mount, as release 0.8.3 did. The kernel then does not separate the agent from that user.
- `sudo nobby run NAME -- COMMAND` starts the mounts for its transient unit.
- `sudo nobby run NAME`, with or without `-- COMMAND`, when a mount unit does not start:
  the command is not run, `libexec/run-agent` prints `nobby run: agent-NAME.service was not
  started`, the `RequiresMountsFor=` line and what `systemd-run` printed, and the exit status
  is 1. `systemd-run` with `--wait` exits 0 in that case, which `nobby run` reported as
  `status 0` in releases through 0.8.6 (systemd 259 and 261).
- A mount unit is removed only when its mount has stopped. `nobby remove` with a mount that
  does not stop, because a process has a file open there, removes the rest of the agent,
  keeps that mount unit, names it and exits with status 1; `sudo nobby remove NAME` again
  removes it once the mount stops.
- `nobby remove` stops the agent, stops and removes its mount units, and leaves the
  directories as they are.

The user is created after the confirmation prompt and before anything else is written. A NAME
longer than 18 characters is refused before the first prompt unless `--user USER` is given,
as is a user `_nobby-agent-NAME` that exists and that the harness did not create.

An agent adopted in place by release 0.8.3 or earlier runs as the person who adopted it and is
not changed by an upgrade. `sudo nobby user set NAME` gives it a user of its own and the mounts
described here; `sudo nobby user set NAME --user OWNER` sets it back (`new-agent.md`, "Change
the user of an installed agent").

## Model service

The unit names the model service. `libexec/sandbox` sets the environment variables that the
OpenAI and Anthropic clients read (`model-access.md`), so the agent's client needs no
change. The API key in the agent's own files is no longer used for that service.

With `--network limited`, `adopt` adds a model service on another host to the agent's
egress allowlist.

## When the first run fails

The usual cause is a path the unit does not grant. In the sandbox, `/home`, `/srv` and
`/run` are empty except for granted paths.

    sudo nobby show mailbot

`show` prints the agent's state and the paths, sockets and hosts its sandbox allows. Grant
the path, `--ro` for one the agent reads and `--rw` for one it writes, then run it again:

    sudo nobby paths add mailbot --ro /home/someone/mailbot/templates
    sudo nobby run mailbot

## Change the paths of an installed agent

    sudo nobby paths add NAME [--ro PATH]... [--rw PATH]...
    sudo nobby paths remove NAME PATH...

Each prints what it will change and prompts `Change it? [y/N]`; `--yes` skips the prompt.

| Case | Behavior |
|---|---|
| `add` of a path the unit has with the same option | Nothing is changed, exit status 0 |
| `add --rw` of a path the unit has with `--ro` | The line is set to `--rw` |
| `add --ro` of a path the unit has with `--rw` | Nothing is changed |
| `add` of a directory that contains a granted path | The directory's line is written before the path's, the order `libexec/sandbox` applies them in |
| `add` of a path with `%`, `$`, a backslash, `"`, `'`, whitespace or a control character in its name | Refused, with the character and the path, exit status 1. systemd interprets these in `ExecStart=`. `--preview` refuses it too |
| `add` of a path with `:` in its name that needs an ID-mapped mount | Refused, exit status 1: `BindPaths=` separates its source from its destination with `:`. A path with `:` that needs no mount is added |
| `remove` of the settings directory, the state directory or the code directory | Refused: the agent runs from them. `nobby remove NAME` removes the agent |
| `remove` of a path `nobby approvals on` or `nobby telemetry on` granted | Refused, with the command that removes it |
| `remove` of a path the unit does not grant | Nothing is changed, exit status 0 |
| A unit that does not have the form the harness writes | Not changed. The line to add or take out is printed, exit status 1 |
| An agent whose unit a package installed | The changed unit is written to `/etc/systemd/system` as a copy, and the package's file is not changed. Both paths are printed before the question. systemd then uses the copy, and an upgrade of the package no longer changes the agent's unit |

- A running agent keeps the paths it started with. Neither command restarts it:
  `sudo systemctl restart agent-NAME.service`.
- For an agent adopted in place, a path of another user that the agent's user cannot use
  gets an ID-mapped mount, as at `adopt`. When a change alters which paths need a mount, the
  command stops the agent and its timer, writes the agent's mount units again, sets the
  unit's `RequiresMountsFor=`, `BindPaths=` and `TemporaryFileSystem=` lines, and starts what
  was running. When a mount cannot be made, the earlier mount units and the unit are put
  back, and what was running is started.
- For an agent that runs from a copy, no mount is made. The command tests each added path
  with `access(2)` in a process that has the agent's UID, GID and supplementary groups, so
  that its groups and ACLs count:

  | The agent's user | Behavior |
  |---|---|
  | Cannot reach the path: a directory above it is not searchable by that user | Refused, exit status 1, nothing written. `bwrap` cannot bind such a path and the agent would not start. The command names the directory and prints `setfacl` commands that give the user access |
  | Reaches the path and cannot read it, or cannot write it with `--rw` | Stated before the prompt. The path is added, and the agent gets "Permission denied" there |
- `add --rw` of a path `root` owns is refused for an agent adopted in place.

### Preview a change, then apply that change

`nobby adopt`, `nobby paths add`, `nobby paths remove` and `nobby remove` take three more
options. `nobby-desktop` is their intended caller (`design/desktop-operations.md`).

| Option | Behavior |
|---|---|
| `--preview` | Computes the change and prints what the command prints before its prompt. Writes nothing, starts and stops nothing, requires no root. `adopt --preview` asks nothing: a value not given takes its default |
| `--yes --expect SHA256` | Computes the change again and applies it only when the SHA-256 of the whole plan is SHA256, the value `sha256` of the preview document: the unit and timer text, the mounts, the network policy with its hosts, and each effect in order (`design/desktop-operations.md`, "The plan hash"). The same options are given as at the preview. Otherwise nothing is written, exit status 1, `error.code` `preview_changed` |
| `--json` | With `--preview` or `--yes`: one JSON document on standard output in place of the text. Without either: exit status 2 |

- For `adopt` the three options go before the `--`.
- With `--json`, what the agent prints in its first run goes to standard error.
- `adopt --preview` without root refuses a command with an argument under a directory closed
  to that user: it cannot tell where the code is.
- A preview without root cannot examine a path under a directory closed to that user: it is
  refused with exit status 1, and names the path.
- `nobby remove NAME --preview` without root does not read the key proxy's tokens. It prints
  that their number is not readable without root. The result of the apply states the number
  revoked.

## Secrets and environment variables

- A secret the agent reads from a file: add `LoadCredential=` to the unit, or grant the file
  with `--ro`.
- An environment variable the agent had under cron or a shell: add `Environment=` to the
  unit. `adopt` copies no environment.

## Enable the timer; remove the agent

    sudo systemctl enable --now agent-mailbot.timer
    sudo nobby remove mailbot

`remove` deletes the unit, the timer and the copy made by `--copy`. Code adopted in place is
not deleted. `--purge` also deletes the settings and the state. The agent's Unix user is
never deleted (`new-agent.md`, "Remove").

`remove` also ends what names the agent outside its unit: its name in `services.conf`, its
lines of `[standing]`, its socket at each shared service and its approval records
(`new-agent.md`, "Remove").

`remove` is refused, and changes nothing, when a unit of the agent's name is in another
directory systemd reads, such as `/usr/lib/systemd/system`: that unit would be in effect
once the agent's own is deleted, without the agent's limits. The sentence names the file.
Remove it with what installed it, then run `nobby remove` again
(`design/unit-location.md`, "A unit of the same name elsewhere").

## Not implemented

- Removal of the cron entry or unit that started the agent before. Remove it after the new
  unit works.
- A COMMAND argument that contains a space or a quote. `adopt` rejects it. Put the command
  in a script.
- A path for `--code`, `--ro` or `--rw` with `%`, `$`, a backslash, `"`, `'`, whitespace or a
  control character in its name, and a path with `:` in its name that needs an ID-mapped
  mount. `adopt` rejects it, at `--preview` too, names the character and the path, and
  writes nothing. A unit that an earlier release wrote with such a path is not changed.
- A COMMAND under `/snap/bin`
  ([#18](https://github.com/dendrobates/nobby-agents-harness/issues/18)).
- Reuse of an existing name. `adopt` rejects it and changes nothing.

With the default `--network limited`, an agent that calls a hosted API with its own key
gets no response until the host is on its allowlist:
`sudo nobby network allow mailbot api.example.com`.

## Test coverage

- Offline: `tests/test_agent_cli.py`, with systemd mocked.
- At every release, as root, from the installed package: one agent adopted with
  `--in-place` and one with `--copy`, each started by systemd, then removed, with the
  original code unchanged.

Run in two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10 (`trials/agent-identity.md`):
`adopt` in place with ID-mapped mounts and with `--copy`, each as a user of its own, and
`nobby user set` for an agent that release 0.8.3 adopted in place.

Not tested: the prompts answered at a terminal as root; a scheduled agent with a model
service; an agent that uses an official OpenAI or Anthropic client; a home directory on a
filesystem of its own or on a network filesystem.
