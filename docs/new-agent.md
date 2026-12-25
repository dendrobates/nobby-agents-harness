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
      user      _nobby-agent-my-agent    created for it; no other agent runs as it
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
| `--user USER` | Run the agent as a Unix user that exists. Default: create `_nobby-agent-NAME` |
| `--no-run` | Do not run the agent after creating it |

A name already in use is rejected, and nothing is changed. The command requires root,
because it writes system units.

## The agent's Unix user

The agent runs as a Unix user of its own, `_nobby-agent-NAME`, so the kernel keeps its files
and its processes from every other agent (`design/agent-identity.md`).

| Item | Value |
|---|---|
| Created by | `/etc/sysusers.d/_nobby-agent-NAME.conf` and `systemd-sysusers`. The file is the record that the harness created the user |
| Longest NAME | 18 characters. `systemd-sysusers` accepts a user name of 31. A longer NAME requires `--user` |
| State directory | `/var/lib/nobby-agents/NAME`, the unit's `User=` and `Group=`, mode 0750. The package's drop-in for every agent unit sets `StateDirectoryMode=0750` |
| Settings directory | `/etc/nobby-agents/NAME`, `root` and the unit's `Group=`, mode 0750 |

- `--user USER` runs the agent as a user that exists, found with `getpwnam()`, so a user from
  a directory service works. The harness never alters or removes that user.
- A user may run more than one agent. `nobby new` prints the other agents of the user before
  it writes: the kernel does not separate agents of one user from each other.
- A user of that name that the harness did not create is not taken over: the command is
  rejected, and `--user _nobby-agent-NAME` uses it.
- `nobby user list` prints every agent's user, who created it, and the agents that share one.
- A harness service identifies an agent by its systemd unit, not by this user.

On a machine upgraded from release 0.8.3 or earlier, `/var/lib/nobby-agents` is mode 0750,
which only `nobby-agents` passes. The first `nobby new` there removes all access for other
users from every entry directly under it, then sets it to 0751, and prints what it changed.
Agents made by the earlier release keep the user `nobby-agents` and are not changed.

### Change the user of an installed agent

    sudo nobby user set AGENT
    sudo nobby user set AGENT --user USER

Gives an installed agent the user `_nobby-agent-AGENT`, or USER. It lists what it changes and
prompts; `--yes` skips the prompt.

| Step | Change |
|---|---|
| 1 | Creates the user, or resolves USER |
| 2 | Stops the unit and its timer |
| 3 | Sets `/var/lib/nobby-agents` to 0751, as `nobby new` does on an upgraded machine |
| 4 | `/etc/nobby-agents/AGENT`: `root` and the new group, mode 0750 |
| 5 | A copy made by `nobby adopt --copy`: the new group, on each file the old group has |
| 6 | The approval requests directory and the requests in it: the new owner |
| 7 | A shared service the unit grants that has the `tmpfiles.d` line of release 0.8.3: the current line, applied. The service is not restarted |
| 8 | `User=` and `Group=` in the unit; `systemctl daemon-reload` |
| 9 | Starts what step 2 stopped. A run in progress of a scheduled agent is not restarted |

- The state directory is not changed by the command. systemd gives it to the new user,
  recursively, when the unit next starts.
- A path the unit grants with `--rw` outside the state directory is listed with its owner and
  not changed.
- A failure in steps 4 to 8 puts back the unit, the settings directory, the copy and the
  requests directory, and starts what was running. The created user, the mode of
  `/var/lib/nobby-agents` and a replaced `tmpfiles.d` line stay.
- When the unit does not start as the new user, it keeps that user and the command exits 1.
  `sudo nobby user set AGENT --user nobby-agents` sets the user of release 0.8.3 again.
- Refused, with nothing changed: a unit the harness did not write, for which it prints the
  two lines to set; a unit with a drop-in that sets `User=`; a command of `nobby run AGENT`
  that is still running.
- An agent adopted in place has no state directory. For it the command also writes the
  mount units that `nobby adopt` writes, between steps 2 and 4, and in step 8 the unit's
  `RequiresMountsFor=`, `BindPaths=`, `TemporaryFileSystem=` and `HOME` lines
  (`existing-agent.md`, "What `adopt` writes for an agent in place"). It counts the entries
  with another owner or group before it asks. Nothing in the agent's directories changes: a
  key proxy token and the Hermes Agent plugin's files stay where they are, with their owner.
  When a mount cannot be made, the mount units are removed and nothing else has changed.
  `sudo nobby user set AGENT --user OWNER`, with the owner of the directories, removes the
  mount units and those lines: the unit is then as release 0.8.3 wrote it.
- `nobby check` prints a user that runs more than one agent on a `note` line. The exit
  status does not count it.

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

Starts the agent's own unit, `agent-my-agent.service`, as its timer does, and prints its
output and exit status. The run has the unit's settings as systemd has them loaded. When the
agent is running, the command prints the lines of that run and its exit status. `sudo nobby
run my-agent -- COMMAND` runs another command in a transient unit with the unit's user,
sandbox and settings.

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

For a running agent `show` also compares three kinds of evidence, fact by fact: what systemd
has loaded for the unit, what the agent started with, and what the kernel has in force for
its processes (`design/agent-configuration.md`). The facts are the command, how it runs, the
user, no-new-privileges, the memory limit, the network, the paths, the namespaces, the names
of its variables and secrets, and its other settings.

    evidence   11 facts: loaded, started with and in force agree

A fact that differs is printed with both values and what it means: after `nobby paths add`
without a restart, the paths loaded differ from those the agent started with, and the last
line names the restart that applies them. `nobby list` prints one line for an agent with a
difference, and `nobby check` reports it. A user who is not root can compare fewer facts,
and the line says how many were not compared. Reading the network filter that is in force
needs `bpftool`, which the package recommends.

What is not evidence: the command line and the environment of the agent's own process, which
the agent can change.

## Enable the timer

    sudo systemctl enable --now agent-my-agent.timer

The timer is `OnCalendar=hourly`. Comments in the timer unit list other forms.

## Remove

    sudo nobby remove my-agent

Lists what it removes and prompts; `--yes` skips the prompt.

- Deletes the unit, the timer and the code. Keeps settings and state unless given `--purge`.
- Revokes the agent's key proxy tokens.
- Removes the agent's name from every section of `/etc/nobby-agents/services.conf` and its
  lines from `[standing]` of `/etc/nobby-agents/approvals.conf`. A section left with no agent
  is removed. Comments and the other lines of both files are unchanged.
- Restarts each shared service that has a socket of the agent. The list before the prompt
  names each one: a call of another agent that is in progress at that service is ended.
- Moves the agent's approval requests and decisions to
  `/var/lib/nobby-agents-harness/approvals-removed/NAME.YYYYMMDDTHHMMSSZ`, which no command
  and no service reads. `--purge` deletes them.

An agent made later with the same name is served by no shared service, decided by no rule and
answered from no decision of the removed one. `nobby new NAME` and `nobby adopt NAME` refuse
a name that one of these still names, and print the command that removes them:

    sudo nobby remove NAME

That command works for a name with no agent: it removes what a release through 0.8.6.1
left. `sudo nobby check` prints a note for each such name.

Each step is reported as done, failed or not attempted. When a step fails, the steps after
it are not attempted, the agent stays stopped with its unit, and `sudo nobby remove NAME`
again continues.

The code directory and the program have mode 0750 and the group of the agent's user: the
person who ran `sudo` edits them, and no other agent reads them. `nobby check` prints a note
for a directory of mode 0755 that a release through 0.8.6.1 created, with the two commands
that set it.

`remove` never deletes the agent's Unix user or its file in `/etc/sysusers.d`, with or
without `--purge`. `systemd-sysusers` gives a deleted UID to the next user it creates, and
that user then owns every file the deleted one left. Debian packages keep their system users
for the same reason. The user has no password and the shell `/usr/sbin/nologin`.

- `nobby user list` shows a user whose agent was removed, with `-` for its agents.
- A new agent of the same name gets the user again.
- To delete the user, first find the files it owns (`sudo find / -xdev -user USER`), then
  run `sudo userdel USER` and remove `/etc/sysusers.d/USER.conf`.

Purging the package removes the files the harness wrote in `/etc/sysusers.d` and deletes no
user.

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

Run in two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10 (`trials/agent-identity.md`):
`new` with a user of its own and with `--user`, `nobby user set` and `nobby user list`, and
agents that release 0.8.3 created, before and after an upgrade of the package and after
`nobby user set`.

Not tested: the unit started by its timer; `remove` answered at a terminal; `--shell` as
root from the package; an agent whose model service has an API key.
