# The telemetry proxy: trial record

The dated runs behind `design/telemetry-delivery.md`: what was tested, on what, and what was
not. The text below is as it was written at the time of each run.

## Test results

2026-12-07, one virtual machine, Ubuntu 26.04.1, amd64. A test build of 0.8.3 holding step 1,
the telemetry proxy alone, installed with `dpkg -i` over a test build of 0.8.2. The key proxy and the
egress proxy were running before the upgrade.

### With nothing set up

| Check | Result |
|---|---|
| After the install | `nobby-telemetry-proxy.service` enabled and active, with no command typed |
| Its process | The user `nobby-telemetry`, listening on `127.0.0.1:4318` |
| Its limits, as systemd reports them | `IPAddressDeny` every address, `IPAddressAllow` this machine's own |
| The key proxy and the egress proxy | Running as before, each with the process id it had before the upgrade |
| `systemd-analyze security` | 3.6, beside 3.7 for the egress proxy |
| Its memory after the runs below | Under 10 MB |

### What was stored

| Sender | Stored |
|---|---|
| A Python agent made by `sudo nobby new`, run once by that command | 4 entries in one trace: the model call, a step, a note, and the run's root |
| The same agent started by systemd, `systemctl start agent-NAME.service` | 4 entries. Their trace id was the id systemd gave the run, and `journalctl _SYSTEMD_INVOCATION_ID=ID` found the run's own log |
| Hermes Agent 0.23.5, adopted, with an egress allowlist, with the plugin, one turn with a tool call | 4 entries in one trace: `invoke_agent`, two `chat` with their token counts, one `execute_tool` with the tool's name |

Every entry was written by `nobby-telemetry-proxy.service`, as the journal itself recorded
it. One entry of the model call held 23 attributes, each as a field, and the span as JSON
read back with the same 23. No entry was truncated.

`journalctl NOBBY_TRACE_ID=ID` printed one line for each span of a run, such as
`tp2: chat claude-haiku-4-5, 401.1 ms`.

### What a sender cannot set

A request sent with `curl` named an agent that was not its own, and carried a value with two
line breaks that read like the journal's own fields, `_SYSTEMD_UNIT=` and `_UID=`.

- The entry carried the name the request claimed. Nothing checks it.
- The unit and the user id on the entry were the telemetry proxy's, as the journal recorded them.
- The value arrived whole, as one value of one field.

### What is not stored

A traces request as protobuf and a logs request as JSON were each answered 200. Within a
minute the journal had one line: `not stored on this machine: 1 of logs as json, 1 of traces
as protobuf`.

### The port in use

The telemetry proxy was stopped, and a mock listener was started on `127.0.0.1:4318` as an ordinary
user. Then `systemctl start nobby-telemetry-proxy.service`:

- It ended with status 3 and said that the address is in use by another program.
- 35 seconds later it had not been started again.
- A request to the port was received by the mock.
- With the mock gone, `systemctl reset-failed` and a start brought it back.

### What worked before

`nobby list`, `sudo nobby check` ("nothing wrong found"), `sudo nobby run AGENT` and
`sudo nobby remove AGENT --purge --yes` worked as before. `sudo nobby telemetry on` and `off`
for Hermes Agent left its unit and its settings as they were. No unit had failed.

### Forwarding to a backend, through the egress proxy

2026-12-07, the same machine, a later test build of 0.8.3 holding the first part of step 2:
the telemetry proxy forwards, and there is no command for its settings yet. The settings were written
by hand, as root: a backend file for Honeycomb, a list for the name `nobby-telemetry` at the
egress proxy holding `api.honeycomb.io` alone, `[export]` naming both, and a drop-in giving
the unit the ingest key as a systemd credential. The backend is Honeycomb, the real service.

| Check | Result |
|---|---|
| The telemetry proxy's first line | It names the backend, its host, and the egress proxy's address |
| The unit's address limit, as systemd reports it | The same as with nothing set |
| A Python agent, run once | 4 spans stored on the machine, and the same 4 in the backend, in one trace |
| The egress proxy's journal | 4 connections for `nobby-telemetry` to `api.honeycomb.io:443`, each allowed |
| With `through` removed from the settings | Nothing arrived at the backend. After a minute: `not sent on to honeycomb: it does not take requests now (no answer yet), and 4 wait`. The 4 spans were stored on the machine |
| With an invalid key | `not sent on to honeycomb: 4 requests were refused with status 401`, and none was retried |
| The key, real or not, in any line of either proxy | In none |
| Settings naming a backend that has no file | The telemetry proxy ran, stored spans, forwarded nothing, and said which file is missing |

The line for requests that wait was added after the first run. There, with `through` taken
out, the journal had no line after a minute: one send is tried at each address the backend's
name has, eight of them, ten seconds each. A send that has not returned is now reported.

Afterwards every file written by hand was removed and the telemetry proxy said again that nothing is
sent on.

### The command, `nobby telemetry export`

2026-12-07, the same machine, a later test build of 0.8.3 holding all of step 2. Each command
was run as root. The key was read from a file only root can read, and was not shown.

| Command | Result |
|---|---|
| `nobby telemetry export`, with nothing set | "Nothing is sent on.", and one backend listed, `honeycomb`, from the package's own file |
| `sudo nobby telemetry export honeycomb` | It prompted for the key, wrote the key's file (root, mode 600), the unit's drop-in, a list at the egress proxy holding `api.honeycomb.io` alone, and the settings. "The backend took the key (status 200)." Status 0 |
| The telemetry proxy afterwards | Its first line named the backend and the egress proxy's address. Its unit's address limit was unchanged |
| A Python agent, run once | 4 spans stored on the machine and the same 4 in Honeycomb, through 4 connections the egress proxy allowed |
| `nobby telemetry export` | "Telemetry is sent on to "honeycomb", at api.honeycomb.io, through the egress proxy at ..." |
| `sudo nobby network list` | The list is shown as the telemetry proxy's, not as an agent's |
| The same command with an invalid key | "The backend refused the key, with status 401." Status 1 |
| `sudo nobby telemetry export mine --address http://127.0.0.1:4320`, a mock on the machine | No key prompted for, no egress allowlist, no drop-in. "The backend took a request with no span in it (status 200)." The mock was then sent the agent's 4 requests |
| `sudo nobby telemetry export off` | The settings removed, "Nothing is sent on", and the telemetry proxy's first line said the same |

The key, real or not, was in no line of the journal.

A first run of this found a fault. The command tried a backend with a request that holds no
span. Honeycomb answers that with status 400 from a key it takes, so the command said the
backend refused, while the agent's spans arrived. A backend's file can now name a path that
answers whether a key is taken, and Honeycomb's does.

Afterwards the agent and the owner's backend file were removed. Nothing of telemetry was left
under `/etc/nobby-agents`, and no unit had failed.

### Reading what was stored, `nobby telemetry list` and `show`

2026-12-07, the same machine, a later test build of 0.8.3 holding step 3. The journal held
the spans of the day's earlier runs. Two agents were made for this run, one in Python and one
a shell script, each run once by `sudo nobby new`. The Python agent was then run again with a
step that raised. All of it was done twice, the second time on the build with the fix named
below, with the same two names, so the counts are of both.

| Command | Result |
|---|---|
| `sudo nobby telemetry list` | One row for each agent that sent a span that day, 9 rows: its runs, how many failed, its tokens in and out, and the time of the last. The Python agent: 4 runs, 2 failed |
| `sudo nobby telemetry show AGENT`, the Python agent | 4 runs, the latest first. A failed run: `invoke_agent`, the step under it as failed with `TimeoutError`, the note under the step. The other: the model call with 14 tokens in and 4 out |
| The same for the shell agent | 2 runs. In each, the `invoke_agent` span was under the step `ask`, and not at the top: the span was sent by the command the step ran ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27)) |
| `sudo nobby telemetry list --since "1 minute ago"` | Only the agents of that minute |
| `--since soonish` | journalctl's own words for it, status 1 |
| As a user in neither `adm` nor `systemd-journal` | "this user cannot read the journal of the system", status 1, and no table |
| `list extra` | The usage, status 2 |

What a sender cannot do to the output:

- A span sent with `curl` had no agent's name, and a name holding an escape sequence that
  clears a terminal, and a line break. It was listed under `-`, and `show -` printed the name
  with `?` in place of each control character, on one line.
- An entry written to the journal by another program, with the telemetry proxy's fields and
  an agent's name, was in the journal and was in no row.

The line in `nobby check`:

| State | Line | Status |
|---|---|---|
| Running, as root | "the telemetry proxy is running, 81 spans kept today; nothing is sent on" | 0 |
| Running, as a user who cannot read the journal | It says the spans are not counted, and gives no number | 0 |
| Stopped, port 4318 free | "every span agents send is dropped", and where to look | 1 |
| Stopped, another program on the port | It names the program, and says the harness keeps nothing | 0 |
| Disabled by the owner | "turned off" | 0 |

A first run of this found a fault. The user of the trial is in neither group and has a journal
of their own. journalctl gave that journal alone, with no error, so `list` said "No agent sent
a span" with status 0. The command now looks at whether the user can read the journal of the
system before it asks.

`nobby list`, `nobby telemetry export` and `nobby help telemetry` worked as before.
Afterwards both agents were removed, the telemetry proxy was running, and no unit had failed.

## Run: what a `claude -p` child sends as JSON

2026-12-08. Claude Code 2.1.332 on an owner's machine, as the owner, outside any agent. A
capture server on a spare loopback port recorded each request. `claude -p` was run once,
with one shell tool call, and with the variables `otel.child_env('trial', ...)` returns.
Nothing was sent to TCP port 4318.

The first three runs sent nothing to the capture server. The account's
`~/.claude/settings.json` has an `env` block that sets `OTEL_EXPORTER_OTLP_PROTOCOL` and
`OTEL_EXPORTER_OTLP_ENDPOINT`, and Claude Code's debug log showed it using those values and
not the ones in the process environment. For the fourth run the variables were passed with
`claude --settings FILE`, and the account's file was not changed.

| Check | Result |
|---|---|
| Claude Code's debug log | `protocol=http/json`, the capture server's address, `First traces export: SUCCESS` |
| Requests received | 1 to `/v1/traces`, 2 to `/v1/logs`, 2 to `/v1/metrics`, each `application/json` |
| The traces request | 6 spans in one trace: `claude_code.interaction`, 2 `claude_code.llm_request`, `claude_code.tool` and 2 children of it |
| Ids | Hex. The trace id is the one in the `TRACEPARENT` given, and `claude_code.interaction` has the given span as its parent |
| Token attributes on each `claude_code.llm_request` | `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, and Claude Code's own `input_tokens` and `output_tokens` |
| An agent's name on a span | None. The resource has `nobby.agent`, from `OTEL_RESOURCE_ATTRIBUTES` |

That traces request was then posted with `curl` to the telemetry proxy of a test build of
0.8.3 in a virtual machine.

| Check | Result |
|---|---|
| `POST /v1/traces` | HTTP 200 |
| `nobby telemetry list`, before the telemetry proxy read the resource's `gen_ai.agent.name` | One row for the agent `-`: 67,112 tokens in and 78 out, the sums of the two requests' `gen_ai.usage` values. Not counted twice |
| The same, with a second capture after `otel.child_env` gave `gen_ai.agent.name` and the telemetry proxy read it | One row for the agent `trial`, with that run's tokens. `nobby telemetry show trial` prints the 6 spans as a tree, with `28,060 in, 74 out` and `39,052 in, 4 out` on the two requests |

## Test run: journald's rate limit (2026-12-09)

The same virtual machine, Ubuntu 26.04.1, systemd 259, with the test build
`0.8.3-0ppa1~test202612081729` installed and `nobby_harness` from the working tree on
`PYTHONPATH` for the two reading commands. Commands ran as root. The unit's
`LogRateLimitIntervalUSec` and `LogRateLimitBurst` were both 0, which is journald's default
for the unit. Script: one OTLP/JSON `POST /v1/traces` of 5,000 spans, repeated every 3 seconds
until journald wrote a suppression entry.

| Check | Result |
|---|---|
| Requests sent | 10, each answered 200. 50,000 spans |
| journald's entry | `Suppressed 7500 messages from nobby-telemetry-proxy.service`, with `N_DROPPED=7500`, `_UID=0`. It appeared after the tenth request |
| Entries with `NOBBY_TELEMETRY=span` for the agent name | 42,500 |
| The telemetry proxy's `NOBBY_TELEMETRY=not-stored` entries | None |
| `nobby telemetry list --since "15 minutes ago"` | One row for the agent with 42,500 traces, and the line `journald's rate limit suppressed 7,500 journal entries of nobby-telemetry-proxy.service. The spans in them are not stored and are not listed here: ...`. Status 0 |
| The telemetry line of `nobby check` | `the telemetry proxy is running, 42502 spans stored today; nothing is exported; journald's rate limit suppressed 7,500 of its journal entries today, and the spans in them are not stored`. Status 0 |
| `dropped()` as the user `tester`, who cannot read the system journal | 0 |

Not tested: the suppression count with a backend selected; a second burst in the same day;
`nobby telemetry show`.

## Test run: journald's rate limit with an export backend selected (2026-12-09)

The same virtual machine and test build, with `nobby_harness` from the working tree on
`PYTHONPATH` for the three reading commands. Commands ran as root. The backend was a mock
HTTP server on `127.0.0.1:14999` in the virtual machine that answers each `POST` with 200 and
counts the spans in its body, selected with
`nobby telemetry export rl62mock --address http://127.0.0.1:14999`. Script: 10 OTLP/JSON
`POST /v1/traces` requests of 5,000 spans each, 3 seconds apart, then a wait of 40 seconds.

| Check | Result |
|---|---|
| Requests sent | 10, each answered 200. 50,000 spans |
| Spans the backend received | 50,000, in 10 requests |
| Entries with `NOBBY_TELEMETRY=span` for the agent name | 37,499 |
| The telemetry proxy's `NOBBY_TELEMETRY=not-stored` and `not-exported` entries | None |
| journald's entry | `Suppressed 12501 messages from nobby-telemetry-proxy.service`. journald wrote it 82 seconds after the script started, when the unit wrote its next entry: the restart that `nobby telemetry export off` causes |
| `nobby telemetry list`, `show` and `nobby check`, 40 seconds after the last request | Each printed 7,500, the number of the run above, which the script's `--since` value included. journald's entry for this run was not yet in the journal |
| `nobby telemetry list --since` and `nobby telemetry show AGENT --since`, after journald's entry | Each printed `journald's rate limit suppressed 12,501 journal entries of nobby-telemetry-proxy.service. ...`. `list` had one row for the agent with 37,499 traces |
| The telemetry line of `nobby check`, after journald's entry | `the telemetry proxy is running, 80001 spans stored today; nothing is exported; journald's rate limit suppressed 20,001 of its journal entries today, and the spans in them are not stored`. 20,001 is this run's 12,501 and the 7,500 of the run above. Status 0 |

Not tested: the reading commands while a backend was selected and after journald's entry. The
export was off when they printed 12,501.

## Not tested

- An install on a machine that never had the harness, and one where the port was already in
  use at install.
- An upgrade from a released 0.8.2, `apt remove` and `apt purge`.
- A real collector as the backend on this machine.
- A backend on another machine at a port other than 443, and one with no key.
- `apt purge` after a backend was set.
- The queue when it is full, a backend that is busy, and a redirect, outside the offline tests.
- A backend on this machine, with no key.
- A span large enough to be cut, and a journal that refuses an entry, outside the offline tests.
- `nobby telemetry list` and `show` over a journal of many days, or of many thousands of spans.
- A `claude -p` child's spans in `nobby telemetry show`, in a trace with the agent's own
  spans and the run span.
- `nobby telemetry list` with a backend set.
- Ubuntu 24.04, arm64, and any other machine.
