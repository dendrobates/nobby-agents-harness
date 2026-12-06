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

## Found in this run

- Hermes Agent's `on_session_end` hook fires at the end of every turn. The `invoke_agent` span
  is a turn, and a conversation's trace has one such span for each turn.
- The hook the plugin uses for a model call, `post_api_request`, fires when a call succeeded.
  A model call that failed sends no span.
- Hermes Agent gives a conversation's id on tool calls only. The plugin learns a session's
  conversation from its first tool call, or from the session it continues.
- `hermes.turn_exit_reason` was not sent: what Hermes Agent gave did not read as a fixed word.

## Not shown

- Two turns of one conversation in one trace. Each request to Hermes Agent's API began a new
  conversation. The offline tests cover it.
- A session that replaces another after a compression, and a delegated agent.
- A model call that failed, a turn that failed, and a turn that was interrupted.
- A real collector and a backend.
- The package installing the plugin, and a command adding the unit's line.
- A Hermes Agent version other than 0.23.5.
