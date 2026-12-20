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

`show` prints the agent's state and the paths, sockets and hosts its sandbox allows. Add
`--ro PATH` or `--rw PATH` to `ExecStart=` in the unit, then:

    sudo systemctl daemon-reload
    sudo nobby run mailbot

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

## Not implemented

- Removal of the cron entry or unit that started the agent before. Remove it after the new
  unit works.
- A COMMAND argument that contains a space or a quote. `adopt` rejects it. Put the command
  in a script.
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
