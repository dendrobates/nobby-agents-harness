# `nobby-desktop`: the graphical interface for agents on one machine

Specification: `design/desktop.md` and, for what changes an agent,
`design/desktop-operations.md`. Test records: `trials/desktop.md`,
`trials/desktop-operations.md`. Man page: `nobby-desktop(1)`.

`nobby-desktop` is one window that displays the agents of the machine it runs on: each
agent, the permissions its unit states, and its activity. It is a client of the `nobby`
command. Release 0.8.5 was read-only. Since release 0.8.6 it adopts an agent, changes the
paths of one, starts, stops, enables, disables and runs one, and removes one.

## Install

    sudo apt install nobby-desktop

The package depends on `nobby-agents-harness (>= 0.8.6)`, `pkexec`, `python3-gi`,
`gir1.2-gtk-4.0` and `gir1.2-adw-1 (>= 1.9)`. `nobby-agents-harness` does not depend on it or recommend it.
Start it from the desktop launcher, where its name is Nobby, or with `nobby-desktop`.

## What the program does and does not do

- It runs as the signed-in user, with that user's groups and no other privilege. It reads
  no password.
- It runs `/usr/bin/nobby` with `--json` and displays the result. It imports no module of
  the harness and reads no file of it.
- It changes an agent only by running a command that polkit authorizes with its own dialog:
  `pkexec --disable-internal-agent /usr/bin/nobby adopt`, `paths add`, `paths remove`,
  `remove` or `run`, which run as
  `root`, or `systemctl` for the agent's unit, for which systemd asks polkit ("Adopt an
  agent", "Change an agent"). It changes no other unit, setting or credential.
- It installs no unit and opens no socket. No process of it remains after the window
  closes.
- It reads when the window opens, when an agent is selected, and on Refresh (Ctrl+R or
  F5). It has no timer.

## Views

| View | Commands it runs | Content |
|---|---|---|
| Agents | `nobby list --json` | One row for each agent: name, kind, how it runs (`daemon`, `scheduled`, `triggered`, `manual`), the unit's state, the result of its last run, network policy, telemetry |
| Permissions | `nobby show AGENT --json`, `nobby network show AGENT --json` | Unix user, readable paths, writable paths, other sandbox options, model services, credential names, network policy, allowed hosts |
| Activity | `nobby show AGENT --json`, `nobby telemetry show AGENT --json`, `nobby network show AGENT --json` | The unit's last invocation; tokens; traces; requests through the key proxy and the egress proxy; connections through the egress proxy |

Activating an agent's row (Enter, Space or a click) opens that agent with Permissions and
Activity. "Copy command" copies the text form of each command the visible view ran, one on
each line, for use in a terminal.

## Adopt an agent

The + button of the Agents view, or Ctrl+N, opens the dialog "Adopt an agent". It does what
`sudo nobby adopt NAME -- COMMAND` does (`existing-agent.md`).

| Part | Content |
|---|---|
| Name, Command | The two values to give. The command is split into words as a shell splits it; nothing in it is expanded. The button in the Command row adds the path of a chosen file |
| Preview | After each change the window runs `nobby adopt NAME [OPTIONS] --preview --json -- COMMAND` as the signed-in user. It writes nothing and needs no password |
| What adopting does | From the preview: each thing the apply does, in order; the network sentence; the directories of another user that get an ID-mapped mount |
| The unit it will have | The text of the unit file, and of the timer, as `nobby` would write them |
| Advanced | One row for each value `nobby` resolved, prefilled with it. A row that is changed is sent as its option from the next preview on; a row that is not changed is not sent. "Use nobby's values again" drops every change |
| Adopt | Ctrl+Enter, or Enter in Name or Command. Runs `pkexec --disable-internal-agent /usr/bin/nobby adopt NAME [OPTIONS] --yes --expect SHA256 --json -- COMMAND`, with the SHA-256 of the preview shown. The password dialog is polkit's, for the action `dev.nobbyagents.nobby.adopt` |
| Result | Each step with `done` or `failed`, the sentence of a failed step, and the last 60 lines the command printed on standard error, which include the output of the agent's first run. Close opens the agent's page |

- The window computes no default. It checks that the name has the form of a name and that
  the command has a word. Every other refusal is the sentence `nobby` prints, shown in a
  banner at the top of the dialog.
- `nobby` writes the unit only when it is the one that was shown. When something it depends
  on changed after the preview, nothing is written, the banner states that, and the new
  preview is shown.
- The agent runs once after it is adopted, as with the command. "Run once after adopting"
  in Advanced turns that off. A daemon agent is started.
- The timer of a scheduled agent is not enabled. The button "Enable its timer" of the
  result page, or `sudo systemctl enable --now agent-NAME.timer`, enables it.
- During the apply the dialog cannot be closed. The window does not end the command and
  sets no time limit for it: it runs as `root`, and the agent's first run takes as long as
  the agent takes.

## Change an agent

The menu button of an agent's page (F10) has the controls below. The window runs one such
command at a time.

| Control | Shown for | Command the window runs | Before the password |
|---|---|---|---|
| Run once now | An agent a run of which ends: `scheduled`, `triggered` or `manual` | `pkexec --disable-internal-agent /usr/bin/nobby run AGENT` | Nothing. polkit's dialog is the confirmation |
| Enable its timer, Disable its timer | An agent that a timer starts, and one whose timer file exists and is not started | `systemctl enable --now agent-AGENT.timer`, `systemctl disable --now agent-AGENT.timer` | Nothing. systemd asks polkit |
| Start, Stop, Restart, Enable and start, Disable and stop | A daemon agent | `systemctl start`, `stop`, `restart`, `enable --now`, `disable --now` with `agent-AGENT.service` | Nothing. systemd asks polkit |
| Add a path… | Every agent | `nobby paths add AGENT --ro PATH` or `--rw PATH` | The dialog "Add a path": the path, Read or Read and write, and what `nobby paths add --preview` says the change does |
| Remove the agent… | Every agent | `nobby remove AGENT`, with `--purge` when "Also delete its settings and state" is on | The dialog "Remove the agent": what `nobby remove --preview` deletes and keeps |

In Permissions, the + button of "Readable paths" and of "Writable paths" opens "Add a path",
and the button at the end of a path's row opens "Remove a path", which runs
`nobby paths remove AGENT PATH`.

- "Add a path", "Remove a path" and "Remove the agent" work as "Adopt an agent" does: the
  preview is read as the signed-in user, the button runs the command through `pkexec` with
  `--yes --expect SHA256 --json`, and `nobby` makes the change only when it is the one that
  was shown: the same text of the unit, the same mounts and the same effects in the same
  order. An agent that started after the preview was read makes it another change, and the
  window then reads and shows the preview again. The result lists each step.
- A preview that arrives after a value in the form changed is discarded. The button is
  available only for a preview of the values the form shows.
- The preview of a path states whether the agent is restarted, and that a running agent
  that is not restarted keeps the paths it started with.
- `nobby` refuses to remove an agent's settings, state and code directories, and to add a
  path the user of an agent with a copy cannot reach. The window shows the sentence.
- The removal dialog does not state how many key proxy tokens the agent has: that is not
  readable without root. It states that they are revoked. The result states the number.
- After "Run once now" a dialog has the exit status and the last 60 lines the run printed.
  The output is not shown while the agent runs.
- A `systemctl` command that fails, a dismissed password dialog included, is stated in a
  banner with `systemctl`'s exit status and the first line it printed.
- The button "Copy command" of each of the three dialogs copies the command as typed at a
  terminal, with `sudo` and without `--expect` and `--json`.
- After a successful adopt, the result page has the button "Enable its timer" for a
  scheduled agent, or "Enable it at boot" for a daemon agent. It runs `systemctl enable
  --now` for that unit.

### Permissions

The heading is "Configured in the unit". The Unix user is the one systemd reports for the
unit, which includes a drop-in that sets it. Every other entry is what `agent-AGENT.service`
and `/etc/nobby-agents/hosts/AGENT.conf` state. `nobby-desktop` does not inspect the mount
namespace of a running agent; `sudo nobby show AGENT` runs the probe that does.

A unit that is not in the form `nobby` writes shows that sentence in place of its paths and
model services. Its credential names are still shown. A credential's path and value are
never shown.

### Activity

1. **Last invocation of the unit.** From systemd: state, result and exit status, start and
   exit times, restarts, invocation ID, and the timer's next run. A run made with
   `nobby run AGENT` is a transient unit and is not here; its run span is among the traces.
   When `nobby-telemetry-proxy.service` is not `active`, one sentence follows, above Tokens
   and Traces: the unit's state, and either the program that listens on its port and
   receives what agents send, or that nothing listens and every span is dropped. Traces
   stored before it stopped are listed; with none, Traces has "None is stored for this
   time."
   When the agent's unit sets `NOBBY_OTEL=harness` or `NOBBY_OTEL=off`, one sentence
   follows in the same place: the file that sets it, and which spans are then not sent
   (`telemetry.md`, "What `NOBBY_OTEL` in an agent unit leaves").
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
| The password dialog is dismissed, or the authentication fails | "The authentication was dismissed or did not succeed. Nothing was changed." The form stays as it was |
| No authentication agent runs in the session, or `pkexec` is not installed | One sentence with the `sudo nobby adopt` command that does the same at a terminal |
| A second change is started while one runs | It is not started |

## Not enforced, and not implemented

- A grant under "Configured in the unit" is what the unit file states.
- Network policy `limited` states that the allowlist file exists and the unit's
  `IPAddressDeny` is set. Every agent reaches every port on `127.0.0.1` and every abstract
  socket (`threat-model.md`).
- Any other operation that changes an agent, a unit or a setting: `nobby new`, `network`,
  `keys`, `model`, `telemetry on` and `off`, `approvals`, `user set`. Use the `nobby`
  command.
- The output of "Run once now" while the agent runs.
- A time limit for an apply, and a way to end one from the window.
- `--provider` of `nobby adopt`. Use the command.
- Automatic refresh, notifications, a background process, translation, another host.

## Removal

    sudo apt remove nobby-desktop

The package has no configuration file and writes no file outside the user's own XDG
directories.
