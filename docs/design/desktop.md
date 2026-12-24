# `nobby-desktop`: the graphical interface for configuring and managing agents, and JSON output for four commands

Status: proposal for [#78](https://github.com/dendrobates/nobby-agents-harness/issues/78), 2026-12-13, for release 0.8.5. Implementation steps 1 to 4 are built: `desktop/` has the process invocation, the window and the Agents, Permissions and Activity views. Step 5, the package `nobby-desktop`, is built, and was installed, run and removed on both test targets. Decisions 1 to 15 are final. Guide: `desktop.md`. Test record:
`trials/desktop.md`. The section "Behavior of the four commands
in release 0.8.4" is from reading the source at commit `abf548f`; "Access of a user who is
not root" is measured.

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
| `nobby telemetry show AGENT [--since WHEN]` | The journald entries of `nobby-telemetry-proxy.service`, 17 fields of each | Root, `adm` or `systemd-journal`; otherwise exit status 1 | No limit on entries read. The whole `journalctl` output is held in memory. A "run" is one trace: a daemon agent has many per run of its unit |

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

Measured on 2026-12-13 in two virtual machines, Ubuntu 26.04.1 (systemd 259) and Ubuntu
26.10 (systemd 261), with released 0.8.4 (`trials/desktop.md`). The results were the same on
both.

| Data | Source | An account in neither `adm` nor `systemd-journal` | An account in `adm` |
|---|---|---|---|
| Agent names, kind, scheduled or a daemon | Unit files, mode 0644 | Read | Read |
| Unit state and last invocation: `ActiveState`, `Result`, `ExecMainStatus`, `InvocationID`, `ExecMainExitTimestamp` | `systemctl show` | Read | Read |
| Grants, Unix user, credential names, model services | Unit file | Read | Read |
| Egress allowlist | `/etc/nobby-agents/hosts/AGENT.conf`, mode 0644 | Read | Read |
| Whether the allowlist is loaded | `systemctl show -p IPAddressDeny` | Read | Read |
| Hosts reached, traces, spans | System journal, ACL `group:adm:r--`, group `systemd-journal` | Not read | Read |
| What the sandbox gives the agent, measured | `libexec/sandbox-probe` in a transient unit | Exit status 2 | Exit status 2: root only |

- Membership in `sudo` alone gives no read of the system journal.
- The `InvocationID` that `systemctl show` gives every account is the trace id of the run
  span, so the last invocation and its trace are the same run by identifier.
- `nobby show AGENT`, run by an account that is not root, prints
  `nobby run: no unit agent-AGENT.service` for a unit that exists.
- `nobby network show AGENT`, run by an account that cannot read the system journal, printed
  `Today: it requested no host.` with exit status 0 while the journal held a line for the
  agent.

On one machine installed from an Ubuntu 26.04 desktop image, the account created at
installation is a member of `adm`. Not measured: an Ubuntu 26.10 desktop installation.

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
`mode` (`daemon`, `scheduled`, `triggered`, `manual`, or `null` when systemd did not answer),
`stays` (`true` for `daemon`), `triggers` (array of the units that start it), `sandboxed`;
each of these four is `null` when it is not known (`design/agent-configuration.md`),
`evidence` (`differ`: array of the names of the facts whose loaded value is not the one the
running agent started with; `compared`: how many facts were compared; `not_compared`: the reason when the agent runs and
none was, such as `only root reads the start record`, else `null`; `files_read_by_systemd`:
`false` when systemd reports unit files it has not read, `null` when it did not answer), `active_state` (systemd's `ActiveState`, or `null`),
`last_result` and `last_exit` (as `result` and `exited` of `nobby show AGENT --json`), `network`
(`open`, `limited`, `limited_not_loaded`, `unknown`), `telemetry` (`on`, `off`, `partly`,
`none`, `unknown`), `spans` (`all`, `harness`, `none`: as in `nobby show AGENT --json`).

`limited_not_loaded`: the allowlist file exists and the unit's `IPAddressDeny` property is
empty. Text output prints this case as `limited` in 0.8.4; that is a defect, corrected in
the same step.

### `nobby show AGENT --json`

Starts no process as the agent and does not require root.

| Section | Source | Keys |
|---|---|---|
| `agent` | Unit file, and what systemd has loaded | `name`, `unit`, `kind`. `mode`, `stays`, `triggers`, `sandboxed`: as in `nobby list --json`. `timer_not_started`: the path of `agent-NAME.timer` when the file exists and no timer starts the unit, else `null`. `notes`: array of `{key, text}`, the sentences `nobby show AGENT` prints for a timer that is not started and a unit that runs no sandbox. `unit_file`: the file systemd uses. `other_unit_files`: array of the paths of `agent-NAME.service` and `agent-NAME.timer` in other directories of systemd's search path, for an agent whose unit is in `/etc/systemd/system`; `nobby remove` refuses an agent for which it is not empty (`design/unit-location.md`) |
| `facts` | systemd over D-Bus, the start record, and the kernel (`design/agent-configuration.md`) | `running`, `invocation`, `started_by` (what systemd states started the running invocation: `unit` and the trigger's own keys; `{}` when it names none; `null` when not running). `facts`: an object with the keys `command`, `how`, `user`, `no_new_privileges`, `memory_max`, `network`, `paths`, `namespaces`, `environment`, `credentials`, `settings`. Each has `loaded`, `started` and `in_force`, each `{value, source, at}`, or `{status: "not_observable"}`, or `{status: "absent", why}`; `agree` (`true`, `false`, or `null` with `why`); `differ` (array of pairs of kinds); and where they apply `applied`, `in_force_not_compared`, `other_writable`, `not_as_granted`. `said`: array of `{key, text}`, what `nobby show AGENT` prints of the evidence; the last has the key `summary`. As a user who is not root, `started` is `absent` and so are the namespaces and the network in force |
| `declared` | The unit's files | `unit`, `drop_ins`, `files` (array of `{path, changed}`), `packaged` (the unit file when a package installed it, else `null`), `read_by_systemd` (`false` when systemd reports unit files it has not read) |
| `systemd` | `systemctl show --timestamp=unix` | `active_state`, `sub_state`, `result`, `exit_status`, `invocation_id`, `started`, `exited`, `restarts`, `memory_max`, `timer` (`unit`, `active_state`, `last`, `next`; `null` for a daemon agent) |
| `identity` | `systemctl show`, else the unit files; NSS | `user` and `group`: the ones the agent runs as. `uid`. `shared_with`: the other agents that run as that user. `source`: `systemd`, its answer for the loaded unit, or `unit_files`, when it gave none. `unit_file_user`: the `User=` of the unit file when it is another, else `null`. `set_in`: the drop-ins that assign `User=` or `Group=`. `needs_reload`: systemd reports that the unit's files changed since it loaded them (`design/agent-identity.md`, decision 35) |
| `grants` | `unit_file.grants()`, `LoadCredential=` lines | `evidence`: `configured`. `paths`: array in the unit's order of `{option, path}`. `models`: array of model service names. `credentials`: array of credential names; never a path or a value. `recognized`: `false` when the unit does not have the form the harness writes, and then `paths` and `models` are `null` |
| `network` | Allowlist file, `systemctl show` | `policy` (as `network` in `list`), `dns` (boolean), `watch_until` (time or `null`), `hosts` (integer, the number of allowlist entries) |
| `telemetry` | `telemetry_cli.status()`, `telemetry_read.spans_of()` | `state`. `spans`: `all`, `harness` (the unit sets `NOBBY_OTEL=harness`) or `none` (`NOBBY_OTEL=off`). `spans_set_in`: the path of the unit file or drop-in whose assignment takes effect, or `null` (`docs/telemetry.md`, "What `NOBBY_OTEL` in an agent unit leaves") |
| `approvals` | `approve_cli.status()` | `state`, `enforced`: `false` |
| `sandbox_view` | Not collected | `status`: `not_collected`, `reason`: `requires_root` |

- `result` is systemd's `Result`. systemd reports `success` for a unit that never ran and for
  one that is running, so `success` is returned only when `exited` is not `null`; any other
  value is returned as it is.
- The section is the last invocation of `agent-AGENT.service`. `nobby run AGENT` starts a
  transient unit, which is not that unit: its run is in no key of this section, and its run
  span is a trace of `nobby telemetry show AGENT --json`.
- `timer.active_state` is `inactive` for a timer that is not started: `nobby new` writes the
  timer and does not enable it.

`nobby show AGENT`, run as root, and `nobby show AGENT --all` are unchanged. Run by a user
who is not root, `nobby show AGENT` prints its first six lines, states on standard error
that the probe requires root, and exits with status 1
([#79](https://github.com/dendrobates/nobby-agents-harness/issues/79)). `--json` with
`--all` is exit status 2.

A document for an agent whose allowlist file has mode 0600:

    {"schema":1,"nobby":"0.8.5","command":"show","generated":"2026-12-13T08:15:02Z","status":"partial",
     "agent":{"status":"ok","name":"my-agent","unit":"agent-my-agent.service","kind":null,"mode":"scheduled"},
     "systemd":{"status":"ok","active_state":"inactive","sub_state":"dead","result":"exit-code","exit_status":1,
       "invocation_id":"5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f","started":"2026-12-13T08:10:00Z","exited":"2026-12-13T08:10:04Z",
       "restarts":0,"memory_max":536870912,
       "timer":{"unit":"agent-my-agent.timer","active_state":"active","last":"2026-12-13T08:10:00Z","next":"2026-12-13T09:10:00Z"}},
     "identity":{"status":"ok","user":"_nobby-agent-my-agent","group":"_nobby-agent-my-agent","uid":994,"shared_with":[]},
     "grants":{"status":"ok","evidence":"configured","recognized":true,
       "paths":[{"option":"--ro","path":"/etc/nobby-agents/my-agent"},{"option":"--rw","path":"/var/lib/nobby-agents/my-agent"}],
       "models":["local"],"credentials":[]},
     "network":{"status":"unavailable","reason":"permission_denied","policy":null,"dns":null,"watch_until":null,"hosts":null},
     "telemetry":{"status":"ok","state":"none","spans":"all","spans_set_in":null},
     "approvals":{"status":"ok","state":"off","enforced":false},
     "sandbox_view":{"status":"not_collected","reason":"requires_root"}}

### `nobby network show AGENT [--since WHEN] --json`

`policy`: section with `policy`, `address`, `dns`, `watch_until`, `hosts` (array of allowlist
entries in file order). `connections`: section with `since`, and `hosts`: array ordered by
host of `{host, allowed, watched, refused, reasons}`. Source: the journal lines of
`nobby-host-proxy.service`. `--since` is added to the text command too; default `today`.
`connections` is `unavailable`, `permission_denied`, for a user who cannot read the system
journal; the text command then prints the allowlist and one sentence in place of the counts,
with exit status 0 ([#80](https://github.com/dendrobates/nobby-agents-harness/issues/80)).

A row with `host` `-` counts connections that `nobby-host-proxy.service` refused before a
request was read. With the reason `unidentified` the unit of the peer was not determined,
and any process that reaches the agent's address can cause it
([#81](https://github.com/dendrobates/nobby-agents-harness/issues/81)): a client labels that
row as not attributed to the agent.

### `nobby telemetry show AGENT [--since WHEN] --json`

`telemetry_proxy`: section with `unit` (`nobby-telemetry-proxy.service`), `active_state`
(`ActiveState` as systemd reports it), `port` (the TCP port agents send to),
`port_listening` and `port_held_by`. `port_listening` is `null` when `active_state` is
`active`; otherwise `true` or `false`: whether a program listens on the port, as `ss`
reports. `port_held_by` is that program's name, or `null` when none listens or the user
cannot see its name. The section is `unavailable`, `command_failed`, when systemd did not
answer. It is read from systemd and `ss`, not from the journal, and is present when `traces`
is `unavailable`. Added in release 0.8.6 with `schema` unchanged
([#84](https://github.com/dendrobates/nobby-agents-harness/issues/84)): an empty `traces`
array with status `ok` states what the journal holds, and this section states whether a span
sent now is stored.

`totals`: section with `since`, `tokens_in`, `tokens_out` and `truncated` (boolean). The
two counts are the agent's tokens for the time read, each model call counted once
(`design/proxy-spans.md`): the numbers `nobby telemetry list` prints for the agent and the
same `--since`. They are of every journal entry read, before the limits on traces and spans
below are applied. `truncated` is `true` when the limit on journal entries was reached.

`traces`: section with `since`, `truncated` (boolean), `limit` (the limit reached, or
`null`), and `traces`: array, latest first. Each trace: `trace_id`, `started`, `ended`,
`duration`, `failed`, `tokens_in`, `tokens_out`, `spans`, and from release 0.8.6 `displaced`:
the number of stored spans not in `spans` because the harness sent a span with the same span
ID (`telemetry.md`, "Read stored spans"), and `spans_left_out`: the number of the trace's
spans not in `spans` because the trace alone has more than the limit of spans, else 0. The
other keys of such a trace (`started`, `ended`, `duration`, `failed`, the tokens) are of
all its spans. A span in `spans` can then name a `parent_span_id` that is not in `spans`.

Each span: `span_id`, `parent_span_id`, `name`, `started`, `ended`, `status` (`ok`, `error`,
`unset`), `message`, `operation`, `error_type`, `tokens_in`, `tokens_out`, `provenance`,
`sender`, `server_address`, `server_port`, `run_id`, and, on a run span only, `run`: `exit_code`,
`result`, `memory_peak`, `cpu_time`, `restarts`, `trigger`. `server_address` and `server_port`
are `null` on a span that has no such attribute; `nobby-key-proxy.service` and
`nobby-host-proxy.service` send them (`design/proxy-spans.md`). `run_id` is the journald field
`NOBBY_RUN_ID`, which the telemetry proxy writes from the kernel for a span from an agent
unit. For a span the harness sent on its own socket it is the span's attribute
`nobby.run_id`. Otherwise it is `null`: what a span from an agent's process states as its
run ID is not used.

`proxy_spans`: section with `truncated` (boolean) and `spans`: array, latest first, at most
500. Each is a span object with `trace_id`: a span that one of those two services sent and
that is the only span of its trace, which is each request of a daemon agent. Such a
span is not among `traces`. A span of either service in a trace with other spans is in that
trace.

`tokens_in` and `tokens_out` of a trace are the sums of what its own spans state, other
than `invoke_agent` spans. A model call that has the agent's span and the key proxy's span
in one trace is in that sum twice. The sum of the traces and of `proxy_spans` is therefore
not the agent's tokens; `totals` is.

| `provenance` | Condition | What it establishes |
|---|---|---|
| `harness` | `NOBBY_SOURCE=harness` | Sent on `/run/nobby-telemetry/harness.sock` by `libexec/run-span` as UID 0, by `nobby-key-proxy.service` or by `nobby-host-proxy.service` |
| `agent_unit` | `NOBBY_UNIT` is present | Sent by a process in that agent unit. Not that its content is true or complete |
| `unverified` | Neither | Sent on TCP port 4318 by a process in no agent unit |

| `sender` | Condition, on a span with `provenance` `harness` | Sent by |
|---|---|---|
| `run_span` | `gen_ai.operation.name` is `invoke_agent` | `libexec/run-span` |
| `key_proxy` | The span has `url.path` | `nobby-key-proxy.service` |
| `egress_proxy` | The span has `nobby.network.verdict` | `nobby-host-proxy.service` |
| `null` | None of those, or `provenance` is not `harness` | |

`nobby telemetry show AGENT` prints `sent by the harness` for `run_span` and for `null` with
`provenance` `harness`, `sent by the key proxy` and `sent by the egress proxy`.

No other span attribute, no resource attribute, no span event and no `NOBBY_SPAN_JSON` is
returned.

| Limit | Value | On reaching it |
|---|---|---|
| `--since` default in JSON mode | `24 hours ago` | |
| Traces | 100, latest first | `truncated`: `true`, `limit`: `traces` |
| Spans, all traces | 5,000 | The oldest traces are dropped whole. `limit`: `spans`. When the one trace that is left has more, its latest spans are returned with the run span the harness sent and its first root span, and its `spans_left_out` is the number not returned ([#96](https://github.com/dendrobates/nobby-agents-harness/issues/96)) |
| Spans in `proxy_spans` | 500, latest first, counted among the 5,000 | `proxy_spans.truncated`: `true` |
| Journal entries read | 50,000 of the agent named (`journalctl NOBBY_AGENT=AGENT --reverse`, read as a stream) | Reading stops. `limit`: `entries`. A trace is then returned only when its root span was read and began at or after the time of the earliest entry read |
| Document | 4 MiB | Follows from the limits above and the 120-character text limit |

`nobby telemetry show AGENT` reads the entries of the agent named, in both forms: with the
limit applied to the entries of every agent, 100,000 entries of two other agents removed an
agent's two traces from the result (`trials/desktop.md`). The text commands
`nobby telemetry list` and `show` get the 50,000-entry limit and print one line when it is
reached. Measured with 44,300 stored spans of one agent: 1.3 s and 141 MiB maximum resident
set for `show AGENT --json`, a document of 1.5 MiB.

## `nobby-desktop`

| Property | Value |
|---|---|
| Language and toolkit | Python 3, PyGObject, GTK 4, libadwaita |
| Dependencies | `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1 (>= 1.9)`, `nobby-agents-harness (>= 0.8.5)`. In the archive: PyGObject 3.56.2, GTK 4.22.4 and libadwaita 1.9.1 on Ubuntu 26.04.1; 3.57.1, 4.24.1 and 1.10.0 on Ubuntu 26.10 (`trials/desktop.md`) |
| Source | `desktop/` in this repository. It does not import `nobby_harness` |
| Application ID | `dev.nobbyagents.Desktop` |
| Installed files | `/usr/share/nobby-desktop/nobby_desktop/` (the Python package) and `/usr/share/nobby-desktop/bin/nobby-desktop`, with `/usr/bin/nobby-desktop` a symbolic link to the latter; `/usr/share/applications/dev.nobbyagents.Desktop.desktop`; `/usr/share/metainfo/dev.nobbyagents.Desktop.metainfo.xml`; `dev.nobbyagents.Desktop.svg` under `/usr/share/icons/hicolor/scalable/apps` and `dev.nobbyagents.Desktop-symbolic.svg` under `/usr/share/icons/hicolor/symbolic/apps`; `nobby-desktop(1)` |
| Python package location | A private directory, not `dist-packages`: Debian Python Policy places the modules of an application that no other package imports there. The launcher adds the directory beside its own real path to `sys.path` |
| Maintainer scripts | None written in `packaging/debian`. `dh_python3` generates the `postinst` and `prerm` that byte-compile the modules and remove the byte-compiled files |

### Views

| View | Command | Content |
|---|---|---|
| Agents | `nobby list --json` | One row for each agent: name, kind, mode, `active_state`, `last_result` with `last_exit`, network, telemetry. `active_state` and `last_result` are separate cells |
| Permissions | `nobby show AGENT --json`, `nobby network show AGENT --json` | Groups: Unix user, readable paths, writable paths, model services, credential names, network. Heading: "Configured in the unit". An `unavailable` section shows its reason in place of its rows |
| Activity | `nobby show AGENT --json`, `nobby telemetry show AGENT --json`, `nobby network show AGENT --json` | The unit's last invocation from systemd; `totals`; traces, latest first; `proxy_spans` by run ID; then the egress proxy's counts for each host with their time range, not attached to a trace. Each span line states who sent it. A row above Tokens states `NOBBY_OTEL=harness` or `NOBBY_OTEL=off` in the unit, with the file |

Each view has "Copy command", which copies the text form of each command it ran, one on each line. Every status
is text; color is additional. Every control has an accessible name. The minimum width is 360
logical pixels.

Built in implementation step 3, the Agents view:

- Each agent is one row of a list: its name, its kind and mode, and four cells with a
  title each, `State`, `Last result`, `Network` and `Telemetry`. The cells wrap to more
  lines in a narrow window, and each has one width in every row.
- `active_state` `null` is shown as `not loaded`. `last_result` `null` is shown as "none
  yet: the unit has not exited" when `active_state` is `active`, `activating` or
  `reloading`, and as `no run recorded` otherwise, in this view and in Activity.
- `limited_not_loaded` is shown as `limited, not loaded`. A value that is absent or of another type
  is shown as `unknown`, and a word this version does not know as itself.
- `State` is green for `active` and red for `failed`; `Last result` is green for `success`
  and red for any other result. The word is shown in every case.
- A row's accessible name is the row as one sentence.
- Before the first result: "Reading the agents". No agent: "There is no agent on this
  machine". A failure with no earlier result: "The agents were not read" and the failure's
  sentence.
- Under the rows: the time the document was generated, in UTC, and the version of `nobby`.
- A value of a document is set as text and never as markup.

Built in implementation step 4, selection and the Permissions and Activity views:

- Activating an agent's row (Enter, Space or a click) opens that agent's page: its name, a
  switcher between Permissions and Activity, Refresh, "Copy command" and a control that goes
  back to the agents. The three commands are started together. Going back, or selecting
  another agent, ends those still running.
- Each of the three results is displayed when it arrives. Until then its part of a view
  says "Reading." A command that failed gives its sentence in place of its part. A command
  that fails on Refresh leaves its last document displayed, and a banner states the failure.
- Permissions, under the heading "Configured in the unit": `Unix user` (user, group, UID,
  and the other agents with that user), `Readable paths` (`--ro`), `Writable paths`
  (`--rw`), `Other sandbox options` when the unit has one, `Model services`, `Credential
  names`, `Network` (policy, DNS, the end of a watch) and `Allowed hosts`. A group with no
  entry shows `None`. A unit that is not in the form the harness writes states that under
  the two path groups and `Model services`.
- Activity, in this order:
  1. `Last invocation of UNIT`: state, result with exit status, started, exited, restarts
     when not 0, invocation ID, the timer's state and next run. For a unit that is running:
     "none yet: the unit has not exited".
  2. `Tokens`: `totals` as one sentence, "N tokens in, M out since WHEN. Each model call is
     counted once."
  3. `Traces since WHEN`: one row for each trace with the time it began, its duration,
     `failed` or `not failed`, "its spans state N in, M out" and the trace ID. A row opens
     to the trace's spans, each a line indented under its parent: name, duration,
     `failed: ERROR`, tokens, and who sent it. The first trace is open. The lines of a
     trace are built when it is first opened.
  4. The spans of `proxy_spans`, under one title for each run ID, in the document's order,
     each line beginning with its time.
  5. `Connections through the egress proxy since WHEN`: for each host its allowed, watched
     and refused counts and the reasons. The row with host `-` is titled "Refused before a
     request was read", with "not attributed to the agent" for the reason `unidentified`.
- Who sent a span: `sent by the harness` (`sender` `run_span`), `sent by the key proxy`,
  `sent by the egress proxy`, `sent by the agent's unit` (`provenance` `agent_unit`),
  `sender not verified` (`unverified`). A document with no `sender` key is labelled from
  `provenance`.
- The egress proxy's span is shown as `CONNECT HOST:PORT`.
- Under each view: the time its first document was generated and the version of `nobby`.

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
| An error document | The failure is the document's `error.code` and `error.message` |
| A document whose `command` is not the command run, or whose `status` is not `ok`, `partial` or `error` | Treated as output that is not one JSON object |
| The name of an agent | Given to `nobby` only when it matches `[a-z0-9][a-z0-9-]*`, so that a name is never read as an option |
| Text of a document in a message | No control character, at most 300 characters |

Since release 0.8.6 the module also starts the apply of a change (`desktop-operations.md`),
a privileged request:

| Property | Value |
|---|---|
| Invocation | `Gio.Subprocess` with `['/usr/bin/pkexec', '/usr/bin/nobby', ...]`. No shell |
| Timeout | None. The process is not sent a signal by a newer request, by a closed view or by time: it runs as `root`, and a change ended part-way is worse than one that is late |
| Number in progress | One. A second is not started |
| Standard error | Read. The last 64 KiB are kept and shown, with each control character replaced |
| A pipe held open after the exit, by a process the command started | The result is given 1 s after the exit |
| Exit status 126 or 127 with no document | The failures `not_authorized` and `no_authorization` |
| A value given as an option | Text with no control character that is not empty and does not begin with `-` |

`client.py` has two parts. `request()`, `text_form()` and `interpret()` use the Python
standard library only and are tested with no display and no import of `gi`
(`tests/test_desktop_client.py`). `Runner` starts the process with `Gio.Subprocess` and
imports `gi` when it is constructed (`tests/test_desktop_runner.py`, skipped where PyGObject
is not installed). `desktop/nobby_desktop/documents.py` turns a document into the text a view
shows, with the standard library only. `app.py` is the window.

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
- A run made with `nobby run AGENT` in the `systemd` section of `nobby show AGENT --json`.
- Handling of a reader that closes standard output before the document is written: the
  command ends with a Python traceback.
- The journal lines of `nobby-key-proxy.service` (decision 9). Since
  [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) the key proxy and the
  egress proxy send spans, which `nobby telemetry show AGENT --json` returns and the Activity
  view displays.
- Association of an egress proxy line with a trace.
- A read of traces or of egress proxy counts for a user who cannot read the system journal
  (decision 11).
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
   values are to be measured in implementation step 2. Changed on 2026-12-22 by the
   maintainer ([#96](https://github.com/dendrobates/nobby-agents-harness/issues/96)): a trace that alone has more spans than the limit was returned
   whole, so the limit did not hold, and `nobby-desktop`, which reads 8 MiB of a command's
   output, could show nothing for such an agent. It is returned with its latest spans, the
   run span the harness sent and its first root span, and `spans_left_out`. The alternative,
   a document read in pages, needs a new contract of the command and is not built. Every
   span of a trace stays in the journal: `journalctl NOBBY_TRACE_ID=ID`.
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

11. A user who cannot read the system journal gets no new read in 0.8.5. The sections whose
    source is the system journal are `unavailable` with `permission_denied`, and the guide
    names the groups `adm` and `systemd-journal`. Measured in implementation step 1: such an
    account reads the agents, the grants, the network policy and the result of the last
    invocation, and the account of a desktop installation of Ubuntu 26.04 is a member of
    `adm`. A read of the entries of `nobby-telemetry-proxy.service` alone needs a privileged
    helper or a second copy of the spans.

2026-12-19, by the maintainer, after
[#13](https://github.com/dendrobates/nobby-agents-harness/issues/13):

12. The Activity view shows the spans of `proxy_spans` as a second list under the traces,
    grouped by run ID, as `nobby telemetry show AGENT` prints them. A daemon agent's
    requests are each a trace of one span, and 500 such rows among the traces would hide
    the agent's own traces.
13. `nobby` reports one counted total. `nobby telemetry show AGENT --json` has `totals`,
    with each model call counted once, and a trace's `tokens_in` and `tokens_out` are what
    its own spans state. A client that sums rows cannot count once: the two spans of one
    call can be in different sections of the document. The window shows the total once and
    labels a trace's numbers as what its spans state.
14. A span the harness sent names the component that sent it: the JSON key `sender`, and
    the words `sent by the harness`, `sent by the key proxy` and `sent by the egress proxy`
    in the window and in `nobby telemetry show AGENT`. The three establish different
    things: that the unit ran and how it ended, that a request reached a model service and
    what the response stated, and that a connection was made or refused. No span attribute
    is added.

2026-12-20, by the maintainer:

15. The icon of `nobby-desktop` is the letter N drawn as two spans joined by a parent
    link, with a node at each end, in `desktop/data`: one full-color SVG and one symbolic
    SVG. A stock theme icon would show the application as a generic system tool.

## Implementation steps

1. Access measurement on both test targets; `trials/desktop.md` begun. No code in
   `nobby_harness`. Run.
2. `--json` on the four commands; the corrections to the text commands named above
   (`limited_not_loaded`, the unreadable journal in `nobby network show`, an unreadable unit
   directory in `nobby list`, the entry limit). Built: `nobby_harness/json_document.py`,
   `nobby_harness/agent_state.py`, and changes to `agent_cli.py`, `hosts_cli.py`,
   `telemetry_read.py`, `keys_cli.py`, `journal.py` and `cli.py`. Run in two virtual machines
   with no graphical session.
3. `desktop/`: `client.py`, the window, the Agents view. Offline tests of `client.py` against
   fixtures, with no import of `gi`. Built: `desktop/nobby_desktop/client.py`,
   `documents.py`, `app.py` and `desktop/bin/nobby-desktop`. Nothing is packaged.
4. Selection, Permissions and Activity, with decisions 12 to 14. Built: `permissions()` and
   `activity()` in `desktop/nobby_desktop/documents.py`, the agent's page in `app.py`, and
   `totals` and `sender` in `nobby_harness/telemetry_read.py`. Nothing is packaged.
5. The package `nobby-desktop`, lintian, install, upgrade from released 0.8.4, removal, a
   harness-only install. `desktop.md`, `nobby-desktop(1)`, release notes. Written:
   the stanza in `packaging/debian/control`, `nobby-desktop.install`, `.links` and
   `.manpages`, `nobby-desktop.1`, `desktop/data` (the desktop entry, the AppStream
   metainfo and the two icons), `docs/desktop.md` and `tests/test_desktop_package.py`.
   Run on both test targets from packages built of commit `3ef5249`
   (`trials/desktop.md`).

## Test coverage

Run on 2026-12-13 in two virtual machines, Ubuntu 26.04.1 (systemd 259) and Ubuntu 26.10
(systemd 261), with released 0.8.4 (`trials/desktop.md`): the four text commands, `systemctl
show` and the files they read, as root and as three accounts; the candidate versions of the
three dependencies.

Run on 2026-12-13 in the same two virtual machines, with the changed modules of
implementation step 2 copied over the installed 0.8.4 package (`trials/desktop.md`): the
four commands with `--json` as root and as the three accounts, each output parsed as one
JSON document; the text commands; an allowlist whose drop-in was removed; 660 traces of 100
spans for the limits.

Covered by offline tests (`tests/test_json_document.py`, `tests/test_agent_state.py`, and
tests added to `tests/test_hosts_cli.py`, `tests/test_telemetry_read.py` and
`tests/test_keys_cli.py`), run as root and as a user who is not root: every key of the four
documents, each section status, each error code, the three limits, text with control
characters and markup, and a marker string in an `Environment=` line, in a `LoadCredential=`
path and in span attributes that is in no output.

Run on 2026-12-19 on the machine that holds the clone, Ubuntu 26.04.1, with PyGObject
3.56.2, GTK 4.22.4 and libadwaita 1.9.1 (`trials/desktop.md`): the window under a virtual
X display with the Cairo renderer, with a stub for `/usr/bin/nobby`, saved as an image
in six states: four agents at 750 and at 350 logical pixels wide, no agent, an error
document, `nobby` absent, and a failed refresh after a successful one.

Covered by offline tests (`tests/test_desktop_client.py`, 17 tests, no display and no `gi`;
`tests/test_desktop_runner.py`, 9 tests with `Gio.Subprocess` and no display): each command's
argument vector; a command or a name that is refused; every outcome of a process, with its
sentence; text with control characters and markup; the cells of a row; a process that does
not finish, one that ignores `SIGTERM`, output past the limit, a newer request for the same
view; and that no file of `desktop/` imports `nobby_harness`.

Run on 2026-12-19 on the same machine for implementation step 4 (`trials/desktop.md`): the
window with a stub that prints the four documents, an agent's row activated by the
program, saved as an image in five states: Permissions of a scheduled agent; Activity of a
scheduled agent with two traces at 750 and at 350 logical pixels wide; Activity of a daemon
agent with five spans in `proxy_spans`; and Activity with the three journal sections
`unavailable`.

Run on 2026-12-20 in a virtual machine, Ubuntu 26.04, with a test build of 0.8.5 and the
`telemetry_read.py` of commit `55b38d1` copied over it, on the spans stored by Hermes Agent
and OpenClaw through hosted model services (`trials/desktop.md`): `totals` equal to what
`nobby telemetry list` prints for both agents; `sender` on every span with `provenance`
`harness`; the three labels in the text of `nobby telemetry show`; and `client.py` and
`documents.py`, with no window, reading the installed `/usr/bin/nobby` as root and as an
account that cannot read the system journal.

Covered by offline tests of step 4 (`tests/test_desktop_client.py`, 18 more tests;
`tests/test_telemetry_read.py`, 4 more): each group of Permissions; each part of Activity;
a section not read, a command that failed and one that has not finished; the label for each
`sender` and `provenance`; spans whose parents form a cycle; documents of no expected form;
`totals` equal to what `nobby telemetry list` prints, also when the traces and spans
returned are cut; and `sender` for each of the three components and for a span of none.

Run on 2026-12-20 in two new virtual machines, Ubuntu 26.04.1 (systemd 259) and Ubuntu
26.10 (systemd 261), with packages built of commit `3ef5249`, for which lintian printed no
error and no warning (`trials/desktop.md`). The results were the same on both: the upgrade
of the two harness packages from release 0.8.4.1 with `nobby-desktop` not installed; the
install of `nobby-desktop`, with GTK 4.22.4 and libadwaita 1.9.1 on the first and GTK
4.24.1 and libadwaita 1.10.0 on the second; its installed files; `desktop-file-validate`
and `appstreamcli validate`; the installed command under a virtual X display as an account
in no supplementary group; the installed window reading the installed `/usr/bin/nobby`, as
that account and as root, saved as images of the three views; removal, and purge from the
installed state, after which no file named for the package was on the machine.

Covered by offline tests of step 5 (`tests/test_desktop_package.py`, 7 tests): each source
of the install list; the launcher through the symbolic link; the control stanza; the
desktop entry, the metainfo and the two icons as documents; and the commands, views and
limits the guide and the man page name.

Not tested:

- `nobby-desktop` in a GNOME session, with a Wayland compositor, a screen reader, a keyboard
  or a pointer. The images show layout only. Refresh by key, "Copy command", the clipboard,
  going back from an agent's page, opening a second trace and the switch between
  Permissions and Activity by input were not exercised. No test file constructs the window.
- The launcher entry and the icon as GNOME Shell and GNOME Software display them. The icon
  was found in the icon theme by its name.
- A desktop installation of either release: the machines were made from cloud images, with
  GTK installed as a dependency of the package.
- An upgrade of `nobby-desktop` from an earlier version of itself: there is none.
- `agent_removed` on a real machine; it is covered by an offline test.
- An agent of a kind with a telemetry plugin, with a key proxy token, or with approvals on.
- A journal with more than 103,597 entries of `nobby-telemetry-proxy.service`.
