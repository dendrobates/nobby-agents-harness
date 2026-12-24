# One reader of an agent's configuration

Status: proposal, 2026-12-23, for release 0.8.7. Decisions 1 to 5 are final; none is
unresolved. Built: implementation steps 1 to 3 ("Test coverage" states where each was run).
Issues:
[#119](https://github.com/dendrobates/nobby-agents-harness/issues/119),
[#85](https://github.com/dendrobates/nobby-agents-harness/issues/85) (step 2 of
`unit-location.md`), [#7](https://github.com/dendrobates/nobby-agents-harness/issues/7),
[#114](https://github.com/dendrobates/nobby-agents-harness/issues/114).

Terms. An agent unit is `agent-NAME.service`. The loaded unit is what systemd holds for it
after it read the unit file and its drop-ins. A packaged unit is defined in
`unit-location.md`.

## Defect through 0.8.6.1

Each command works out an agent's configuration by its own method: the unit file's text
(`nobby paths`, `nobby user set`, `nobby telemetry on`, `nobby run`), `systemctl show` (the
run span, the three proxies), or the running process (`nobby exec`). Results:

- A unit that runs no sandbox and that nothing triggers is reported as scheduled by
  `nobby list`, `nobby show`, Nobby Desktop and `nobby.agent.mode` on spans ([#119](https://github.com/dendrobates/nobby-agents-harness/issues/119)).
- `nobby run` splits `ExecStart=` at spaces. systemd does not ([#7](https://github.com/dendrobates/nobby-agents-harness/issues/7)).
- The run span reads the command from `systemctl show`, which prints an argument that holds
  a space as two words.
- No command reports that a unit's files changed and were not loaded.

## `nobby_harness/agent_config.py`

`read(agent)` returns one record. Every command, Nobby Desktop and the spans use it. No
other module reads `ExecStart=`.

| Fact | Source |
|---|---|
| The commands of `ExecStart=`, each a list of arguments | `busctl get-property`, the `ExecStart` property of the unit |
| The sandbox options and the agent's own command | The arguments before and after `--` of the command whose program is named `sandbox`. None when no command runs it |
| What starts the unit, its user, limits, environment and `IPAddressDeny` | `systemctl show` |
| The unit file and whether a package installed it | `unit_file.find()` and `unit_file.packaged()`, as now |

When systemd does not answer, each fact from it is "not known". No fact is guessed.

## How an agent runs

| Value | Rule, the first that holds |
|---|---|
| not known | systemd did not answer |
| `daemon` | The sandbox is given `--daemon` or one of its earlier names; or `TriggeredBy=` is empty and `Restart=` is not `no` |
| `scheduled` | `TriggeredBy=` names a timer |
| `triggered` | `TriggeredBy=` names a unit and none is a timer |
| `manual` | None of the above |

The units of `TriggeredBy=` are reported with the value. A timer that is not enabled or
started is not in `TriggeredBy=`; the record states that the timer's file exists.

A command that needs to know whether a run ends reads `stays`, true for `daemon` only.
`nobby run`, the parent of a span and the operations of Nobby Desktop use `stays` and keep
their behaviour.

`nobby.agent.mode` on spans and `mode` in `--json` take the five values.

## Differences

| Difference | Test |
|---|---|
| Not loaded | `NeedDaemonReload=yes` |
| Started before its unit's files changed | The unit is active, `NeedDaemonReload=no`, and the unit file or a drop-in was modified after `ExecMainStartTimestamp` |

`nobby show`, `nobby list`, `nobby check`, `--json` and Nobby Desktop state each with the
command that resolves it. No command refuses because of one, and none reloads systemd or
restarts an agent because of one. A command whose result depends on what is loaded states
the difference in its own output.

The second test also reports a change that needed no restart: a comment, or a memory limit,
which systemd applies when it reloads. The output states what was tested, not that the
agent's settings are wrong.

The running command line is not compared with the loaded one: `libexec/sandbox` replaces
itself with `bwrap`, so the two differ for every agent that runs the sandbox.

## A unit that runs no sandbox

It is an agent. Commands that work through systemd apply to it: `nobby list`, `show`, `run`,
`remove`, `network`, `telemetry`, `keys`, `approvals`. `nobby paths` and `nobby exec` change
nothing and print one sentence: the unit runs no sandbox. `nobby check` notes it once: the
agent's access to files is what its unit and its user allow.

## Commands that change a unit

For a packaged unit the command copies the file to `/etc/systemd/system` first
(`unit-location.md`, decision 1, step 2), then changes the copy. The preview states the copy
as an effect. No command writes under `/usr/lib` or `/run`.

## `nobby run` and `nobby exec`

- `nobby run` takes the command from the reader. A command with `$` in an argument is
  refused: systemd expands it when it starts the unit, and `nobby run` does not.
- `nobby exec` enters the cgroup namespace as well. A command the harness runs for its own
  purpose gets no `LD_*` variable and a fixed `PATH` ([#114](https://github.com/dendrobates/nobby-agents-harness/issues/114)).

## Not implemented

- `nobby run` reads the unit's other settings (user, credentials, working directory,
  environment, limits) from the unit's text and drop-ins, as now.
- An ID-mapped mount that follows a link
  ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107)): its own note.
- A user unit (`systemctl --user`): the reader reads system units.
- The user namespace of the agent in `nobby exec` ([#114](https://github.com/dendrobates/nobby-agents-harness/issues/114), first part).

## Design decisions

| # | Decision | Taken |
|---|---|---|
| 1 | A command that reads uses what systemd has loaded. The unit file's text is read by the commands that write it. The running process is read by `nobby exec` | 2026-12-23 |
| 2 | The word for how an agent runs states what starts it: `daemon`, `scheduled`, `triggered`, `manual`, or not known | 2026-12-23 |
| 3 | A difference between the file, the loaded unit and the running process is reported. No command refuses because of it or resolves it | 2026-12-23 |
| 4 | A unit that runs no sandbox is an agent, with the commands that apply to it | 2026-12-23 |
| 5 | Release 0.8.7 holds all of it: reads, `nobby run`, the commands that change a unit, `nobby exec`, in that order | 2026-12-23 |

## Unresolved design decisions

None.

## Implementation steps

Each stops for review.

1. `agent_config.py` and its tests. Nothing uses it.
2. `nobby list`, `nobby show`, `nobby check`, `--json`: the value and the differences.
3. The spans and the three proxies. Nobby Desktop.
4. `nobby run`.
5. Commands that change a unit: the copy, and the sentence for a unit with no sandbox.
6. `nobby exec`.
7. Guides, man pages, changelog, release notes.

## Test coverage

On Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), 2026-12-23, in virtual
machines, with the same output on both:

- `TriggeredBy=` for a unit with a timer, with a path unit, with both, with neither, and
  with a timer that was disabled and stopped (empty).
- `NeedDaemonReload=yes` after the unit file was edited, after a drop-in was added to a
  running unit, and after a drop-in was deleted. For a unit that is not active and that
  systemd does not hold, a new drop-in is read at the next `systemctl show`, and the
  property is `no`.
- After `daemon-reload`, a running unit's `ExecStart` property is the new command and its
  process still runs the old one. `MemoryMax=` of a new drop-in is in the unit's cgroup
  without a restart.
- The `ExecStart` property from `busctl`, as an ordinary user, for a command with a quoted
  argument, an escaped space, `%N`, `$WHO` and `${WHO}`: the arguments are separate, the
  specifier is expanded, and the variables are not.

Steps 1 and 2, offline: `tests/test_agent_config.py`, and the class `Runs` of
`tests/test_agent_state.py`. In tests, `tests/systemd_mock.py` answers for systemd from the
unit files of the test's directory; with the directories of a test and without that mock,
`read()` asks no systemd and every fact from it is not known.

Step 1, on a machine with systemd 259.9, 2026-12-23, as a user who is not root, read-only:
`read()` answered for each of the 9 agents there, with the values `scheduled`, `triggered`
and `manual`, and a timer that is not started for two.

Step 3, offline: `run_span.about()`, `span_context.described()` and `harness_spans.Units.of()`
take the value from `agent_config.how()`, with the commands of `ExecStart=` from `busctl`;
`harness_spans.context()` gives a span of a `scheduled`, `triggered` or `manual` unit the
run span as its parent. Nobby Desktop: `documents.controls()` and `documents.runs_once()`,
and the rows "Started by" and "Note" of an agent's page. Tests: `tests/test_run_span.py`,
`tests/test_span_context.py`, `tests/test_harness_spans.py`, `tests/test_host_proxy.py`,
`tests/test_key_proxy.py`, `tests/test_telemetry_proxy.py`, `tests/test_desktop_client.py`.

Steps 2 and 3, on Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), 2026-12-24,
in virtual machines, a test build installed, with the same output on both:

- Four agents: one from `nobby new --no-run`, a unit with `ExecStart=/bin/sleep infinity`
  and `Restart=always`, a unit a path unit starts, a unit nothing starts. `nobby list`, as a
  user who is not root, printed `manual`, `daemon`, `triggered` and `manual`, and
  `nobby list --json` the same with `sandboxed` true for the first only.
- `nobby show` and the section of `nobby check` printed the note for a unit that runs no
  sandbox, and for the timer of the first agent, which `nobby new --no-run` does not start.
- The daemon's unit file edited: `not_loaded`, and the line under the table of `nobby list`.
  After `systemctl daemon-reload`: `started_before_change`. After a restart: neither.
- The run span of one run of each agent had `nobby.agent.mode` `manual`, `daemon`,
  `triggered` and `manual`: `busctl` gave the commands inside the unit of `libexec/run-span`.

Not tested on a machine: `busctl` from inside `nobby-key-proxy.service`,
`nobby-host-proxy.service` and `nobby-telemetry-proxy.service` (no agent in the run sent a
request through one); Nobby Desktop's window.

Not changed through step 3: `nobby remove`, `nobby run`, `nobby paths` and `nobby user set`
still read whether an agent is a daemon from the unit file's text (`_stays()`), until steps
4 and 5.
