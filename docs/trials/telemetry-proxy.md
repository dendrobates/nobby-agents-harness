# The telemetry proxy: trial record

The dated runs behind `design/telemetry-delivery.md`: what was tested, on what, and what was
not. The text below is as it was written at the time of each run.

## Shown

2026-12-07, one virtual machine, Ubuntu 26.04.1, amd64. A test build of 0.8.3 holding step 1,
the proxy alone, installed with `dpkg -i` over a test build of 0.8.2. The key proxy and the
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

### What was kept

| Sender | Kept |
|---|---|
| A Python agent made by `sudo nobby new`, run once by that command | 4 entries in one trace: the model call, a step, a note, and the run's root |
| The same agent started by systemd, `systemctl start agent-NAME.service` | 4 entries. Their trace id was the id systemd gave the run, and `journalctl _SYSTEMD_INVOCATION_ID=ID` found the run's own log |
| Hermes Agent 0.23.5, adopted, its network limited, with the plugin, one turn with a tool call | 4 entries in one trace: `invoke_agent`, two `chat` with their token counts, one `execute_tool` with the tool's name |

Every entry was written by `nobby-telemetry-proxy.service`, as the journal itself recorded
it. One entry of the model call held 23 attributes, each as a field, and the span as JSON
read back with the same 23. No entry was cut.

`journalctl NOBBY_TRACE_ID=ID` printed one line for each span of a run, such as
`tp2: chat claude-haiku-4-5, 401.1 ms`.

### What a sender cannot set

A request sent with `curl` named an agent that was not its own, and carried a value with two
line breaks that read like the journal's own fields, `_SYSTEMD_UNIT=` and `_UID=`.

- The entry carried the name the request claimed. Nothing checks it.
- The unit and the user id on the entry were the proxy's, as the journal recorded them.
- The value arrived whole, as one value of one field.

### What is not kept

A traces request as protobuf and a logs request as JSON were each answered 200. Within a
minute the journal had one line: `not kept on this machine: 1 of logs as json, 1 of traces
as protobuf`.

### The port in use

The proxy was stopped, and a stand-in listener was started on `127.0.0.1:4318` as an ordinary
user. Then `systemctl start nobby-telemetry-proxy.service`:

- It ended with status 3 and said that the address is in use by another program.
- 35 seconds later it had not been started again.
- A request to the port was received by the stand-in.
- With the stand-in gone, `systemctl reset-failed` and a start brought it back.

### What worked before

`nobby list`, `sudo nobby check` ("nothing wrong found"), `sudo nobby run AGENT` and
`sudo nobby remove AGENT --purge --yes` worked as before. `sudo nobby telemetry on` and `off`
for Hermes Agent left its unit and its settings as they were. No unit had failed.

### Sending on to a backend, through the egress proxy

2026-12-07, the same machine, a later test build of 0.8.3 holding the first part of step 2:
the proxy sends on, and there is no command for its settings yet. The settings were written
by hand, as root: a backend file for Honeycomb, a list for the name `nobby-telemetry` at the
egress proxy holding `api.honeycomb.io` alone, `[export]` naming both, and a drop-in giving
the unit the ingest key as a private item. The backend is Honeycomb, the real service.

| Check | Result |
|---|---|
| The proxy's first line | It names the backend, its host, and the egress proxy's address |
| The unit's address limit, as systemd reports it | The same as with nothing set |
| A Python agent, run once | 4 spans kept on the machine, and the same 4 in the backend, in one trace |
| The egress proxy's journal | 4 connections for `nobby-telemetry` to `api.honeycomb.io:443`, each allowed |
| With `through` taken out of the settings | Nothing arrived at the backend. After a minute: `not sent on to honeycomb: it does not take requests now (no answer yet), and 4 wait`. The 4 spans were kept on the machine |
| With a key the backend does not know | `not sent on to honeycomb: 4 requests were refused with status 401`, and none was tried again |
| The key, real or not, in any line of either proxy | In none |
| Settings naming a backend that has no file | The proxy ran, kept spans, sent nothing on, and said which file is missing |

The line for requests that wait was added after the first run. There, with `through` taken
out, the journal had no line after a minute: one send is tried at each address the backend's
name has, eight of them, ten seconds each. A send that has not come back is now said.

Afterwards every file written by hand was removed and the proxy said again that nothing is
sent on.

### The command, `nobby telemetry export`

2026-12-07, the same machine, a later test build of 0.8.3 holding all of step 2. Each command
was run as root. The key was read from a file only root can read, and was not shown.

| Command | Result |
|---|---|
| `nobby telemetry export`, with nothing set | "Nothing is sent on.", and one backend listed, `honeycomb`, from the package's own file |
| `sudo nobby telemetry export honeycomb` | It asked for the key, wrote the key's file (root, mode 600), the unit's drop-in, a list at the egress proxy holding `api.honeycomb.io` alone, and the settings. "The backend took the key (status 200)." Status 0 |
| The telemetry proxy afterwards | Its first line named the backend and the egress proxy's address. Its unit's address limit was unchanged |
| A Python agent, run once | 4 spans kept on the machine and the same 4 in Honeycomb, through 4 connections the egress proxy allowed |
| `nobby telemetry export` | "Telemetry is sent on to "honeycomb", at api.honeycomb.io, through the egress proxy at ..." |
| `sudo nobby network list` | The list is shown as the telemetry proxy's, not as an agent's |
| The same command with a key the backend does not know | "The backend refused the key, with status 401." Status 1 |
| `sudo nobby telemetry export mine --address http://127.0.0.1:4320`, a stand-in on the machine | No key asked for, no way out, no drop-in. "The backend took a request with no span in it (status 200)." The stand-in was then sent the agent's 4 requests |
| `sudo nobby telemetry export off` | The settings removed, "Nothing is sent on", and the proxy's first line said the same |

The key, real or not, was in no line of the journal.

A first run of this found a fault. The command tried a backend with a request that holds no
span. Honeycomb answers that with status 400 from a key it takes, so the command said the
backend refused, while the agent's spans arrived. A backend's file can now name a path that
answers whether a key is taken, and Honeycomb's does.

Afterwards the agent and the owner's backend file were removed. Nothing of telemetry was left
under `/etc/nobby-agents`, and no unit had failed.

## Not shown

- An install on a machine that never had the harness, and one where the port was already in
  use at install.
- An upgrade from a released 0.8.2, `apt remove` and `apt purge`.
- A real collector as the backend on this machine.
- A backend on another machine at a port other than 443, and one with no key.
- `apt purge` after a backend was set.
- The queue when it is full, a backend that is busy, and a redirect, outside the offline tests.
- A backend on this machine, with no key.
- A span large enough to be cut, and a journal that refuses an entry, outside the offline tests.
- The journal's own limits under many spans.
- `nobby telemetry list` and `show`, and the line in `nobby check`. They are not built.
- Ubuntu 24.04, arm64, and any other machine.
