# The command line: design

One command, `nobby`, for the person who owns the machine, and one, `nobby-agent`, for an
agent's own code (issue [#35](https://github.com/dendrobates/nobby-agents-harness/issues/35)). Decided by the maintainer 2026-12-06, for 0.8.2. Built in 0.8.2.

## Motivation

The harness had eight commands: `nobby-agent`, `nobby-hosts`, `nobby-keys`, `nobby-model`,
`nobby-approve`, `nobby-service`, `nobby-telemetry` and `nobby-run-agent`. An owner had to know
which of them held what they wanted. `NAME` meant an agent in one, a host in another, a service
in a third. `setup` did four different things. The command line is what an owner sees of the
harness, and it has to be one consistent interface.

## Users of each command

- The owner, at a terminal: `nobby`.
- An agent's own code, inside its sandbox: `nobby-agent`, a second, small command, so that an
  owner never reads past what is meant for a script.

## Interface rules

1. One word for one thing. The agent is `AGENT` and comes first. A host is `HOST`. A model
   service is `SERVICE`.
2. A verb means the same thing everywhere: `list` (many), `show` (one), `add`, `remove`, `on`,
   `off`, `check`.
3. A command is named for what the owner gets, not for how it is done.
4. A fact is given once. The kind of an agent is given at `adopt` and stored.
5. What Linux already has is not wrapped. Starting, stopping and logs are `systemctl` and
   `journalctl`; `nobby show AGENT` prints the commands for that agent.
6. Every command answers `--help`. `nobby help` lists everything, `nobby help GROUP` one group.
   `nobby --version` prints the version.
7. Exit status: 0 done, 1 not done, 2 the command line is invalid. A command that needs root
   reports that in one sentence.
8. A command that changes something reports what it changed. One that removes something asks
   for confirmation first, and `--yes` skips that for a script. A changing command that
   `nobby-desktop` runs also has `--preview`, which writes nothing and needs no root,
   `--expect SHA256`, which writes only what was previewed, and `--json`
   (`design/desktop-operations.md`).

## Design decisions

| Subject | Decision | Rationale |
|---|---|---|
| One command or eight | One, `nobby`. The old commands are removed, with no aliases, except for the one in the row on `nobby-telemetry` | One name to remember and one `help`. A feature adds a group, not a program. Nobody outside uses the harness yet, and an alias is one more name to explain |
| The agent's own command | `nobby-agent` | It reads as what it is: the harness's command for the agent, beside `nobby` for the owner. Until 0.8.2 the name was the owner's command |
| Whether a command that turns a feature on changes the agent's unit | Yes. `nobby approvals on AGENT` and `nobby telemetry on AGENT` write their grants into the unit's `ExecStart`, and `off` removes them. A unit the code does not recognise is left alone and the lines are printed | A command named `on` that leaves the feature off until a file is edited by hand is a surprise. The unit's `ExecStart` is the only place an agent's policy is stored |
| Whether `nobby-telemetry` keeps working | Yes, as a second name for `nobby-agent step` and `note`, and it is removed in 0.9. `nobby help` does not list it | It is called from inside agents' own code: the shell starter wrote it into every agent created with `--shell`. The other seven are typed by an owner, and removing them breaks nothing that runs |
| Where the version comes from | `nobby_harness.__version__`, which a test checks against the changelog's | The source states its own version, with nothing read from the packaging system at run time |
| Where an agent's kind is stored | In its unit, as the line `Environment=NOBBY_AGENT_KIND=KIND`, which `nobby adopt --kind` writes. For an agent adopted before, `--kind` on `nobby network limit` or `nobby keys grant` sets it once and writes the line | The unit is the only place an agent's facts are stored, and an owner who reads it sees the kind. No new file. Every command reads it through one function, so moving it later is small |
| `nobby list` and `--json` | `nobby list` is in 0.8.2. `--json` is in 0.8.5 for the four commands `nobby-desktop` reads, and in 0.8.6 for the changing commands it runs | A command line built around `AGENT` needs a way to list the agents. The shape of each output for a script is a design of its own (`design/desktop.md`, `design/desktop-operations.md`) |

## Command syntax

    nobby VERB AGENT ...           the agent itself
    nobby GROUP VERB [AGENT] ...   one feature

### Agents

| Command | What it does | Was |
|---|---|---|
| `nobby new AGENT [--shell] [--model SERVICE] [--no-run]` | Creates an agent that runs | `nobby-agent new NAME` |
| `nobby adopt AGENT [OPTIONS] [--preview \| --expect SHA256] [--json] -- COMMAND` | Puts an existing agent under the harness | `nobby-agent adopt NAME` |
| `nobby list` | Every agent: its kind, scheduled or a daemon, whether it is running, whether its network is limited, whether telemetry from inside it is on | none |
| `nobby show AGENT [--all]` | One agent: its state, what its sandbox allows it to reach, what is enabled for it, and the `systemctl` and `journalctl` commands for it | `nobby-agent see NAME` |
| `nobby run AGENT [-- COMMAND]` | Runs it now, as its unit does, or another command the same way | `nobby-agent run NAME`, `nobby-run-agent` |
| `nobby exec AGENT -- COMMAND` | Runs a command inside a running agent's sandbox | `nobby-agent in NAME` |
| `nobby remove AGENT [--purge] [--yes] [--preview \| --expect SHA256] [--json]` | Removes the agent, after confirmation. Refuses when another unit file of the same name is in systemd's search path (`design/unit-location.md`). Keeps a mount unit that does not stop, and then exits 1 (`design/agent-identity.md`) | `nobby-agent remove NAME` |

Options of `adopt` that change:

| Option | Was | Why |
|---|---|---|
| `--kind KIND` | `--as KIND` | It names what it is: the kind of agent (`hermes`, `openclaw`). Stored with the agent, and never given again |
| `--daemon` | `--long-running` in 0.8.3 to 0.8.4.1, `--stays-up` before | The standard term for a service that is started once and keeps running |
| `--network limited` or `--network open` | `--limited`, `--open` | One option for one question |
| `--keys SERVICE` | `--keys SERVICE --as KIND` | The kind is already known |
| `--cgroup NAME` | `--groups NAME` | It is a control group, not a Unix group |
| `--no-telemetry` | none | Declines the telemetry `adopt` offers for a kind that has it |

`--code`, `--in-place`, `--copy`, `--ro`, `--rw`, `--model`, `--no-model`, `--every`,
`--memory`, `--provider`, `--yes` and `--no-run` stay as they are.

### Paths

Added in 0.8.6 (`design/desktop-operations.md`).

| Command | What it does | Was |
|---|---|---|
| `nobby paths add AGENT [--ro PATH]... [--rw PATH]... [--yes] [--preview \| --expect SHA256] [--json]` | Lets the agent read or write a directory or a file: one line of `ExecStart=` for each, and the ID-mapped mount an agent adopted in place needs | A line added to `ExecStart=` by hand |
| `nobby paths remove AGENT PATH... [--yes] [--preview \| --expect SHA256] [--json]` | Takes such a path from the agent | A line removed by hand |

### Users

Added in 0.8.4 (`design/agent-identity.md`).

| Command | What it does | Was |
|---|---|---|
| `nobby user list` | Every agent's Unix user, and the agents that share one | none |
| `nobby user set AGENT [--user USER] [--yes]` | Gives an installed agent a user of its own, or the user named. Refuses an agent for which a drop-in sets `User=` or `Group=` | `User=` and `Group=` changed by hand |

### Network

| Command | What it does | Was |
|---|---|---|
| `nobby network limit AGENT [HOST...] [--dns]` | The agent reaches this machine and the hosts on its list. `--kind KIND` once, for an agent adopted before its kind was stored | `nobby-hosts limit AGENT [NAME...] [--resolver] [--as KIND]` |
| `nobby network open AGENT` | Removes the limit | `nobby-hosts open` |
| `nobby network allow AGENT HOST...` | Adds hosts to its list | `nobby-hosts allow` |
| `nobby network deny AGENT HOST...` | Removes hosts from its list | `nobby-hosts deny` |
| `nobby network watch AGENT [--hours N \| --stop]` | Allows every host for a time and logs each | `nobby-hosts watch` |
| `nobby network list` | Each limited agent | `nobby-hosts list` |
| `nobby network show AGENT` | One agent's list and the hosts it reached today | `nobby-hosts list AGENT` |

### Keys

| Command | What it does | Was |
|---|---|---|
| `nobby keys add SERVICE... [--cap N] [--port PORT]` | The key proxy holds the keys of these model services | `nobby-keys setup` |
| `nobby keys grant AGENT SERVICE [--show]` | Gives the agent a token in place of the key. For a kind the harness supports, it installs the token in the agent. Otherwise, and with `--show`, it prints the token once. `--kind KIND` once, for an agent adopted before its kind was stored | `nobby-keys give`, `nobby-keys token` |
| `nobby keys revoke AGENT` | Revokes the agent's tokens | `nobby-keys revoke` |
| `nobby keys list` | Each agent with a token, and its requests today | `nobby-keys list` |

### Model services

| Command | What it does | Was |
|---|---|---|
| `nobby model add` | Sets up a model service, interactively | `nobby-model setup` |
| `nobby model list [--no-check]` | Each service, and whether it responds | `nobby-model list` |
| `nobby model ask [SERVICE] [--model ID] [--input FILE] TEXT` | Asks a model and prints its answer | `nobby-model ask` |

### Telemetry

| Command | What it does | Was |
|---|---|---|
| `nobby telemetry on AGENT` | Turns on telemetry from inside an adopted agent of a kind that has it. For Hermes Agent: installs the plugin, mounts it read-only, enables it (`hermes-plugin.md`) | none |
| `nobby telemetry off AGENT` | Turns it off and removes what `on` installed | none |

### Approvals

| Command | What it does | Was |
|---|---|---|
| `nobby approvals list [--all]` | Pending requests | `nobby-approve list` |
| `nobby approvals show ID` | One request in full | `nobby-approve show` |
| `nobby approvals approve ID` | Approves it | `nobby-approve yes` |
| `nobby approvals deny ID [REASON]` | Denies it | `nobby-approve no` |
| `nobby approvals on AGENT` | Enables the agent to file requests: its directories, and the two grants in its unit | `nobby-approve setup AGENT`, and two lines added by hand |
| `nobby approvals off AGENT` | Removes the two grants | none |

### Shared services and notifications

| Command | What it does | Was |
|---|---|---|
| `nobby services list` | The declared shared services, whether each is running, and for which agents | `nobby-service list` |
| `nobby services add NAME` | Creates a service's user, socket directory and drop-in | `nobby-service setup NAME` |
| `nobby notify test [PRIORITY]` | Sends a labeled test to every channel | `notify.sh --test` |

### The whole machine

| Command | What it does | Was |
|---|---|---|
| `nobby check` | Checks the setup of every part. A part the owner never set up is reported as not set up, and is not counted as an error | `nobby-approve check`, `nobby-service check`, `notify.sh --check` |
| `nobby help [GROUP]` | Every command, or one group's | none |

## For an agent's own code: `nobby-agent`

What an agent's code calls from inside its sandbox.

| Command | What it does | Was |
|---|---|---|
| `nobby-agent step NAME [KEY=VALUE...] -- COMMAND` | Runs a command and records it | `nobby-telemetry step` |
| `nobby-agent note NAME [KEY=VALUE...]` | Records one point in time | `nobby-telemetry note` |
| `nobby-agent notify TITLE [MESSAGE] [PRIORITY]` | Sends the owner a notification | `notify.sh` |
| `nobby-agent ask [SERVICE] TEXT` | Asks a model | `nobby-model ask` |

Issue [#21](https://github.com/dendrobates/nobby-agents-harness/issues/21) adds to it: requesting an approval, and calling a shared service.

## Unchanged interfaces

The package's name, the library `nobby_harness`, the `NOBBY_*` variables, the paths under
`/etc/nobby-agents` and `/var/lib/nobby-agents`, the names of units (`agent-AGENT.service`,
`nobby-key-proxy.service`, `nobby-host-proxy.service`), and the helpers in
`/usr/libexec/nobby-agents-harness` that units call. An agent adopted before 0.8.2 keeps
running.

## Placement of later commands

| Later | Command |
|---|---|
| The agent store | `nobby store search`, `nobby store install AGENT` |
| A collector for telemetry ([#23](https://github.com/dendrobates/nobby-agents-harness/issues/23)) | `nobby telemetry setup` |
| Approvals for an adopted agent ([#34](https://github.com/dendrobates/nobby-agents-harness/issues/34)) | `nobby approvals ask AGENT TOOL...` |
| Another kind of agent | nothing new: `--kind` at `adopt` |
| Output for scripts | `--json` on every `list` and `show`. Release 0.8.5 adds it to `nobby list`, `nobby show AGENT`, `nobby network show AGENT` and `nobby telemetry show AGENT` (`design/desktop.md`). Release 0.8.6 adds it to `nobby adopt`, `nobby remove`, `nobby paths add` and `nobby paths remove` (`design/desktop-operations.md`); the others follow |
| Completion in the shell | a completion file the package installs |

## Order of work

1. `nobby` itself: `help`, `--version`, and every existing command moved under it with its
   behavior unchanged. The old commands are removed. Every test passes. Built.
2. The renamed options, and the kind stored with the agent. Built.
3. What is new: `list`, `check`, `telemetry on` and `off`, `approvals on` and `off`, `adopt`
   offering telemetry, `remove` removing the plugin, and `show` reporting what is enabled. Built.
4. The guides, the man pages, the README. Built. The man pages are `nobby(1)`, a page for
   each group named `nobby-GROUP(1)` as git names its pages, and `nobby-agent(1)`.

Each step stops for review, and each is demonstrated in the trial machine before the next.
