# Hermes Agent plugin: trial record

The dated runs behind `design/hermes-plugin.md`: what was tested, on what, and what was not.
The text below is as it was written at the time of each run.

## Test results

### 2026-12-06: step 1, telemetry from a read-only directory

One virtual machine with Ubuntu 26.04, a test build of 0.8.2, Hermes Agent 0.23.5 adopted as a
long-running agent with with an egress allowlist, and a hosted model reached through the key proxy.
A mock collector on 127.0.0.1:4318 wrote down what it was sent. There was no real
collector and no backend.

The package does not install the plugin yet. Its two files were copied into
`~/.hermes/plugins/nobby` by hand, and one line was added to the agent's unit by hand, after
the line that makes `~/.hermes` writable:

    --ro /home/USER/.hermes/plugins/nobby \

The plugin was enabled with Hermes Agent's own command, run inside the sandbox with
`nobby-agent in`.

| Question | What happened |
|---|---|
| Does Hermes Agent work with a plugin directory it cannot write? | It started, enabled the plugin, loaded it, and ran three tasks. The unit never restarted. |
| Does the harness's library load inside Hermes Agent's own Python? | Yes. Hermes Agent runs a Python of its own, isolated, without the distribution's packages on its path. The plugin loaded `nobby_harness` by its file. |
| Is the directory read-only inside the sandbox? | Appending to a file, making a file, removing a file and making a directory there, each from a shell inside the sandbox, failed with "Read-only file system". |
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

The same machine, build and mock collector, with the plugin as it was after the change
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
`/usr/share/nobby-agents-harness/plugins/hermes`, and the mock collector. Hermes Agent's
unit already had its kind.

| What was run | What happened |
|---|---|
| `sudo nobby telemetry on hermes`, the agent not running | Status 1. The plugin's files and the unit's grant were written, and it said the plugin is enabled once the agent runs. `nobby list` said `partly` |
| `sudo nobby telemetry off hermes`, the agent not running | The unit was byte for byte as before and the directory was gone. It said Hermes Agent's own settings were not changed |
| `sudo nobby telemetry on hermes`, the agent running | Status 0. The unit gained one line, `--ro` and the plugin's directory, after the grant for `~/.hermes`. The files were the package's and belonged to the agent's user. Hermes Agent's settings listed the plugin as enabled. The agent was started again once. `nobby list` said `on` |
| A write to the plugin's file from inside the sandbox, and one by the agent with its terminal tool | Both failed with "Read-only file system" |
| Two tasks through Hermes Agent's API | The collector was sent 8 spans in 2 traces: 2 `invoke_agent`, 4 `chat`, 2 `execute_tool`. A marker word in the prompts was in none |
| `sudo nobby telemetry on hermes` again | Status 0, nothing changed, and the agent was not started again |
| `sudo nobby telemetry off hermes`, the agent running | Status 0. The unit and Hermes Agent's settings were byte for byte as before `on`, and the directory was gone. `nobby list` said `off`, and the agent answered a task afterwards |

In a first run of `on` the plugin was enabled after the agent was started again and the agent
was not started a second time: the collector was sent nothing. Hermes Agent loads a plugin
that was just enabled when it next starts. `on` now enables the plugin first and starts the
agent again once, after the grant is written.

## 2026-12-06: `nobby adopt`, `nobby remove` and `nobby show`

A test build of the working tree, in the same virtual machine, with Hermes Agent 0.23.5, the
key proxy, an egress allowlist and the mock collector.

| What was done | What was seen |
|---|---|
| `sudo nobby adopt hermes --long-running --in-place --kind hermes --keys deepseek --network limited --yes ...` | Status 0. Before writing, it said telemetry would be turned on and where the plugin goes. After the token was given it turned telemetry on. The unit had the `--ro` grant for the plugin's directory, and `nobby list` said `on` |
| One task through Hermes Agent's API | The collector was sent 4 spans in 1 trace: 1 `invoke_agent`, 2 `chat`, 1 `execute_tool`. A marker word in the prompt was in none |
| A shell inside the sandbox appends to the plugin's file | "Read-only file system" |
| The same `adopt` with `--no-telemetry` | Status 0. Nothing was said of telemetry, no plugin was put in, and `nobby list` said `off` |
| `sudo nobby show hermes` | Six lines first: the agent's kind and state, its network, telemetry `on`, approvals `off`, and the commands for its log. Then the probe's lines |
| `sudo nobby remove hermes --yes`, the agent running with telemetry on | Status 0. The plugin's directory was listed among what goes. Hermes Agent's own command took the plugin out of its settings, the directory was gone, and the rest of Hermes Agent's own directory was there |
| The same, the agent stopped with telemetry on | Status 0, and the same result: the directory gone and the settings naming no plugin |
| `sudo nobby telemetry off hermes`, the agent stopped, its settings naming the plugin and the directory gone | Status 0. The settings named no plugin afterwards, and `nobby list` said `off` |

In a first run, `remove` of a stopped agent removed the directory and left Hermes Agent's settings
naming the plugin. Hermes Agent's own `plugins remove` and `plugins disable` then both refused,
"No plugin named 'nobby'": it clears a name only while the directory is there. `off` now runs the
agent's own command for a stopped agent in a unit of its own with the agent's sandbox, as
`nobby run AGENT -- COMMAND` does, before the directory goes. Settings found naming a plugin whose
directory is gone get the files back first. The last row is that state, left by the first run.

Not shown: `adopt` asked by questions, which the offline tests cover, and `remove` when Hermes
Agent's own command fails.

## 2026-12-06: `nobby telemetry on` for an agent that is stopped

A test build of the working tree, in the same virtual machine, with Hermes Agent stopped.

| What was done | What was seen |
|---|---|
| `sudo nobby telemetry on hermes` | Status 0. The unit gained the one `--ro` line, Hermes Agent's settings listed the plugin as enabled, and the agent was not started. `nobby list` said `on` |
| The same again | Status 0, nothing changed |
| `sudo systemctl start agent-hermes.service`, then one task through Hermes Agent's API | The collector was sent 4 spans in 1 trace. A marker word in the prompt was in none. A shell inside the sandbox got "Read-only file system" on the plugin's file |
| The agent stopped, then `sudo nobby telemetry off hermes` | Status 0. The unit and Hermes Agent's settings were byte for byte as before `on`, and the directory was gone |

Not shown: `on` for a stopped agent when Hermes Agent's own command fails. The offline tests
cover it.

## Defects found in the first run

- Hermes Agent's `on_session_end` hook fires at the end of every turn. The `invoke_agent` span
  is a turn, and a conversation's trace has one such span for each turn.
- The hook the plugin uses for a model call, `post_api_request`, fires when a call succeeded.
  A model call that failed sent no span. Since the second run each failed try sends one, from
  `api_request_error`.
- Hermes Agent gives a conversation's id on tool calls only. The plugin learns a session's
  conversation from its first tool call, or from the session it continues.
- `hermes.turn_exit_reason` was not sent: what Hermes Agent gave did not read as a fixed word.

## Not tested

- Two turns of one conversation in one trace. Each request to Hermes Agent's API began a new
  conversation. The offline tests cover it.
- A session that replaces another after a compression, and a delegated agent.
- A turn that failed and ended, and a turn that was interrupted.
- A failed model call that carries an HTTP status. The one shown had none.
- A real collector and a backend.
- A Hermes Agent version other than 0.23.5.
