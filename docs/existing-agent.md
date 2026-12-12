# Adopt a scheduled agent: `nobby adopt`

`nobby adopt NAME -- COMMAND` writes `agent-NAME.service` and `agent-NAME.timer` for an
agent that already runs from cron or a shell: a script or a Python project with its own
model client. The unit runs COMMAND in the sandbox with a model service set in its
environment. `adopt` does not modify the agent's code.

For a gateway or another agent that does not exit, see `long-running-agents.md`. Test
record: `trials/adopt.md`.

## Command

    sudo nobby adopt mailbot -- /home/someone/mailbot/.venv/bin/python /home/someone/mailbot/run.py

COMMAND is the command that starts the agent today. Its first word must be an absolute
path. `adopt` does not inspect the agent. It prompts:

    The directory its code is in [/home/someone/mailbot]:
    Run it as "you" or "copy" it [you]:
    Other directories or files it reads, with spaces between (empty for none):
    Directories or files it writes, with spaces between (empty for none): /home/someone/mailbot/state
    The model service it calls: hosted, local, or none [hosted]:
    Is it scheduled, to run and exit, or long-running? "scheduled" or "long-running" [scheduled]:
    Its network, "limited" or "open" [limited]:
    How often its timer runs it, as systemd writes it [hourly]: Mon..Fri 08:00

It then prints the unit and prompts `Write it? [y/N]`. On `y` it writes the unit and the
timer, leaves the timer disabled, and runs the agent once in its sandbox.

| Option | Prompt it answers |
|---|---|
| `--code DIR` | The code directory |
| `--in-place`, `--copy` | Run in place, or from a copy |
| `--user USER` | With `--copy`: a user that exists, in place of `_nobby-agent-NAME` |
| `--ro PATH`, `--rw PATH` | Paths the agent reads, and paths it writes. Repeatable |
| `--model SERVICE`, `--no-model` | The model service |
| `--network limited`, `--network open` | Egress allowlist or none. Default `limited` (`private-network.md`) |
| `--every WHEN` | The timer's `OnCalendar=` value |
| `--kind KIND` | `openclaw` or `hermes`. Stored in the unit as `NOBBY_AGENT_KIND` |
| `--yes` | Write without the confirmation prompt. Unanswered prompts take their default |
| `--no-run` | Do not run the agent after writing |

## In place, or from a copy

| | `--in-place` | `--copy` |
|---|---|---|
| Unix user | The invoking user | `_nobby-agent-NAME`, which `adopt` creates, or the user given with `--user USER` |
| Settings directory `/etc/nobby-agents/NAME` | Mode 0755 | `root` and the agent's group, mode 0750 |
| Code | Where it is | Copied to `/usr/local/share/nobby-agents/NAME`, owned by the invoking user |
| Home directory in the sandbox | Empty and writable; discarded when the unit stops | Not applicable |
| State | Paths granted with `--rw` | A state directory created for the agent |
| Original code | Used | Not modified |

Use `--in-place` for a Python virtual environment, which cannot be relocated. In both modes
the agent reads only the paths the unit grants.

`adopt --copy` creates the user after the confirmation prompt and before it writes anything
else. A NAME longer than 18 characters is refused before the first prompt unless `--user USER`
is given, as is a user `_nobby-agent-NAME` that exists and that the harness did not create.
With `--in-place`, `--user` is refused.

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

Not tested: the prompts answered at a terminal as root; a scheduled agent with a model
service; an agent that uses an official OpenAI or Anthropic client.
