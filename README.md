# Nobby

Nobby runs AI agents as ordinary Linux services: scheduled, confined, handed only the secrets
they need, and logged.

An agent is a daemon. Linux already has the means to schedule one, hand it only the secrets it
needs, limit what it can see and use, collect its logs, and install and update it. Nobby uses
those means and adds only what is specific to agents.

It is a platform with two jobs: to contain agents, and to give them useful shared services.
Containment is what an agent may see, reach and hold. Shared services are what every agent would
otherwise build for itself, such as model calls, telemetry and alerts to the owner. An agent asks
for a service and does not need to know how it is delivered.

The package is `nobby-agents-harness`, and its commands begin with `nobby-`.

| Need | Provided by |
|---|---|
| Scheduling and triggers | systemd timers and path units |
| Secrets, per agent | systemd `LoadCredential`, read through `nobby_harness.settings` |
| Limits | systemd resource controls |
| What an agent can see | bubblewrap, through `libexec/sandbox` |
| Logs | journald |
| Model calls, with usage logs and traces | `nobby_harness.claude_call`, `nobby_harness.local_call`, `nobby_harness.otel` |
| A model reached with no address and no key in the agent's code, by the client the agent already has or by one line of the library | `sandbox --model`, `nobby_harness.model`, `nobby-model`, one file per service in `/etc/nobby-agents/models`, one file per request form in `nobby_harness/forms/` |
| Alerts to the owner, on the channels the owner chooses | `libexec/notify.sh`, `nobby_harness.notify`, one file per channel in `nobby_harness/channels/` |
| Settings files, one format and one loader | `nobby_harness.config` |
| Where code, state and configuration live | `nobby_harness.paths` |
| Prompts built from a shipped template and an owner's file | `nobby_harness.prompt` |
| A new agent that runs before its author writes anything | `nobby-agent new`, `run`, `see` and `remove` |
| The harness on an agent that already exists, unchanged | `nobby-agent adopt` |
| A model service's key held outside the agent, which gets a token of its own | `nobby-keys`, `nobby-key-proxy.service` |
| The hosts an agent may reach, a list for each agent | `nobby-hosts`, `nobby-host-proxy.service` |
| Installation and updates | apt |

## Install

On Ubuntu 26.04:

    sudo add-apt-repository ppa:dendrobates/nobby
    sudo apt update
    sudo apt install nobby-agents-harness

Then `sudo nobby-agent new NAME` for a first agent, or
`sudo nobby-agent adopt NAME -- COMMAND` for one you already run.

## Status

Early, and in use: it runs its author's own agents. The current release is 0.8.1, packaged for
Ubuntu and installed from the PPA above (`packaging/README.md` says how it is built).

What it does today:

- `sudo nobby-agent new NAME` makes an agent that already runs, confined and recording what it
  does.
- `sudo nobby-agent adopt NAME -- COMMAND` puts the harness on an agent that already exists,
  without changing it, whether it runs and finishes or stays up. Tested with OpenClaw and Hermes
  Agent.
- `sudo nobby-model setup` sets up the model an agent asks.
- `nobby-keys` holds a model service's key outside the agent, which gets a token of its own.
- `nobby-hosts` limits the hosts an agent may reach, a list for each agent.

An agent's unit is a plain systemd unit file, written by `nobby-agent` or by hand. What each part
is for and where it stands is in `docs/direction.md`; what the sandbox does and does not prevent
is in `docs/threat-model.md`. Each design note says what has been tested, and on which machines.

Ubuntu is the first target. Nothing in the code is meant to be specific to it, and ports to other
Linux distributions are welcome. Nobby is a Linux-native harness: it is built on systemd and the
Linux kernel, so it will probably never run on Windows or macOS.

## Layout

- `nobby_harness/` the Python library agents import
- `libexec/` helpers that units run: `sandbox`, `sandbox-probe`, `notify.sh`, `approval-service`,
  `run-service`, `key-proxy`, `host-proxy`
- `units/` the harness's own units: the approval service, the key proxy, the way out, and one
  template for every shared service
- `bin/` commands for a person: `nobby-agent`, `nobby-run-agent`, `nobby-approve`, `nobby-service`, `nobby-model`,
  `nobby-keys`, `nobby-hosts`;
  and one for an agent, `nobby-telemetry`
- `starters/` the agents `nobby-agent new` begins from, one file each
- `examples/` two example agents to read and copy: a watcher with no model, and a Gmail triage
  and digest pair; an example shared service; and example model services in `examples/models/`
- `docs/` design notes; `docs/direction.md` is what the project is for and what is decided; `docs/oversight.md` is a proposal, not built; `docs/approvals.md` and
  `docs/approval-service.md` are decided, built and released; `docs/notifications.md` is the design of the alerts;
  `docs/confinement-baseline.md` is decided, built and released in 0.3.0; `docs/services.md` is
  decided, and its first three steps are built and released in 0.4.0; `docs/threat-model.md` is decided, and says what is enforced, what
  holds only by an agent's good behaviour and what is open; `docs/measured-baseline.md` is
  decided and built; `docs/model-access.md`, `docs/new-agent.md`, `docs/existing-agent.md` and `docs/agent-that-stays-up.md` are decided, built and released;
  `docs/key-proxy.md` and `docs/private-network.md` are decided, built and released in 0.8.1
- `tests/` run each with `python3 tests/<file>`; nothing in them leaves the machine
- `packaging/` how the harness is packaged for a distribution: `packaging/debian/` for Debian and
  Ubuntu. It is not part of the source tarball; see `packaging/README.md`

## License

Apache License 2.0. See `LICENSE`.
