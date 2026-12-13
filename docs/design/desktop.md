# `nobby-desktop`: the graphical interface for configuring and managing agents, and JSON output for four commands

Status: proposal for [#78](https://github.com/dendrobates/nobby-agents-harness/issues/78), 2026-12-13, for release 0.8.5. Not built. Decisions 1 to 10 are final; 11
is unresolved. Guide: `desktop.md` (not written). Test record:
`trials/desktop.md` (not written). No test in this note has been run: every statement about
the behavior of release 0.8.4 is from reading the source at commit `abf548f`, and is marked
"from source" where a run must confirm it.

"Owner" is the person who administers the host. "Agent unit" is `agent-NAME.service` in
`/etc/systemd/system`. "Sandbox" is the bubblewrap sandbox that `libexec/sandbox` starts an
agent in. "Client" is a program that runs `nobby` with `--json` and parses its standard
output; `nobby-desktop` is the first.

## Scope of release 0.8.5

`nobby-desktop` is the graphical interface for configuring and managing agents on one
machine. It is a client of the `nobby` command: every operation it offers is a `nobby`
command with the same validation and authorization, and the command line stays complete
without it. Release 0.8.5 has its read-only views and the JSON output they read. An
operation that changes an agent is not in 0.8.5 ("Not implemented").

## Default behavior

The source package builds a third binary package, `nobby-desktop`. It is not a dependency of
`nobby-agents-harness` and nothing recommends it.

With `nobby-desktop` installed, the owner starts `nobby-desktop` from the desktop launcher.
The program:

- runs as the signed-in user, with that user's groups and no other privilege;
- runs `/usr/bin/nobby` with `--json` and displays the result;
- writes no file outside the user's own XDG directories, changes no unit, setting, credential
  or agent, and starts and stops nothing;
- installs no unit, opens no socket, and has no process after its window closes.

With `nobby-desktop` not installed, release 0.8.5 differs from 0.8.4 by the option `--json`
on four commands.

## Behavior of the four commands in release 0.8.4

From source.

| Command | What it reads | Requires | Behavior a client cannot use |
|---|---|---|---|
| `nobby list` | `os.listdir('/etc/systemd/system')`; for each agent the unit file, `/etc/nobby-agents/hosts/AGENT.conf`, `systemctl show -p ActiveState` | Nothing | A directory that cannot be listed gives "There is no agent on this machine", exit status 0. `NETWORK` is `limited` when the allowlist file exists, whether or not the unit has the drop-in `20-hosts.conf` |
| `nobby show AGENT` | Starts `libexec/run-agent AGENT libexec/sandbox-probe`: a transient unit with the agent unit's settings, running the probe as the agent's user | Root | It is not a read: it starts a process as the agent. Its exit status is the probe's. `--all` prints every probe line; without it the `listen` and `abstract` lines are counted |
| `nobby network show AGENT` | `/etc/nobby-agents/hosts/AGENT.conf`; `journalctl -u nobby-host-proxy.service -o cat --since today`, parsed with a regular expression | Read access to the system journal, for the counts | No `--since`. Without journal access `journalctl` prints nothing and the command prints "Today: it requested no host.", exit status 0 |
| `nobby telemetry show AGENT [--since WHEN]` | The journald entries of `nobby-telemetry-proxy.service`, 17 fields of each | Root, `adm` or `systemd-journal`; otherwise exit status 1 | No limit on entries read. The whole `journalctl` output is held in memory. A "run" is one trace: a long-running agent has many per run of its unit |

The grants of an agent unit are parsed by `nobby_harness/unit_file.py` (`grants()`), which
reads the unit file and calls nothing. `nobby approvals` and `nobby telemetry` use it;
`nobby show` does not.

The record of a run that the agent did not write is the run span (`design/run-span.md`):
journald fields `NOBBY_SOURCE=harness`, `SPAN_ERROR_TYPE`, `SPAN_PROCESS_EXIT_CODE`,
`SPAN_NOBBY_MEMORY_PEAK`, `SPAN_NOBBY_CPU_TIME`. `nobby telemetry show` reads the first two
of those five. The harness keeps no other record of a run. systemd keeps the properties of
the last invocation of a unit (`Result`, `ExecMainStatus`, `ExecMainExitTimestamp`,
`InvocationID`, `NRestarts`), which `systemctl show` returns to any user.

`nobby-key-proxy.service` and `nobby-host-proxy.service` write text lines to the journal
(`agent=NAME service=...`, `agent=NAME host=... allowed`). A line has no invocation ID and no
trace id. That is unchanged since release 0.8.1;
[#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) is not built.

## Access of a user who is not root

Not measured. Implementation step 1 measures it on Ubuntu 26.04 and Ubuntu 26.10, desktop
installation, for two accounts: the account the installer creates, and an account in no
supplementary group. The table is the expectation from source and file modes.

| Data | Source | Expected for an account in no supplementary group | Expected for an account in `adm` |
|---|---|---|---|
| Agent names, kind, scheduled or long-running | Unit files, mode 0644 | Readable | Readable |
| Unit state and last invocation | `systemctl show` | Readable | Readable |
| Grants, Unix user, credential names, model services | Unit file | Readable | Readable |
| Egress allowlist | `/etc/nobby-agents/hosts/AGENT.conf`, mode 0644, directory 0755 | Readable | Readable |
| Whether the allowlist is loaded | `systemctl show -p IPAddressDeny` | Readable | Readable |
| Hosts reached, runs, spans | System journal | Not readable | Readable |
| What the sandbox gives the agent, measured | `libexec/sandbox-probe` in a transient unit | Not available | Not available without root |

The Ubuntu desktop installer adds the account it creates to `adm` and `sudo`. That is to be
confirmed in step 1 on both releases.

## JSON output

`--json` is accepted by `nobby list`, `nobby show AGENT`, `nobby network show AGENT` and
`nobby telemetry show AGENT`. On any other command it is a command line error, exit status 2.

| Property | Value |
|---|---|
| Output | One JSON object on standard output, UTF-8, one line, then `\n`. Nothing else on standard output |
| Standard error | Empty on exit status 0. Otherwise one English sentence, the same text as `error.message` |
| Exit status | 0: the document has `status` `ok` or `partial`. 1: the document has `status` `error`. 2: the command line is invalid, and no document is printed |
| `schema` | Integer, 1. Incremented when a key is removed or its type or meaning changes. A key may be added without an increment |
| `nobby` | `nobby_harness.__version__` |
| `generated` | Time the document was produced |
| Time | String, RFC 3339, UTC, suffix `Z`, whole seconds; span times with 9 decimal places |
| Duration | Integer, milliseconds |
| Size | Integer, bytes |
| Absent value | `null`. A key of schema 1 is never omitted |
| Text from an agent | String, control characters `U+0000` to `U+001F` and `U+007F` to `U+009F` replaced with `?`, truncated to 120 characters with a final `...`. A client displays it as literal text |

Each top-level section is an object with `status`:

| `status` | Meaning | Other keys |
|---|---|---|
| `ok` | The source was read. An empty array is a result | The section's keys |
| `unavailable` | The source was not read | `reason`: `permission_denied`, `not_found`, `parse_error`, `command_failed`. The section's other keys are `null` |
| `not_collected` | The command does not collect this in JSON mode | `reason`: `requires_root` |

The document's `status` is `ok` when every section is `ok` or `not_collected`, `partial`
when at least one is `unavailable`, and `error` when the command produced no section.

| `error.code` | Condition |
|---|---|
| `agent_not_found` | No `agent-AGENT.service` in `/etc/systemd/system` |
| `agent_removed` | The unit file was present at the first read and absent at a later one |
| `units_unreadable` | `/etc/systemd/system` cannot be listed. `nobby list --json` only |
| `invalid_since` | `journalctl` rejected the `--since` value |
| `internal` | Any other failure. `error.message` never contains a value read from a credential file or an `Environment=` line |

### `nobby list --json`

`agents`: array ordered by `name`. Each element: `name`, `unit`, `kind` (string or `null`),
`mode` (`scheduled`, `long-running`), `active_state` (systemd's `ActiveState`, or `null`),
`last_result` (systemd's `Result`, or `null`), `last_exit` (time, or `null`), `network`
(`open`, `limited`, `limited_not_loaded`, `unknown`), `telemetry` (`on`, `off`, `partly`,
`none`, `unknown`).

`limited_not_loaded`: the allowlist file exists and the unit's `IPAddressDeny` property is
empty. Text output prints this case as `limited` in 0.8.4; that is a defect, corrected in
the same step.

### `nobby show AGENT --json`

Starts no process as the agent and does not require root.

| Section | Source | Keys |
|---|---|---|
| `agent` | Unit file | `name`, `unit`, `kind`, `mode` |
| `systemd` | `systemctl show` | `active_state`, `sub_state`, `result`, `exit_status`, `invocation_id`, `started`, `exited`, `restarts`, `memory_max`, `timer` (`unit`, `last`, `next`; `null` for a long-running agent) |
| `identity` | Unit file, NSS | `user`, `group`, `uid`, `shared_with` (other agents whose unit names the same `User=`) |
| `grants` | `unit_file.grants()`, `LoadCredential=` lines | `evidence`: `configured`. `paths`: array in the unit's order of `{option, path}`. `models`: array of model service names. `credentials`: array of credential names; never a path or a value. `recognized`: `false` when the unit does not have the form the harness writes, and then `paths` and `models` are `null` |
| `network` | Allowlist file, `systemctl show` | `policy` (as `network` in `list`), `dns` (boolean), `watch_until` (time or `null`), `hosts` (integer, the number of allowlist entries) |
| `telemetry` | `telemetry_cli.status()` | `state` |
| `approvals` | `approve_cli.status()` | `state`, `enforced`: `false` |
| `sandbox_view` | Not collected | `status`: `not_collected`, `reason`: `requires_root` |

`nobby show AGENT` and `nobby show AGENT --all` are unchanged. `--json` with `--all` is exit
status 2.

A document for an agent whose allowlist file has mode 0600:

    {"schema":1,"nobby":"0.8.5","command":"show","generated":"2026-12-13T08:15:02Z","status":"partial",
     "agent":{"status":"ok","name":"my-agent","unit":"agent-my-agent.service","kind":null,"mode":"scheduled"},
     "systemd":{"status":"ok","active_state":"inactive","sub_state":"dead","result":"exit-code","exit_status":1,
       "invocation_id":"5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f","started":"2026-12-13T08:10:00Z","exited":"2026-12-13T08:10:04Z",
       "restarts":0,"memory_max":536870912,
       "timer":{"unit":"agent-my-agent.timer","last":"2026-12-13T08:10:00Z","next":"2026-12-13T09:10:00Z"}},
     "identity":{"status":"ok","user":"_nobby-agent-my-agent","group":"_nobby-agent-my-agent","uid":994,"shared_with":[]},
     "grants":{"status":"ok","evidence":"configured","recognized":true,
       "paths":[{"option":"--ro","path":"/etc/nobby-agents/my-agent"},{"option":"--rw","path":"/var/lib/nobby-agents/my-agent"}],
       "models":["local"],"credentials":[]},
     "network":{"status":"unavailable","reason":"permission_denied","policy":null,"dns":null,"watch_until":null,"hosts":null},
     "telemetry":{"status":"ok","state":"none"},
     "approvals":{"status":"ok","state":"off","enforced":false},
     "sandbox_view":{"status":"not_collected","reason":"requires_root"}}

### `nobby network show AGENT [--since WHEN] --json`

`policy`: section with `policy`, `address`, `dns`, `watch_until`, `hosts` (array of allowlist
entries in file order). `connections`: section with `since`, and `hosts`: array ordered by
host of `{host, allowed, watched, refused, reasons}`. Source: the journal lines of
`nobby-host-proxy.service`. `--since` is added to the text command too; default `today`.
`connections` is `unavailable`, `permission_denied`, for a user who cannot read the system
journal; the text command prints that sentence in place of "it requested no host".

### `nobby telemetry show AGENT [--since WHEN] --json`

`traces`: section with `since`, `truncated` (boolean), `limit` (the limit reached, or
`null`), and `traces`: array, latest first. Each trace: `trace_id`, `started`, `ended`,
`duration`, `failed`, `tokens_in`, `tokens_out`, `spans`.

Each span: `span_id`, `parent_span_id`, `name`, `started`, `ended`, `status` (`ok`, `error`,
`unset`), `message`, `operation`, `error_type`, `tokens_in`, `tokens_out`, `provenance`, and,
on a run span only, `run`: `exit_code`, `result`, `memory_peak`, `cpu_time`, `restarts`,
`trigger`.

| `provenance` | Condition | What it establishes |
|---|---|---|
| `harness` | `NOBBY_SOURCE=harness` | Sent by `libexec/run-span` as UID 0 on `/run/nobby-telemetry/harness.sock` |
| `agent_unit` | `NOBBY_UNIT` is present | Sent by a process in that agent unit. Not that its content is true or complete |
| `unverified` | Neither | Sent on TCP port 4318 by a process in no agent unit |

No other span attribute, no resource attribute, no span event and no `NOBBY_SPAN_JSON` is
returned.

| Limit | Value | On reaching it |
|---|---|---|
| `--since` default in JSON mode | `24 hours ago` | |
| Traces | 100, latest first | `truncated`: `true`, `limit`: `traces` |
| Spans, all traces | 5,000 | The oldest traces are dropped whole. `limit`: `spans` |
| Journal entries read | 50,000, read as a stream from `journalctl --reverse` | Reading stops. `limit`: `entries` |
| Document | 4 MiB | Follows from the limits above and the 120-character text limit |

The text command gets the 50,000-entry limit and prints one line when it is reached.

## `nobby-desktop`

| Property | Value |
|---|---|
| Language and toolkit | Python 3, PyGObject, GTK 4, libadwaita |
| Dependencies | `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `nobby-agents-harness (>= 0.8.5)`. Names and versions to be confirmed on both test targets |
| Source | `desktop/` in this repository. It does not import `nobby_harness` |
| Application ID | `dev.nobbyagents.Desktop` |
| Installed files | `/usr/bin/nobby-desktop`, the Python package, `dev.nobbyagents.Desktop.desktop`, an icon, `dev.nobbyagents.Desktop.metainfo.xml`, `nobby-desktop(1)` |
| Maintainer scripts | None |

### Views

| View | Command | Content |
|---|---|---|
| Agents | `nobby list --json` | One row for each agent: name, kind, mode, `active_state`, `last_result` with `last_exit`, network, telemetry. `active_state` and `last_result` are separate cells |
| Permissions | `nobby show AGENT --json`, `nobby network show AGENT --json` | Groups: Unix user, readable paths, writable paths, model services, credential names, network. Heading: "Configured in the unit". An `unavailable` section shows its reason in place of its rows |
| Activity | `nobby show AGENT --json`, `nobby telemetry show AGENT --json` | The unit's last invocation from systemd, then traces, latest first. Each span row shows its `provenance`. Egress proxy counts are a separate list with its time range, not attached to a trace |

Each view has "Copy command", which copies the text form of the command it ran. Every status
is text; color is additional. Every control has an accessible name. The minimum width is 360
logical pixels.

### Process invocation: one module, `desktop/nobby_desktop/client.py`

| Property | Value |
|---|---|
| Invocation | `Gio.Subprocess` with the argument vector `['/usr/bin/nobby', ...]`. No shell |
| Timeout | 15 s for `list` and `show`, 30 s for `telemetry show`. The process is sent `SIGTERM`, then `SIGKILL` after 2 s |
| Standard output limit | 8 MiB. Beyond it the process is ended and the read fails |
| Refresh | On start, on selection, and on the Refresh action. No timer |
| Selection change during a read | The process is cancelled. A result is applied only when its request serial is the latest for that view |
| Failed refresh | The last successful result stays, with its `generated` time and the failure |
| `schema` greater than 1 | "This version of nobby-desktop does not read the output of nobby VERSION" |
| `/usr/bin/nobby` absent; output that is not one JSON object | One sentence for each, with the command |

## Not enforced

- A grant shown under "Configured in the unit" is what the unit file states. `nobby-desktop`
  does not verify the mount namespace of a running agent.
- `network.policy` `limited` states that the allowlist file exists and the unit's
  `IPAddressDeny` property is set. Every agent reaches every port on `127.0.0.1` and every
  abstract socket (`threat-model.md`).
- A span with `provenance` `agent_unit` is the agent's statement.
- `approvals.enforced` is `false` for every agent.

## Not implemented

- Any operation that changes an agent, a unit or a setting. The first is to be designed in its
  own note: preview, authorization, the `nobby` command that applies it, and the read that
  confirms it.
- `--json` on any other command.
- The measured view of the sandbox (`libexec/sandbox-probe`) in JSON.
- The journal lines of `nobby-key-proxy.service` (decision 9).
- Association of an egress proxy line with a trace.
- A read for a user who cannot read the system journal.
- A connection to another host. `client.py` is the only place a process is started.
- Translation. Every string is English.
- Automatic refresh, notifications, a tray icon, a background process.

## Rejected alternative: a web interface served on a loopback port

Every agent reaches every TCP port on `127.0.0.1` (`direction.md`, "Known weaknesses of the
sandbox today"). A loopback HTTP server that returns grants and telemetry would serve them to
every agent, or would need its own authentication. A GTK process has no listener.

## Design decisions

2026-12-13, by the maintainer:

1. `nobby show AGENT --json` reads the unit file, systemd's properties and the settings
   files, requires no root and starts no process. `sandbox_view` is `not_collected`. A user
   who is not root cannot run the probe, and the grants in the unit are what the owner set.
2. The Activity view has two objects: the unit's last invocation, from systemd, and traces,
   from the telemetry proxy. A run that sent no span is then shown, and a user who cannot
   read the system journal sees the last invocation.
3. Exit status in JSON mode is 0, 1 or 2, as rule 7 of `design/commands.md`. The outcome is
   in `status`, each section's `reason` and `error.code`: a document carries a reason for
   each section, and an exit status cannot.
4. `--json` is accepted by four commands in 0.8.5. A schema is a compatibility commitment,
   and no client reads the others yet. `design/commands.md` keeps `--json` on every `list`
   and `show` as planned.
5. `nobby telemetry show AGENT --json` reads 24 hours by default and at most 100 traces,
   5,000 spans and 50,000 journal entries. A trace is returned whole or not at all. The
   values are to be measured in implementation step 2.
6. A span is returned as the fixed list of keys above, with `message` at 120 characters,
   which `nobby telemetry show` prints in 0.8.4. Other attributes stay in journald and are
   forwarded to a backend unchanged.
7. Python, PyGObject, GTK 4 and libadwaita: the default desktop of Ubuntu and of Fedora is
   GNOME, the harness is Python, and a Launchpad build has no network access for a compiled
   language's dependencies. `nobby-desktop` uses no interface of the harness except
   `nobby --json`, so a rewrite in another language changes no command and no schema. A
   rewrite of parts of the project in Rust is not considered before release 1.0.
8. The package and the command are `nobby-desktop`, the source directory is `desktop/`, and
   the application ID is `dev.nobbyagents.Desktop`.
9. The journal lines of `nobby-key-proxy.service` are not shown in 0.8.5. They are shown
   when [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) sends them as
   spans in the agent's trace, through `nobby telemetry show AGENT --json` with `provenance`
   `harness`. A count for each agent would be replaced by that.
10. `direction.md` gains a design decision: `nobby-desktop` is the graphical interface for
    configuring and managing agents on one machine, a separate, optional package and a
    client of `nobby` that holds no state and runs no service. The decision "No dashboard in
    the core" is unchanged: `nobby-desktop` displays no chart of telemetry. The repository
    does not call it a control plane, because `README.md` and `direction.md` use that term
    for a service Nobby does not run.

## Unresolved design decisions

| # | Question | Recommendation | Alternative |
|---|---|---|---|
| 11 | A user who cannot read the system journal | No new read in 0.8.5. The section is `unavailable`, and the guide names the groups `adm` and `systemd-journal`. To be decided after the measurement of implementation step 1 | A group with a read of the entries of `nobby-telemetry-proxy.service` only |

## Implementation steps

1. Access measurement on both test targets, two accounts; the JSON schemas as tested
   fixtures; `trials/desktop.md` begun. No code in `nobby_harness`.
2. `--json` on the four commands; the corrections to the text commands named above
   (`limited_not_loaded`, the unreadable journal in `nobby network show`, an unreadable unit
   directory in `nobby list`, the entry limit). Demonstrated in a virtual machine with no
   graphical session.
3. `desktop/`: `client.py`, the window, the Agents view. Offline tests of `client.py` against
   fixtures, with no import of `gi`.
4. Permissions and Activity.
5. The package `nobby-desktop`, lintian, install, upgrade from released 0.8.4, removal, a
   harness-only install. `desktop.md`, `nobby-desktop(1)`, release notes.

## Test coverage

Nothing is tested.
