# `nobby-desktop`: the graphical interface for agents on one machine

Specification: `design/desktop.md`. Test record: `trials/desktop.md`. Man page:
`nobby-desktop(1)`.

`nobby-desktop` is one window that displays the agents of the machine it runs on: each
agent, the permissions its unit states, and its activity. It is a client of the `nobby`
command. In release 0.8.5 it is read-only.

## Install

    sudo apt install nobby-desktop

The package depends on `nobby-agents-harness (>= 0.8.5)`, `python3-gi`, `gir1.2-gtk-4.0` and
`gir1.2-adw-1 (>= 1.9)`. `nobby-agents-harness` does not depend on it or recommend it.
Start it from the desktop launcher, where its name is Nobby, or with `nobby-desktop`.

## What the program does and does not do

- It runs as the signed-in user, with that user's groups and no other privilege. It asks
  for no password.
- It runs `/usr/bin/nobby` with `--json` and displays the result. It imports no module of
  the harness and reads no file of it.
- It changes no unit, setting, credential or agent, and starts and stops nothing.
- It installs no unit and opens no socket. No process of it remains after the window
  closes.
- It reads when the window opens, when an agent is selected, and on Refresh (Ctrl+R or
  F5). It has no timer.

## Views

| View | Commands it runs | Content |
|---|---|---|
| Agents | `nobby list --json` | One row for each agent: name, kind, `scheduled` or `daemon`, the unit's state, the result of its last run, network policy, telemetry |
| Permissions | `nobby show AGENT --json`, `nobby network show AGENT --json` | Unix user, readable paths, writable paths, other sandbox options, model services, credential names, network policy, allowed hosts |
| Activity | `nobby show AGENT --json`, `nobby telemetry show AGENT --json`, `nobby network show AGENT --json` | The unit's last invocation; tokens; traces; requests through the key proxy and the egress proxy; connections through the egress proxy |

Activating an agent's row (Enter, Space or a click) opens that agent with Permissions and
Activity. "Copy command" copies the text form of each command the visible view ran, one on
each line, for use in a terminal.

### Permissions

The heading is "Configured in the unit". Every entry is what `agent-AGENT.service` and
`/etc/nobby-agents/hosts/AGENT.conf` state. `nobby-desktop` does not inspect the mount
namespace of a running agent; `sudo nobby show AGENT` runs the probe that does.

A unit that is not in the form `nobby` writes shows that sentence in place of its paths and
model services. Its credential names are still shown. A credential's path and value are
never shown.

### Activity

1. **Last invocation of the unit.** From systemd: state, result and exit status, start and
   exit times, restarts, invocation ID, and the timer's next run. A run made with
   `nobby run AGENT` is a transient unit and is not here; its run span is among the traces.
2. **Tokens.** One sentence: tokens in and out for the time read, with each model call
   counted once. They are the numbers `nobby telemetry list` prints (`telemetry.md`).
3. **Traces.** The last 24 hours, at most 100, the latest first. A row states when the
   trace began, its duration, `failed` or `not failed`, and what its own spans state in
   tokens. It opens to its spans, each indented under its parent.
4. **Requests through the key proxy and the egress proxy.** The spans of those two
   services that are each the only span of a trace, which is each request of a daemon
   agent. They are under one title for each run ID.
5. **Connections through the egress proxy.** For each host since today: allowed, watched
   and refused counts, and the reasons. They are not attached to a trace.

A trace's token numbers are the sum of its own spans. A model call that has the agent's
span and the key proxy's span is in that sum twice, so the numbers of the rows do not add
up to the Tokens sentence. The Tokens sentence is the count.

| A span line ends with | The span was sent by | What it establishes |
|---|---|---|
| `sent by the harness` | `libexec/run-span`, as root, after the unit stopped | That the unit ran, and how it ended |
| `sent by the key proxy` | `nobby-key-proxy.service` | That a request reached a model service, and what the response stated |
| `sent by the egress proxy` | `nobby-host-proxy.service` | That a connection was made or refused |
| `sent by the agent's unit` | A process in the agent's unit | That a process in that unit sent it. Its content is the agent's statement |
| `sender not verified` | A process in no agent unit, on TCP port 4318 | Nothing about the agent |

## A user who cannot read the system journal

Traces, spans, the Tokens sentence and the egress proxy's counts are read from the system
journal. Members of the groups `adm` and `systemd-journal` can read it; membership in
`sudo` alone does not give that.

A user in neither group sees the Agents view, the Permissions view and the last invocation.
Each part of Activity that was not read shows one sentence: "... could not be read: this
user has no permission to read the source." Release 0.8.5 adds no other way to read them.

    sudo usermod -aG adm USER

takes effect at that user's next login. It also gives that user every other entry of the
system journal.

## Failures

| Condition | What the window shows |
|---|---|
| `/usr/bin/nobby` is not installed | One sentence that names the command it would have run |
| A command does not finish in 15 s (30 s for `nobby telemetry show`) | The process is ended, and one sentence states that |
| A command prints more than 8 MiB, or output that is not one JSON document of `nobby` | The read fails, with one sentence |
| `nobby` is newer and prints a schema above 1 | "This version of nobby-desktop does not read the output of nobby VERSION" |
| A refresh fails after an earlier one succeeded | The earlier result stays, with the time it was read, and a banner states the failure |

## Not enforced, and not implemented

- A grant under "Configured in the unit" is what the unit file states.
- Network policy `limited` states that the allowlist file exists and the unit's
  `IPAddressDeny` is set. Every agent reaches every port on `127.0.0.1` and every abstract
  socket (`threat-model.md`).
- Any operation that changes an agent, a unit or a setting. Use the `nobby` command.
- Automatic refresh, notifications, a background process, translation, another host.

## Removal

    sudo apt remove nobby-desktop

The package has no configuration file and writes no file outside the user's own XDG
directories.
