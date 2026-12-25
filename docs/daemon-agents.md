# Adopt a daemon agent: `nobby adopt --daemon`

A daemon agent is a process that does not exit: it listens and serves, as the OpenClaw
gateway and the Hermes Agent gateway do. `nobby adopt NAME --daemon -- COMMAND` writes
`agent-NAME.service`, which runs COMMAND in the sandbox with `Restart=`. `adopt` does not
modify the agent's code.

For a scheduled agent, which a timer starts and which exits, see `existing-agent.md`. Test
record: `trials/openclaw-hermes.md`.

The option had other names before release 0.8.5 (`releases/0.8.5.md`). A unit written by an
earlier release has the earlier name in `ExecStart=`: `libexec/sandbox` accepts it, the unit
starts unchanged, and every command reads the unit as a daemon agent.

## Before `adopt`

1. Read the agent's start command from its existing unit.
2. Stop that unit: `systemctl --user stop UNIT` for a user unit, `sudo systemctl stop UNIT`
   for a system unit. Disable it if it starts at login or at boot.

`adopt` does not modify or remove the existing unit. Remove it after the new unit works.

## Command

    sudo nobby adopt openclaw --daemon -- /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789

`adopt` prompts as for a scheduled agent (`existing-agent.md`), and for the memory limit. It
prints the unit, prompts `Write it? [y/N]`, writes the unit and starts it. After 3 seconds
it reports whether the unit is active. If the unit is not active, `adopt` stops it, so that
systemd does not restart it repeatedly, and prints the commands that show the cause.

| Option | Effect |
|---|---|
| `--daemon` | Selects a daemon agent. Without it, `adopt` prompts |
| `--memory SIZE` | `MemoryMax=`. Default `2G` |
| `--cgroup NAME` | Starts the agent in the cgroup `NAME`, for an agent that creates its own cgroups |
| `--kind KIND` | `openclaw` or `hermes`. Stored in the unit; later commands read it there |
| `--keys SERVICE` | After the start, replaces the agent's model API key with a key proxy token (`key-proxy.md`). Requires `--kind` |
| `--no-telemetry` | With `--kind hermes`: do not install the Hermes Agent plugin (`telemetry.md`) |
| `--network limited`, `--network open` | Egress allowlist or none. Default `limited` (`private-network.md`) |

## Unit behavior

| Event | Behavior |
|---|---|
| Start | The agent runs in the sandbox. There is no timer |
| The main process exits, with any status | Restart after 5 seconds |
| `systemctl stop` | The agent is signaled and has 90 seconds to exit before it is killed. No restart |
| Memory | Limited to `--memory` |
| Boot | Not started until the unit is enabled |

## Operation

| Command | Effect |
|---|---|
| `sudo systemctl enable --now agent-openclaw.service` | Start now and at boot |
| `sudo journalctl -u agent-openclaw.service -f` | Follow the log |
| `nobby list` | Every agent and whether its unit is active |
| `sudo nobby run openclaw` | Restart the agent and follow its log |
| `sudo nobby exec openclaw -- COMMAND` | Run COMMAND in the agent's sandbox |
| `sudo nobby show openclaw` | The agent's state, and the paths, sockets and hosts its sandbox allows |
| `sudo nobby remove openclaw` | Stop the agent and remove the unit |

`nobby exec` is for the agent's own commands: status, settings, plugin installation. Run
from the owner's shell, those commands are outside the agent's namespaces and do not find
the agent. root and the agent's Unix user can run `nobby exec`. The command is in the
mount, PID, IPC, UTS and cgroup namespaces of the agent's process, with that process's
environment.

Run with `sudo`, the command is a process of the agent's unit: the unit's `MemoryMax=` and
egress allowlist apply to it, it stops when the unit stops, and harness services identify
it as the agent. A command that needs a host outside the allowlist is refused; `sudo nobby
network watch AGENT` allows every host for a limited time. Each `nobby exec` writes one
journal entry with the agent, the login and the program, without arguments:
`journalctl SYSLOG_IDENTIFIER=nobby`. Run by the agent's Unix user without `sudo`, the
command is not a process of the unit and none of this applies.

## OpenClaw

    sudo nobby adopt openclaw --daemon --cgroup gateway --memory 4G --in-place --no-model --network open -- \
        /home/someone/oc/node_modules/.bin/openclaw gateway --port 18789

| Setting | Value | Reason |
|---|---|---|
| `--memory` | `4G` | Peak use in testing was 2.7 GB |
| `--cgroup` | `gateway` | OpenClaw isolates the processes it starts in cgroups. Without the option it reports that isolation as unavailable |
| OpenClaw's `browser.noSandbox` | `true` | The browser's own sandbox cannot start inside bubblewrap |
| `--kind` | `openclaw`, with `--network limited` | `adopt` sets the browser's proxy to the egress proxy and allows DNS |

- With `browser.noSandbox` set, the browser is confined by the agent's sandbox only. Page
  content that compromises the browser process has the agent's access.
- OpenClaw exits at start when its home directory, or a parent of it, is group-writable or
  world-writable. Its message names the directory.

## Hermes Agent

| Setting | Value | Reason |
|---|---|---|
| `--memory` | Default `2G` | Peak use in testing was 0.6 GB |
| Grants | `--ro` for the code directory, `--rw` for its parent | The installer puts the code inside the directory Hermes Agent writes to |
| `--kind` | `hermes` | `adopt` installs the Hermes Agent plugin: one span per turn, model call and tool call, with no content. `--no-telemetry` skips it. For an adopted agent: `sudo nobby telemetry on AGENT` (`telemetry.md`) |

- The browser needs no setting.
- Hermes Agent's self-check reports a missing symbolic link in the home directory, which is
  empty in the sandbox.

## Not implemented

- A restriction on the port the agent listens on. Every agent, with or without an egress
  allowlist, can connect to every port on `127.0.0.1`.
- A COMMAND under `/snap/bin`
  ([#18](https://github.com/dendrobates/nobby-agents-harness/issues/18)).
- `--keys` for a scheduled agent.
- A daemon agent from `nobby new`.
- Installation of the agent, Node or Python.

## Test coverage

Run with OpenClaw 2026.11.12 and Hermes Agent 0.23.5 on Ubuntu 26.04, in one virtual machine
and on one physical machine: adoption, five kinds of task for each agent, restart after a
kill, a clean stop, the agent's own commands through `nobby exec`, and
removal.

Not tested: a messaging channel; an agent updating itself; OpenClaw's browser with its own
sandbox enabled.
