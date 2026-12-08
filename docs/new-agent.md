# Write your first agent

`nobby new` creates a working agent in one command. It is sandboxed, it records
telemetry, and it calls a model if you have one set up. You start from an agent that runs
and edit it.

## Create it

    sudo nobby new my-agent

    Created the agent "my-agent":
      code      /usr/local/share/nobby-agents/my-agent/agent.py    yours to edit, no sudo
      unit      /etc/systemd/system/agent-my-agent.service
      timer     /etc/systemd/system/agent-my-agent.timer    not enabled
      settings  /etc/nobby-agents/my-agent/
      state     /var/lib/nobby-agents/my-agent/    created when it first runs
      model     local    the service it calls

    Ran it once, in its sandbox:
    hello from my-agent
    the model answered: ready
    status 0, 5.6 seconds

Options:

- `--shell` creates a shell script instead of Python.
- `--model NAME` picks the model service. The default is the first one set up.
- `--no-run` creates the agent without running it.

If the name is already in use, the command stops and changes nothing.

## The code

    from nobby_harness import model, otel, paths

    STATE = paths.state('my-agent')       # the one directory the agent can write; it persists between runs
    SETTINGS = paths.etc('my-agent')      # settings the owner edits; read-only to the agent

    def main():
        print('hello from my-agent')
        if model.names():
            with otel.step('ask'):
                answer = model.ask('Reply with the single word: ready')
            print('the model answered:', answer.strip())
        otel.note('done')

- `model.ask(prompt)` calls the model service named in the unit and returns the reply.
- `otel.step(name)` records one span: how long the block took and whether it failed.
- `otel.note(text)` records one event.
- You own the file, so you edit it without sudo. The agent can read it and cannot change it.

## Edit and run

    sudo nobby run my-agent

This runs the agent now, with the same sandbox and settings as its unit, and prints its
output, exit status and run time.

## Give it access

The agent can read the system, read its settings directory and write its state directory. It
cannot see `/home` or anything else until you grant it. Grants are lines in the unit's
`ExecStart`, and the unit has a commented example of each:

    --ro PATH      a file or directory it can read
    --rw PATH      a file or directory it can write
    --tmp PATH     an empty writable directory, discarded when the run ends
    --model NAME   a model service it can call (see `nobby model list`)

A secret is a `LoadCredential=` line in the same unit. After an edit:

    sudo systemctl daemon-reload
    sudo nobby run my-agent

## Check what it can reach

    sudo nobby show my-agent

This first says what is on for the agent: its state, its network, telemetry and approvals,
and the commands for its log. It then runs a probe inside the agent's sandbox and lists
what the agent can read, write and connect to. Use it when a run fails on a missing file: the sandbox hides a path by making
it absent, so a denied path and a missing one look the same from inside. `--all` prints
every local listener and socket instead of a count.

## Schedule it

    sudo systemctl enable --now agent-my-agent.timer

The timer is hourly. Its comments show the other forms.

## Remove it

    sudo nobby remove my-agent

This lists what it will delete and asks first. It deletes the unit, the timer and the
code, and revokes the agent's key proxy tokens. It keeps settings and state unless you add
`--purge`. `--yes` skips the question.

## Defaults and limits

- **The network is open.** A new agent can reach any host until you run
  `sudo nobby network limit my-agent` (`private-network.md`).
- 512 MB of memory and 10 minutes per run. Both are lines in the unit.
- It creates system units, so it needs root.
- It does not package an agent for other people.
- For an agent that already exists, use `nobby adopt` (`existing-agent.md`).

## Add a starter

A starter is a directory with one file in `/usr/share/nobby-agents-harness/starters`. The
package ships `python` and `shell`. `@NAME@` in the file is replaced with the agent's name.

## Tested

- Offline tests: `tests/test_agent_cli.py` and `tests/test_run_agent.py`, with systemd
  stubbed.
- On a real machine, as root, from the installed package: `new`, `run`, `see`, and
  `remove --purge --yes`. Every release repeats this.

Not tested: the unit started by its timer, `remove` answered at a terminal, `--shell` as
root from the package, and an agent whose model service has a key.
