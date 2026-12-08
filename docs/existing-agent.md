# Adopt an existing agent

You have an agent that works: a script or a Python project, started by cron or by hand,
with its own model client. `nobby adopt` gives it a systemd unit: the sandbox, a
timer, a model service its client finds, and a first run. It changes nothing in the agent.

For a gateway or other agent that keeps running, see `long-running-agents.md`.

## Adopt it

    sudo nobby adopt mailbot -- /home/someone/mailbot/.venv/bin/python /home/someone/mailbot/run.py

After `--` is the command that starts the agent today. It must begin with a full path.
`adopt` does not inspect the agent. It asks:

    The directory its code is in [/home/someone/mailbot]:
    Run it as "you" or "copy" it [you]:
    Other directories or files it reads, with spaces between (empty for none):
    Directories or files it writes, with spaces between (empty for none): /home/someone/mailbot/state
    The model service it calls: hosted, local, or none [hosted]:
    Is it scheduled, to run and exit, or long-running? "scheduled" or "long-running" [scheduled]:
    Its network, "limited" or "open" [limited]:
    How often its timer runs it, as systemd writes it [hourly]: Mon..Fri 08:00

Then it shows the whole unit and asks `Write it? [y/N]`. On yes it writes the unit and a
timer that is not enabled, and runs the agent once in its sandbox.

Every question has an option:

| Option | Answers |
|---|---|
| `--code DIR` | The code directory |
| `--in-place`, `--copy` | Run as you, or as the service user from a copy |
| `--ro PATH`, `--rw PATH` | What it reads and writes. Repeat for more. |
| `--model SERVICE`, `--no-model` | The model service |
| `--network limited`, `--network open` | The network. Default limited (`private-network.md`). |
| `--every WHEN` | The schedule, as systemd writes it |
| `--kind KIND` | The kind of agent, for one the harness knows: `openclaw` or `hermes`. Stored in the unit. |
| `--yes` | Write without asking. Unanswered questions take their default. |
| `--no-run` | Do not run it after writing |

## In place, or from a copy

- **In place** runs the agent as you, with its code where it is. Use this for a Python
  virtual environment, which cannot be moved. Your home directory is empty and writable for
  the agent and is discarded when it stops. It sees only the directories you granted.
- **Copy** copies the code to `/usr/local/share/nobby-agents/NAME` and runs it as the
  service user. You own the copy and can edit it. The agent gets a state directory. The
  original is not touched.

## The model

The agent's client needs no change. The unit names the model service, and the sandbox sets
the variables the OpenAI and Anthropic clients already read (`model-access.md`). The key
the agent kept in its own files is no longer needed for that service.

With a limited network, a model service on another machine is added to the agent's host
list for you.

## When the first run fails

It usually fails on a file nobody granted. Inside the sandbox `/home`, `/srv` and `/run`
are empty except for what the unit grants.

    sudo nobby show mailbot               what is on for it, and what it can read, write and reach

Add a `--ro PATH` or `--rw PATH` line to `ExecStart` in the unit, then:

    sudo systemctl daemon-reload
    sudo nobby run mailbot

## Secrets and environment

- A secret the agent reads from a file: grant it with a `LoadCredential=` line in the
  unit, or grant the file read-only.
- An environment variable the agent had under cron or your shell: add an `Environment=`
  line to the unit. `adopt` does not carry your environment over.

## Schedule it, remove it

    sudo systemctl enable --now agent-mailbot.timer
    sudo nobby remove mailbot

`remove` deletes the unit, the timer and a copy. Code left in place is not touched.

## Limits

- The cron line or unit that started the agent before is still there. Remove it once the
  new unit works.
- A command argument that contains a space or a quote is refused. Put the command in a small script.
- A command under `/snap/bin` does not work (issue #18).
- A name already in use is refused, and nothing is changed.
- Limited is the default network. An agent that calls a hosted API with its own key gets
  no answer until that host is on its list: `sudo nobby network allow mailbot api.example.com`.

## Tested

- Offline tests: `tests/test_agent_cli.py`, with systemd stubbed.
- Every release, as root from the installed package: an agent adopted in place and as a
  copy, run by systemd, then removed with the original untouched.

Not tested: the questions typed at a terminal as root, a scheduled agent with a model
service, and an agent whose client is an official one.

The dated runs are in `trials/adopt.md`.
