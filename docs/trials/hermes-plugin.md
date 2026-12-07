# Hermes Agent plugin: trial record

The dated runs behind `design/hermes-plugin.md`: what was tested, on what, and what was not.
The text below is as it was written at the time of each run.

## Shown

### 2026-12-06: step 1, telemetry from a read-only folder

One virtual machine with Ubuntu 26.04, a test build of 0.8.2, Hermes Agent 0.23.5 adopted as a
long-running agent with its network limited, and a hosted model reached through the key proxy.
A stand-in collector on 127.0.0.1:4318 wrote down what it was sent. There was no real
collector and no backend.

The package does not install the plugin yet. Its two files were copied into
`~/.hermes/plugins/nobby` by hand, and one line was added to the agent's unit by hand, after
the line that makes `~/.hermes` writable:

    --ro /home/USER/.hermes/plugins/nobby \

The plugin was enabled with Hermes Agent's own command, run inside the sandbox with
`nobby-agent in`.

| Question | What happened |
|---|---|
| Does Hermes Agent work with a plugin folder it cannot write? | It started, enabled the plugin, loaded it, and ran three tasks. The unit never restarted. |
| Does the harness's library load inside Hermes Agent's own Python? | Yes. Hermes Agent runs a Python of its own, isolated, without the distribution's packages on its path. The plugin loaded `nobby_harness` by its file. |
| Is the folder read-only inside the sandbox? | Appending to a file, making a file, removing a file and making a folder there, each from a shell inside the sandbox, failed with "Read-only file system". |
| Can the agent change the plugin with its own tools? | Asked to append a line to the plugin's file with its terminal tool, Hermes Agent answered with the shell's "Read-only file system". The two files were unchanged. |

Three tasks were given to Hermes Agent through its own API: one with a terminal command, one
with no tool, and the one that tried to change the plugin. The collector was sent 10 spans in
3 traces, one trace for each task:

| Span | Count | Carried |
|---|---|---|
| `invoke_agent hermes` | 3 | the turn, from its start to its end; no parent |
| `chat MODEL` | 5 | the model, the provider, the finish reason, input, output and cached token counts; under the turn |
| `execute_tool terminal` | 2 | the tool's name, the call's id, its status; under the turn. The refused write was an error with `error.type` `tool_error` |

Every span carried the agent's name, the conversation's id, the session's id, the turn's id,
and `nobby.run_id` equal to the unit's invocation id. A marker word was put in each prompt and
in each command; it was in no span.

Afterwards the plugin was disabled and removed, the unit was put back, and Hermes Agent was
stopped. Hermes Agent's own `plugins disable` leaves the plugin's name in a `disabled:` list
in its settings.

### 2026-12-06: a model call that failed

The same machine, build and stand-in collector, with the plugin as it was after the change
that records a failed model call. The key proxy was stopped, so that every model call failed,
and Hermes Agent was given one task with a 40 second limit. It was then stopped while the
turn was still trying.

- Hermes Agent made 9 tries. Each was sent as a `chat MODEL` span marked as an error, with
  `error.type` `timeout`, Hermes Agent's own word, its retry number and that it could be tried
  again. No error text and no marker word was in a span.
- Each try began where the one before ended. In a first run they overlapped: Hermes Agent
  gives a failed try's duration as the time since the call's first try.
- A task before, and a task after the key proxy and Hermes Agent were started again, gave the
  spans of step 1.
- The turn's own span was not sent: Hermes Agent was stopped before the turn ended. The 9
  spans name a parent that no span has. Sending open turns when the process ends was tried
  and did not happen: Hermes Agent does not end in a way that runs it.

### 2026-12-06: `nobby telemetry on` and `off`

The same machine, a test build of 0.8.2 that installs the plugin's files under
`/usr/share/nobby-agents-harness/plugins/hermes`, and the stand-in collector. Hermes Agent's
unit already had its kind.

| What was run | What happened |
|---|---|
| `sudo nobby telemetry on hermes`, the agent not running | Status 1. The plugin's files and the unit's grant were written, and it said the plugin is enabled once the agent runs. `nobby list` said `partly` |
| `sudo nobby telemetry off hermes`, the agent not running | The unit was byte for byte as before and the folder was gone. It said Hermes Agent's own settings were not changed |
| `sudo nobby telemetry on hermes`, the agent running | Status 0. The unit gained one line, `--ro` and the plugin's folder, after the grant for `~/.hermes`. The files were the package's and belonged to the agent's user. Hermes Agent's settings listed the plugin as enabled. The agent was started again once. `nobby list` said `on` |
| A write to the plugin's file from inside the sandbox, and one by the agent with its terminal tool | Both failed with "Read-only file system" |
| Two tasks through Hermes Agent's API | The collector was sent 8 spans in 2 traces: 2 `invoke_agent`, 4 `chat`, 2 `execute_tool`. A marker word in the prompts was in none |
| `sudo nobby telemetry on hermes` again | Status 0, nothing changed, and the agent was not started again |
| `sudo nobby telemetry off hermes`, the agent running | Status 0. The unit and Hermes Agent's settings were byte for byte as before `on`, and the folder was gone. `nobby list` said `off`, and the agent answered a task afterwards |

In a first run of `on` the plugin was enabled after the agent was started again and the agent
was not started a second time: the collector was sent nothing. Hermes Agent loads a plugin
that was just enabled when it next starts. `on` now enables the plugin first and starts the
agent again once, after the grant is written.

## Found in the first run

- Hermes Agent's `on_session_end` hook fires at the end of every turn. The `invoke_agent` span
  is a turn, and a conversation's trace has one such span for each turn.
- The hook the plugin uses for a model call, `post_api_request`, fires when a call succeeded.
  A model call that failed sent no span. Since the second run each failed try sends one, from
  `api_request_error`.
- Hermes Agent gives a conversation's id on tool calls only. The plugin learns a session's
  conversation from its first tool call, or from the session it continues.
- `hermes.turn_exit_reason` was not sent: what Hermes Agent gave did not read as a fixed word.

## Not shown

- Two turns of one conversation in one trace. Each request to Hermes Agent's API began a new
  conversation. The offline tests cover it.
- A session that replaces another after a compression, and a delegated agent.
- A turn that failed and ended, and a turn that was interrupted.
- A failed model call that carries an HTTP status. The one shown had none.
- A real collector and a backend.
- `nobby adopt` offering telemetry, and `nobby remove` taking the plugin out: neither is built.
- A Hermes Agent version other than 0.23.5.
