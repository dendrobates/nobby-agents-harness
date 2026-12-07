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

## Not shown

- An install on a machine that never had the harness, and one where the port was already in
  use at install.
- An upgrade from a released 0.8.2, `apt remove` and `apt purge`.
- That the unit's address limits hold. They are set; nothing tried to send out from it.
- A span large enough to be cut, and a journal that refuses an entry, outside the offline tests.
- The journal's own limits under many spans.
- `nobby telemetry export`, `list` and `show`, and the line in `nobby check`. They are not built.
- Ubuntu 24.04, arm64, and any other machine.
