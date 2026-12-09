# Install from the PPA: trial record

The dated runs behind "Install" in `README.md`: what was tested, on what, and what was not.
The text below is as it was written at the time of each run.

## Test results

2026-12-06, release 0.8.1.1, on a new Ubuntu 26.04.1 virtual machine, amd64, made from the
distribution's cloud image. Before the run it had no package of the harness and no PPA.

The three commands of the README were run as written, with one difference:
`add-apt-repository` was given `-y`. Without it the command waits for Enter.

| Command | Result |
|---|---|
| `sudo add-apt-repository -y ppa:dendrobates/nobby` | status 0 |
| `sudo apt update` | status 0; the PPA's index for `resolute` was read |
| `sudo apt install -y nobby-agents-harness` | status 0 |

`apt` installed `nobby-agents-harness` and `python3-nobby-harness`, both 0.8.1.1-0ppa1 from
the PPA, and `bubblewrap` and `python3-websocket` from the distribution's archive.

After the install:

- `/usr/share/doc/nobby-agents-harness/` held `README.md`, `NOTICE`, the `docs/` directory with
  its `design/`, `trials/` and `diagrams/` directories, and the `examples/` directory with its four
  examples.
- Eight commands were in `/usr/bin`, each with a man page: `nobby-agent`, `nobby-approve`,
  `nobby-hosts`, `nobby-keys`, `nobby-model`, `nobby-run-agent`, `nobby-service`,
  `nobby-telemetry`.
- `nobby-approval-service.service`, `nobby-host-proxy.service`, `nobby-key-proxy.service` and
  `nobby-service@.service` were installed, and none was enabled or started. No unit had failed.
- The user `nobby-agents` and the groups `nobby-callers` and `nobby-approvers` existed.
- `nobby-model list`, as an ordinary user, said there are no model services, with status 0.
- `sudo nobby-agent new trial` made an agent and ran it once in its sandbox, with status 0.
  `sudo nobby-agent see trial` printed what its sandbox lets it reach.

2026-12-07, release 0.8.2, on a new Ubuntu 26.04.1 virtual machine, amd64, made from the
distribution's cloud image. Before the run it had no package of the harness and no PPA.
Launchpad showed the source and both binary packages as published.

The three commands of the README were run as written, with `-y` for `add-apt-repository`.

| Command | Result |
|---|---|
| `sudo add-apt-repository -y ppa:dendrobates/nobby` | status 0 |
| `sudo apt update` | status 0; the PPA's index for `resolute` was read |
| `sudo apt install -y nobby-agents-harness` | status 0 |

`apt` installed `nobby-agents-harness` and `python3-nobby-harness`, both 0.8.2-0ppa1 from the
PPA, and `bubblewrap` and `python3-websocket` from the distribution's archive.

After the install:

- Three commands were in `/usr/bin`: `nobby`, `nobby-agent` and `nobby-telemetry`. Eight man
  pages were installed: `nobby`, `nobby-agent`, and one for each group, `nobby-network`,
  `nobby-keys`, `nobby-model`, `nobby-approvals`, `nobby-services` and `nobby-telemetry`.
- `nobby --version` and `nobby-agent --version` said 0.8.2. `nobby help` printed every command.
- The plugin for Hermes Agent was in `/usr/share/nobby-agents-harness/plugins/hermes`.
- `nobby-approval-service.service`, `nobby-host-proxy.service` and `nobby-key-proxy.service`
  were installed, and none was enabled or started. Each names a user that exists. No unit had
  failed.
- The user `nobby-agents` and the groups `nobby-callers` and `nobby-approvers` existed.
- `nobby model list` and `nobby list`, as an ordinary user, said there are no model services
  and no agents, each with status 0.
- `sudo nobby new trial` made an agent and ran it once in its sandbox, with status 0. `nobby
  list` showed it. `sudo nobby show trial` printed what is on for it and what its sandbox lets
  it reach. `sudo nobby check` found nothing wrong.
- `sudo nobby network limit trial example.com` started the egress proxy, which ran as
  `nobby-hosts`. A command run as the agent reached `example.com` and was refused
  `example.org` with 403.
- `sudo nobby remove trial --yes` removed it, and `nobby list` showed no agent.

## Not tested

- arm64. The PPA publishes it; nothing installed it.
- Any release of Ubuntu but 26.04. The PPA publishes for that one only.
- `add-apt-repository` answered at a terminal, without `-y`.
- A model call, the key proxy, or an adopted agent and its telemetry, on a machine installed
  from the PPA.
- `apt purge`, and that it leaves nothing behind.
- An upgrade from an earlier release of the harness.
