# Create an agent: `nobby new`

`nobby new NAME` creates a scheduled agent from a starter: its code, `agent-NAME.service`
and `agent-NAME.timer`. It then runs the agent once in its sandbox. The agent sends
telemetry, and calls a model when a model service exists.

For an agent that already exists, use `nobby adopt` (`existing-agent.md`).

## Command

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

| Option | Effect |
|---|---|
| `--shell` | Use the `shell` starter. Default: `python` |
| `--model NAME` | The model service. Default: the first one configured |
| `--no-run` | Do not run the agent after creating it |

A name already in use is rejected, and nothing is changed. The command requires root,
because it writes system units.

## The `python` starter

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

| Call | Behavior |
|---|---|
| `model.ask(prompt)` | Calls the model service named in the unit. Returns the completion |
| `otel.step(name)` | Sends one span for the block: duration and status |
| `otel.note(name)` | Sends one zero-duration span |

The file is owned by the invoking user. The agent can read it and cannot write it.

## Run

    sudo nobby run my-agent

Runs the agent with the sandbox and settings of its unit. Prints its output, exit status and
duration.

## Grants

By default the agent can read the system directories and its settings directory, and write
its state directory. `/home` is empty in the sandbox. Each grant is an argument of
`libexec/sandbox` in the unit's `ExecStart=`. The unit has a commented example of each:

| Argument | Grant |
|---|---|
| `--ro PATH` | Read a file or directory |
| `--rw PATH` | Write a file or directory |
| `--tmp PATH` | An empty writable directory, discarded when the run ends |
| `--model NAME` | Call a model service (`nobby model list`) |

A secret is a `LoadCredential=` line in the unit. After an edit:

    sudo systemctl daemon-reload
    sudo nobby run my-agent

## Inspect the sandbox: `nobby show`

    sudo nobby show my-agent

Prints the agent's unit state, egress allowlist, telemetry and approvals state, and the
`journalctl` commands for its log. It then runs `sandbox-probe` in the agent's sandbox and
prints the paths the agent can read and write and the sockets and listeners it can connect
to. `--all` prints every local listener and socket instead of a count.

A path the sandbox hides is absent inside it, so a hidden path and a nonexistent path give
the same error to the agent. `show` distinguishes them.

## Enable the timer

    sudo systemctl enable --now agent-my-agent.timer

The timer is `OnCalendar=hourly`. Comments in the timer unit list other forms.

## Remove

    sudo nobby remove my-agent

Lists what it deletes and prompts. Deletes the unit, the timer and the code, and revokes the
agent's key proxy tokens. Keeps settings and state unless given `--purge`. `--yes` skips the
prompt.

## Defaults

| Setting | Default |
|---|---|
| Egress allowlist | None. The agent can connect to any host until `sudo nobby network limit my-agent` (`private-network.md`) |
| Memory limit | 512 MB, a line in the unit |
| Run time limit | 10 minutes, a line in the unit |

Not implemented: packaging an agent for distribution to other hosts.

## Add a starter

A starter is a directory with one file, under
`/usr/share/nobby-agents-harness/starters`. The package ships `python` and `shell`. `@NAME@`
in the file is replaced with the agent's name.

## Test coverage

- Offline: `tests/test_agent_cli.py` and `tests/test_run_agent.py`, with systemd mocked.
- At every release, on a physical machine, as root, from the installed package: `new`,
  `run`, `show` and `remove --purge --yes`.

Not tested: the unit started by its timer; `remove` answered at a terminal; `--shell` as
root from the package; an agent whose model service has an API key.
