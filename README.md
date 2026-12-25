# Nobby

Nobby is an open source harness for running unattended AI agents as systemd services on Linux.
An agent here is any program that calls a model and acts on the result with no person watching:
a scheduled job, or a daemon such as the gateway of OpenClaw or of Hermes Agent.

Its goal is to make an agent as straightforward to install, operate and inspect as any other
service on the machine, and to treat it as what it is: an untrusted one. A model chooses the
agent's actions at run time, and the model's input includes text the owner did not write.

## Features

- **Runs an agent as a systemd service.** For an agent that already exists,
  `nobby adopt NAME -- COMMAND` writes `agent-NAME.service`, whose `ExecStart=` runs the command
  that already starts it. The agent's code is not changed and it does not require an SDK, so it
  can be written in any language. For a new agent, `nobby new NAME` creates the code from a
  starter, the unit and a timer, and runs it once. Two kinds are supported: a scheduled agent,
  which a timer starts and which exits, and a daemon agent, which systemd keeps running
  and restarts.
- **Confines the agent's processes in a bubblewrap sandbox.** The sandbox has its own PID, IPC,
  UTS and cgroup namespaces and an empty `/run`. The unit lists every path, socket and
  credential the agent is granted. The owner changes a grant by editing the unit, not the agent.
- **Runs each agent as a Unix user of its own.** `nobby new` and `nobby adopt` create the user
  `_nobby-agent-NAME`, so the kernel's file permissions separate one agent's files and
  processes from another's, in addition to the sandbox. An agent adopted in place keeps its
  files where they are and owned by their owner: the unit reaches them through ID-mapped
  mounts.
- **Identifies the calling agent by its systemd unit.** The key proxy, the egress proxy, the
  telemetry proxy and every shared service read the unit of a connection's peer from the
  kernel. The agent's name is that unit's name. It is not a name, a token or an address the
  caller supplies.
- **Holds the model API key outside the sandbox.** When the owner enables the key proxy
  (`nobby-key-proxy.service`), it holds the provider's API key. The agent holds a token that
  `nobby-key-proxy.service` accepts for one model service, from that agent's unit and no other
  sender, up to a daily request limit, until the owner revokes it. A compromised agent can
  spend its limit. It cannot copy the key, and its token is refused from any other unit or
  from a shell.
- **Enforces an egress allowlist for each agent.** A limited agent's unit sets
  `IPAddressDeny=any`, so systemd blocks its direct connections. The egress proxy forwards a
  connection only to a host on that agent's allowlist, only for that agent's unit, and it
  resolves DNS so that the agent does not.
- **Logs each model API request and each outbound connection from outside the sandbox.** The
  key proxy and the egress proxy write one journald entry for each. They run as their own
  users, and the agent cannot write an entry as either of them. The agent's own process sends
  OpenTelemetry spans that follow the GenAI semantic conventions. The journald entries and
  the spans are separate records.
- **Stores telemetry with no configuration, and exports it with one command.** The package
  starts `nobby-telemetry-proxy.service`, which receives OTLP/HTTP on `127.0.0.1:4318` and
  writes each span as one journald entry. `nobby telemetry list` and `nobby telemetry show`
  read those entries. `sudo nobby telemetry export honeycomb` also forwards every request to a
  backend, and the backend's API key stays outside every agent.
- **Sends a span for each run from outside the sandbox.** When an agent's unit stops, a unit
  of the harness sends the run span: the root span of the run's trace, with systemd's result
  for the run, its exit status, peak memory and CPU time. It is sent for an agent in any
  language, and for a run ended by a signal, an OOM kill or a timeout. It has the attribute
  `nobby.source=harness`, which the telemetry proxy rejects in a request from an agent.
- **Verifies the agent name on telemetry.** The telemetry proxy rejects a request whose
  `gen_ai.agent.name` is not the name of the sender's unit, in OTLP/JSON and OTLP/protobuf,
  for traces, logs and metrics. A stored span with an installed agent's name came from that
  agent's unit.
- **Shows the agents in a window.** `nobby-desktop`, an optional package, displays each agent,
  the permissions its unit states and its activity. It runs the `nobby` command as the
  signed-in user. It adopts, changes, runs and removes an agent with `nobby` commands and
  `systemctl`, each of which polkit authorizes.

## Architecture

```mermaid
flowchart LR
    Owner[Owner] --> Unit[systemd unit]
    Unit --> Agent
    subgraph Sandbox[bubblewrap sandbox]
        Agent[Agent]
    end
    Agent --> Keys[Key proxy]
    Keys --> Model[Model service]
    Agent --> Egress[Egress proxy]
    Egress --> Hosts[Hosts on the agent's allowlist]
    Agent --> Approval[Approval service]
    Keys --> Journal[journald]
    Egress --> Journal
    Agent --> Telemetry[Telemetry proxy, 127.0.0.1:4318]
    Unit --> RunSpan[Run span unit]
    RunSpan --> Telemetry
    Telemetry --> Journal
    Telemetry --> Backend[OTLP backend, when the owner sets one]
```

Only the agent runs inside the sandbox. The key proxy and the egress proxy run outside it, as
their own users, and write a journald entry for each request and connection they forward. Each
service answers a connection by the systemd unit of its peer, which it reads from the kernel
(`nobby_harness/peer.py`). The
agent's own process sends its spans as OTLP over HTTP to `127.0.0.1:4318`, where
`nobby-telemetry-proxy.service` writes them to journald. When the agent's unit stops, systemd
starts a unit of the harness that sends the run span to the telemetry proxy over a Unix domain
socket.

## Capabilities and their mechanisms

| Capability | Mechanism |
|---|---|
| Scheduling, restart and resource limits | systemd units, timers and resource controls |
| Filesystem and process confinement | bubblewrap and Linux namespaces; `nobby paths` changes the paths a unit grants |
| A Unix user for each agent | `nobby new`, `nobby adopt`, `nobby user`, `systemd-sysusers`, and ID-mapped mounts for an agent adopted in place |
| The calling agent identified by its unit | `nobby_harness/peer.py`: the cgroup of a connection's peer, from `SO_PEERPIDFD` for a Unix domain socket and `NETLINK_SOCK_DIAG` for loopback TCP |
| An egress allowlist for each agent | `nobby network`, `IPAddressDeny=` on the agent's unit, and the egress proxy (`nobby-host-proxy.service`) |
| Model access with no URL and no key in the agent's code | `nobby model` and a named model service |
| The model API key held outside the sandbox | `nobby keys` and the key proxy (`nobby-key-proxy.service`), when the owner enables it |
| Records written outside the sandbox | One journald entry for each key proxy request and each egress proxy connection |
| Span storage and export | `nobby-telemetry-proxy.service` and `nobby telemetry` |
| A span for each run, sent from outside the sandbox | `libexec/run-span`, started by systemd through `OnSuccess=` and `OnFailure=` |
| Telemetry from the agent's own process | OpenTelemetry spans with the GenAI attribute names, sent by `nobby_harness.otel`, by `nobby-agent step` and `note`, and by the plugin for Hermes Agent |
| Approval by a person before an action | `nobby approvals` and the approval service. Not enforced: the agent requests approval and is trusted to wait for the answer |
| Notifications to a person | Channels the owner configures |
| Shared services added by other people | A declaration, a program, and one Unix domain socket for each agent |

## Install

On Ubuntu 26.04:

```sh
sudo add-apt-repository ppa:dendrobates/nobby
sudo apt update
sudo apt install nobby-agents-harness
```

`add-apt-repository` asks for Enter before it adds the PPA. The dated test run is in
[docs/trials/install.md](docs/trials/install.md).

The graphical interface is a separate, optional package: `sudo apt install nobby-desktop`
([guide](docs/desktop.md)).

Ubuntu is the first target. Nobby depends on systemd, bubblewrap and Linux namespaces, so it
does not run on Windows or macOS.

## Create a new agent

```sh
sudo nobby new NAME
sudo nobby show NAME
```

`new` creates the agent and runs it once in its sandbox. `sudo nobby run NAME` runs it again
and prints its output. `sudo nobby model add` sets up a model service for it to call. A new
agent's network is open until you run `sudo nobby network limit NAME`. See the
[new agent guide](docs/new-agent.md).

## Run an agent you already have

Use `sudo nobby adopt NAME -- COMMAND` for a scheduled agent, which runs and exits. Add
`--daemon` for a gateway or any other agent that keeps running.

Before you adopt a gateway, read its command from its existing unit, and stop that unit:
`systemctl --user stop UNIT` for a user service, or `sudo systemctl stop UNIT` for a system
service. Disable it too if it starts at login or at boot. `adopt` does not touch the old unit,
and it starts the new one as soon as you approve it.

For example, to adopt an OpenClaw gateway installed under a home directory:

```sh
sudo nobby adopt openclaw --daemon --cgroup gateway --memory 4G --in-place --no-model --network open -- \
    /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789
```

Use your own command and paths. This example keeps OpenClaw's own model configuration and
leaves its network open. `adopt` asks for the code directory and for the paths the agent reads
and writes, and shows the unit before it writes it. An agent may also need environment
variables, or access to its configuration and state directories. The
[daemon agents guide](docs/daemon-agents.md) covers OpenClaw and Hermes Agent,
including OpenClaw's browser setting. The [adoption guide](docs/existing-agent.md) covers
grants and troubleshooting.

`adopt` does not work with a command under `/snap/bin`
([issue #18](https://github.com/dendrobates/nobby-agents-harness/issues/18)).

To start the adopted gateway at boot: `sudo systemctl enable --now agent-openclaw.service`.

## Commands

One command, `nobby`, is for the owner of the machine:

```sh
nobby list          # every agent: its kind, whether it runs, its network, its telemetry
nobby help          # every command
man nobby           # the manual; each group has a page, such as nobby-network
```

Start, stop and logs are systemd's: `systemctl` and `journalctl` with the unit
`agent-NAME.service`. `sudo nobby show NAME` prints one agent's state, network, telemetry and
approvals, then what its sandbox lets it read, write and connect to. An agent's own code calls
`nobby-agent`.

## When to use it

Use it if an agent on your Linux machine holds an API key in its own configuration, can connect
to any host, and is the only source of the record of what it did. The key proxy, the egress
allowlist and the proxies' journald entries address each of the three, and none requires a
change to the agent's code.

Use it if you write agents. `nobby new NAME` creates one that already runs: sandboxed, with a
timer, sending telemetry, and calling a model through a model service the owner set up.

The [threat model](docs/threat-model.md) states what is enforced, what depends on the agent's
cooperation, and what is open.

## Scope: what Nobby is not

- **It is not an agent framework.** A framework is a library the agent is written against.
  Nobby requires nothing of the agent's code.
- **It is not a container platform.** It builds no image and runs no container daemon, control
  plane or supervisor. systemd starts, restarts and stops the agent. `systemctl` and
  `journalctl` are the operating tools.
- **It is for unattended agents.** Sandboxes exist for an interactive coding agent on a
  developer's machine. Nobby is for an agent that runs on a timer or as a daemon,
  holds credentials, and has no person supervising it.
- **Its record of an agent's activity does not depend on the agent.** Telemetry an agent sends
  is that agent's claim. The proxies' journald entries are written by processes the agent does
  not control.

## Status

Release 0.8.6.1 is packaged for Ubuntu 26.04. The author runs his own agents on it.

- Tested with OpenClaw and Hermes Agent, in one virtual machine. Each guide ends with what was
  tested and what was not.
- Telemetry storage, export and the run span were tested in virtual machines, Ubuntu 26.04.1
  with systemd 259 and Ubuntu 26.10 with systemd 261. Export was tested with one backend,
  Honeycomb, on Ubuntu 26.04.1 only.
- Approvals are not enforced. A service that holds the capability and enforces the answer is
  planned ([approvals](docs/approvals.md)).
- Since release 0.8.5 `nobby-key-proxy.service` and `nobby-host-proxy.service` send one span
  for each request, in the agent's trace ([design](docs/design/proxy-spans.md),
  [test record](docs/trials/proxy-spans.md)).
- `nobby-desktop` adopts, changes, runs and removes an agent since release 0.8.6. Those
  operations were run in a GNOME session on Wayland, on desktop installations of Ubuntu
  26.04.1 and Ubuntu 26.10. Not run: an X11 session and a desktop other than GNOME
  ([test record](docs/trials/desktop-operations.md)).
- Since release 0.8.6 `nobby paths add` and `nobby paths remove` change the paths an agent
  may read or write. Through release 0.8.5 the owner edited `ExecStart=` in the unit
  ([guide](docs/existing-agent.md)).
- Release 0.8.6 corrects a defect of releases through 0.8.5: an agent whose unit has
  `--model` could run code outside its sandbox at its next start
  ([release notes](docs/releases/0.8.6.md), "Security").
- Since release 0.8.4 a new agent runs as a Unix user of its own, and each service of the
  harness identifies the calling agent by its systemd unit
  ([issue #46](https://github.com/dendrobates/nobby-agents-harness/issues/46);
  [design](docs/design/agent-identity.md), [test record](docs/trials/agent-identity.md)).
  Through release 0.8.3 all agents ran as one Unix user, `nobby-agents`.
- An agent installed by release 0.8.3 keeps working after the upgrade with no action, and
  keeps the user `nobby-agents` until its owner runs `sudo nobby user set AGENT`.
- A program started from a shell is in no agent's unit, so the key proxy, the egress proxy
  and a shared service refuse it. Run it inside the agent:
  `sudo nobby exec AGENT -- COMMAND`.
- One socket for each agent of a shared service, the key proxy's token and one loopback
  address for each agent with an egress allowlist remain as release 0.8.3 wrote them. None
  identifies an agent any more. Their removal is
  [issue #73](https://github.com/dendrobates/nobby-agents-harness/issues/73).

[Project direction](docs/direction.md) has what is decided and what is next.

## Documentation

All guides are in [docs/](docs/README.md): running agents, network limits, the key proxy,
approvals, model access, telemetry and notifications. Installed, they are under
`/usr/share/doc/nobby-agents-harness/docs/`.

## Contributing

Contributions are welcome: ports to other Linux distributions, integrations for other agents,
shared services, confinement, and telemetry recorded outside the agent.

Read the [project direction](docs/direction.md) before you propose an architectural change.
Open a [GitHub issue](https://github.com/dendrobates/nobby-agents-harness/issues) for a design
discussion, an integration report, a bug or a proposal.

## Layout

- `nobby_harness/` the Python package `nobby_harness`. It contains:
  - modules an agent imports: `otel`, `model`, `paths`, `approval`, `claude_call`, `local_call`
  - the `nobby` command: `cli.py` implements no command and dispatches to `agent_cli.py` and
    to one module for each command group: `hosts_cli.py` (`network`), `keys_cli.py`,
    `model_cli.py`, `approve_cli.py` (`approvals`), `service_cli.py` (`services`),
    `telemetry_cli.py` (`telemetry`), `user_cli.py` (`user`), `notify_cli.py`
  - the `nobby-agent` command: `agent_command.py`
  - the programs the harness's units run: `key_proxy.py`, `host_proxy.py`,
    `telemetry_proxy.py`, `approval_service.py`, `run_span.py`, `start_record.py`
  - what those programs share: `peer.py`, the systemd unit of a connection's peer, and
    `otlp_protobuf.py`, the attribute keys of an OTLP/protobuf request
- `libexec/` the executables that units start: `sandbox`, `sandbox-probe`, `run-agent`,
  `run-span`, `record-start`, `command-from-pipe`, `run-service`, `notify.sh`, `approval-service`, `key-proxy`, `host-proxy`,
  `telemetry-proxy`
- `units/` the harness's own systemd units: `nobby-approval-service.service`,
  `nobby-key-proxy.service`, `nobby-host-proxy.service`, `nobby-telemetry-proxy.service`, the
  template `nobby-service@.service` for every shared service, the templates
  `nobby-run-span-success@.service` and `nobby-run-span-failure@.service`, the template
  `nobby-start-record@.service`, and the drop-in
  directory `agent-.service.d`
- `bin/` two commands: `nobby` for the owner of the machine, and `nobby-agent` for an agent's
  own code. `nobby-telemetry` is an older name for `nobby-agent step` and `note`, to be removed
  in 0.9
- `starters/` the agents `nobby new` starts from, one file each
- `plugins/` what the harness installs into an adopted agent: the telemetry plugin for Hermes
  Agent
- `examples/` two example agents: a watcher that calls no model, and a Gmail triage and digest
  pair; an example shared service; and example model services in `examples/models/`
- `docs/` the guides. `docs/direction.md` is what the project is for and what is decided.
  `docs/threat-model.md` states what is enforced, what depends on the agent's cooperation and
  what is open
- `docs/design/` the decisions behind each feature, and `docs/trials/` the dated test runs.
  `docs/design/oversight.md` is a proposal, not built
- `tests/` 57 test files, `test_*.py`. Each runs by itself: `python3 tests/test_key_proxy.py`.
  `bash tests/run-all` runs them all, one process for each processor. They run offline
- `packaging/` how the harness is packaged for a distribution: `packaging/debian/` for Debian
  and Ubuntu. It is not part of the source tarball; see `packaging/README.md`

## License

Apache License 2.0. See `LICENSE`.
