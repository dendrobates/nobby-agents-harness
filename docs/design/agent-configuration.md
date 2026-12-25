# What is known of an agent: four kinds of evidence and one reader

Status: proposal, 2026-12-23, amended twice on 2026-12-24 and once on 2026-12-25, for release
0.8.7. Decisions 1 to 18 are final. Decision 18, of 2026-12-25, replaces the pairing of a start
record by time that steps 4, 6 and 7 built: "The record of an invocation" states it.
Built: steps 1 to 3 of the first version of this note, steps 4 to 8, steps 9 to 11 and steps 12 to 16
("Test coverage" states where each was run); step 6 replaces part of what steps 1 to 3 built.
Issues:
[#119](https://github.com/dendrobates/nobby-agents-harness/issues/119),
[#85](https://github.com/dendrobates/nobby-agents-harness/issues/85) (step 2 of
`unit-location.md`), [#7](https://github.com/dendrobates/nobby-agents-harness/issues/7),
[#114](https://github.com/dendrobates/nobby-agents-harness/issues/114),
[#155](https://github.com/dendrobates/nobby-agents-harness/issues/155),
[#156](https://github.com/dendrobates/nobby-agents-harness/issues/156).

Terms. An agent unit is `agent-NAME.service`. The loaded unit is what systemd holds for it
after it read the unit file and its drop-ins. An invocation is one run of a unit, which
systemd names with an invocation ID. A packaged unit is defined in `unit-location.md`.

## Defect through 0.8.6.1

Each command works out an agent's configuration by its own method: the unit file's text
(`nobby paths`, `nobby user set`, `nobby telemetry on`, `nobby run`), `systemctl show` (the
run span, the three proxies), or the running process (`nobby exec`). Results:

- A unit that runs no sandbox and that nothing triggers is reported as scheduled ([#119](https://github.com/dendrobates/nobby-agents-harness/issues/119)).
- `nobby run` runs a second, transient unit built from the unit's text. Its settings are a
  copy, and it splits `ExecStart=` at spaces, which systemd does not ([#7](https://github.com/dendrobates/nobby-agents-harness/issues/7)).
- No command reports that a unit's files changed and were not loaded, that an agent runs
  with settings of an earlier start, or that a setting is not applied.
- Every value is reported without its source and without the time it was read.

## Four kinds of evidence

| Kind | Observed by | States | Can the agent alter it |
|---|---|---|---|
| Declared | The unit file and its drop-ins | What the owner or a package wrote | No: it cannot write its unit |
| Loaded | systemd | What systemd does at the next start, and applies to a running unit for the settings it applies without a restart | No |
| Started with | The harness, as root, before the invocation's first process exists | What this invocation was given | No |
| In force | The kernel, read from outside the agent | What constrains the running processes now | No, for the facts read: see "In force" |

The reader keeps the four apart. It never fills one from another. Each value carries its
kind, its source and the time it was read.

Not a kind of evidence in this note: what a process of the agent reports of itself, which
includes its own command line and environment. A process can change both.

Decision 1, restated: a command that acts on an agent acts on the loaded unit. When the
question is what is true of the agent, the loaded unit is one observation of four.

## The facts, and which kind observes each

| Fact | Loaded | Started with | In force |
|---|---|---|---|
| The command | `ExecStart`, from `busctl` | The same, in the start record | Not observable: a process can change its command line |
| How it runs, and what starts it | `TriggeredBy=`, `Restart=`, the sandbox option; `ActivationDetails` of the running invocation, which names the timer or path unit that started it | The same settings. What started it is not in the start record | Not observable |
| User and group | `User=`, `Group=` | The same | The real, effective and saved IDs of each process of the unit's cgroup |
| No new privileges | `NoNewPrivileges=` | The same | `NoNewPrivs` of each process |
| Paths | The sandbox options; `BindPaths=`, `BindReadOnlyPaths=` | The same | The mount table of the sandbox's processes, with each mount read-only or writable |
| Namespaces | The sandbox option set | The same | Which namespaces of each process are its own |
| Network | `IPAddressDeny=`, `IPAddressAllow=` | The same | The programs attached to the unit's cgroup and the addresses their maps allow |
| Memory limit | `MemoryMax=` | The same | `memory.max` of the cgroup |
| Environment | The names of `Environment=`; `SETTINGS` values | The names. Never a value | Not observable |
| Credentials | The names of `LoadCredential=` | The names | Not observable in this note |

Declared has no value for a fact. systemd has no interface that states what it would load
from files it has not read, and the harness does not parse unit files to supply one
(decisions 1 and 13). Declared is: each file of the unit, whether a package installed it,
when it was changed, and whether systemd has read it (`NeedDaemonReload`). When it has not,
the loaded values are of the files as they were, and the reader says so. systemd holds a
unit only while it is active or referenced; for a unit it does not hold it reads the files at
the next query, and declared and loaded cannot differ.

A kind that cannot observe a fact is reported as `not_observable`. A kind that observes it
and has no observation, such as a missing start record or a unit that is not running, is
reported as `absent`, with the reason. Neither is left out.

## The start record

`/usr/lib/systemd/system/agent-.service.d/05-nobby-start-record.conf`, shipped by the package:

    [Unit]
    Wants=nobby-start-record@%n.service
    After=nobby-start-record@%n.service

`nobby-start-record@.service` is a unit of the harness. Its command is
`/usr/libexec/nobby-agents-harness/record-start %i`, as root, with that unit's own environment.
systemd starts it and waits for it before each start of the agent's unit: a start by a timer, by a
path unit, by `systemctl`, a restart by `Restart=`, and a transient unit named
`agent-NAME.run-ID.service` or `agent-NAME.cmd-ID.service`. `Wants=`: when it fails, the agent
starts. `After=` is required: without it systemd ran the record twice for each invocation of a
unit with `Restart=always`.

No command runs in the agent's unit. A command there with the `+` prefix runs as root with the
agent unit's environment, which gives an agent that can write its `EnvironmentFile=` code
execution as root through `LD_PRELOAD`
([#47](https://github.com/dendrobates/nobby-agents-harness/issues/47), `run-span.md` decision 1).
The version of this note of the morning of 2026-12-24 had `ExecStartPre=-+` and so had that
defect. It was not built.

It writes `/run/nobby-agents-harness/runs/UNIT/TIME.json`, mode 0600, in a directory of mode 0700,
both owned by root. TIME is `CLOCK_MONOTONIC` in microseconds, the clock of systemd's
`...TimestampMonotonic` properties.

- The facts of the "Started with" column, as the loaded unit has them at that moment. They are
  read from systemd over D-Bus (`org.freedesktop.DBus.Properties.GetAll`), which gives each value
  with its type: an argument that holds a space is one argument.
- The names of the environment variables and of the credentials, and the paths of
  `EnvironmentFile=`. No value of either, and no content of a file.
- Two digests (decision 14). Neither is over a property the record states whole (`LISTED` in `nobby_harness/start_record.py`: the user, the group, the limits and addresses, the bind paths), so a digest that differs states that something the record does not list differs. `settings`: one SHA-256 over every property of the interface
  `org.freedesktop.systemd1.Service` that systemd marks constant, name, type and value. The
  marking is `org.freedesktop.DBus.Property.EmitsChangedSignal` = `const` in the unit's
  introspection data, read at that moment, so a setting a later systemd adds is in the digest with
  no change to the harness. `resource_control`: one SHA-256 over the resource control settings,
  which systemd applies to a running unit and does not mark. They are a list in
  `nobby_harness/start_record.py`; a setting a later systemd adds is not in the digest until the
  list has it. A change in a value that is not recorded is reported as "a setting that is not
  recorded differs", with which digest.
- The time on both clocks, the unit file and the drop-ins systemd had loaded, and the invocation
  ID the unit had before this start.

Not in a digest: the properties of the interface `org.freedesktop.systemd1.Unit`, which are the
description, the conditions and the dependencies. `After` and `Requires` changed with no change to
the unit's files, when other units were loaded. Of all properties `systemctl show` prints for a
unit, 43 of 295 changed across a restart, a reload and a stop with no change to the files, so a
digest over all of them states nothing.

### The record of an invocation

Decision 18, 2026-12-25. Built in step 12.

systemd assigns the invocation ID when the unit starts, after the record is written, so the
record cannot hold it. What the record program can read is the ID of the unit's queued start
job, in the unit's property `Job`. PID 1 writes that ID as `JOB_ID`, with `JOB_TYPE=start`, in
the journal entries "Starting UNIT" and "Started UNIT", "Finished UNIT" or "Failed to start
UNIT", which carry `INVOCATION_ID`.

- The record program stores the job ID in the record.
- The reader has the invocation ID. It asks the journal of this boot for PID 1's entries with
  that `INVOCATION_ID` and `JOB_TYPE=start`, takes the `JOB_ID` of the first that has one, and
  takes the record of the unit with that job ID.
- Only entries of a start job are asked for, amended 2026-12-25 (step 15). PID 1 also writes
  "Stopping UNIT" and "Stopped UNIT" with the invocation that ends and the ID of the stop
  job. `systemctl restart` is one job, so that ID is also the job that starts the next
  invocation, and the next invocation's record holds it. Step 12 took the first entry with any
  job ID. A second outside review, of `ded3bbd`, found that an invocation whose start the
  journal no longer has then gets the record of the invocation after it. Run on both test
  targets: the journal vacuumed while an invocation with `MemoryMax=256M` ran, the limit
  changed to 128M, `systemctl restart`. The run span of the first invocation had `started`
  with 128M.
- Two records of the unit with that job ID: neither is taken, and the reader reports that
  which is the record is not known, amended 2026-12-25 (step 15). It needs systemd's 32-bit
  job counter to wrap within one boot. Step 12 took the first written.
- No time is compared. The times stay in the record, to be shown.
- No record with that job ID: the reader reports that no start record was written for this
  invocation. No journal entry with a job ID: it reports that the journal no longer has the
  start of this invocation, so its record is not known. It takes no other record. The run
  span then has the settings loaded when the run ended, with `loaded_after_run`, as with no
  record.
- When the unit is active as the record program runs, the start starts nothing: the program
  writes no record, says so on standard error and exits 0. The unit starts when it is inactive
  or failed, or when its automatic restart is queued (`activating`, `auto-restart-queued`).
- With no start job queued for the unit the program writes no record and exits 1.
- When the journal has no entry with a job ID, the reader asks it once to write what it holds
  (`journalctl --sync`) and reads once more: an entry of a start a moment before may not be
  written yet.
- The reader lists the unit's records before it asks the journal, so a unit with no record and
  a user who may not read the records cost no journal query.
- A record states `version` 2 and `job`. A record with no job ID is of no invocation. Records
  of version 1 were written by test builds only.

Job IDs count from the boot, and so do the records, which are under `/run`.

What was built through step 11 paired by time: the newest record written before
`InactiveExitTimestampMonotonic`. An outside review of `280e67a` found that this gives one
invocation the record of another, and the runs below confirmed it and found a second case. Each
was run on both test targets with a build of `main`, the same on both:

| Case | What the rule of step 4 returned |
|---|---|
| Invocation A recorded; the record unit masked; a memory limit changed; invocation B started | A's record for B. `nobby show` printed "10 of 11 facts agree, 1 does not" for B, a difference that does not exist |
| An automatic restart by `Restart=`, with `RestartSec=1` | The record of the invocation before. systemd sets `InactiveExitTimestampMonotonic` when it schedules the restart: 22.88 s, with the record of the new start written at 24.17 s and its process started at 24.18 s |
| A start that systemd skips, `ConditionPathExists=` of a path that is not there | A record is written and the unit gets no invocation ID. The next invocation whose record is not written gets it |
| `systemctl start` for a unit that is active | The record unit runs again and writes a record. Eight of them delete the record of the running invocation, since the 8 newest are kept |

The second case needs no failure. The test of step 7 checked that the run span of each of six
restarts had the kind `started`, and not which record it was read from: with settings that do
not change, the record of the invocation before has the same values.

A lower bound from systemd does not repair the rule: after a stop systemd unloads the unit, and
`InactiveEnterTimestampMonotonic` was 0 for the next invocation.

Not covered by decision 18: an invocation whose start the journal no longer has. A daemon that
runs longer than the journal keeps its entries has no start record known for it from then on.

Cost: one journal query for a pairing: 1 ms on both test targets, with a journal of 91 MB, and
`journalctl --sync` 4 to 5 ms.

`systemctl restart` of an active unit: the record program ran after the stop, saw the unit
`inactive`, and its record held the job ID of the new invocation.

What started the invocation is not in the record. systemd publishes it on the unit once it has
started, in the property `ActivationDetails`: the timer or path unit, and for a timer the time.
The reader takes it from there. It is empty for a start by `systemctl`, a restart and a start as a
dependency.

It keeps the 8 newest records of a unit and deletes older ones, so that the run span of an
invocation finds its record after later restarts. The run span deletes the directory of a
transient unit when its run ends (step 7). `/run` is not kept across a boot, and neither is an
invocation.

Limits:

- A drop-in cannot remove the dependency: systemd does not reset a dependency list on an empty
  assignment, and a unit with `Wants=` set to empty in a drop-in had a record at each start. Two
  things stop the record: an empty file named `05-nobby-start-record.conf` in the unit's own
  drop-in directory or in `/etc/systemd/system/agent-.service.d`, and masking the instance of the
  template unit. Only root can do either. The reader reports `absent` with that reason, and `nobby
  check` names the unit.
- A start that systemd refuses after the dependency ran, such as one over the unit's start rate
  limit, leaves a record with no invocation. No invocation has its job ID, so no reader takes
  it.
- A record unit that failed is listed by `systemctl --failed` while the agent's unit refers to it.
- The record of a transient unit of `nobby run` states the command as systemd has it, which begins
  with `/bin/sh -c`, the wrapper of `libexec/run-agent`; `sandboxed` is false for it though the
  command runs the sandbox. Steps 8 and 10 change what `nobby run` starts.
- systemd can be reloaded between the record and the start. The record is then of the earlier
  configuration. Not observed; the time between them was 7 to 13 ms.
- More than 8 starts of a unit before the run span of the first reads its record: that span has no
  record.
- System units. A user unit has no record.
- It adds about 50 ms to a start: 63 and 69 ms for a start with the record, 16 and 18 ms without,
  on the two test targets (20 starts each, a oneshot unit that runs `/bin/true`). A prototype in
  shell that recorded two properties added 21 ms.

## In force

Read by the harness from outside the agent, for a unit that is active:

- For each process in `cgroup.procs` of the unit: `/proc/PID/status` (the IDs, `NoNewPrivs`,
  `Seccomp`), `/proc/PID/ns/*` against those of PID 1, and `/proc/PID/mountinfo`. When the
  processes disagree, each is reported.
- `memory.max` and `pids.max` of the unit's cgroup.
- The network filter: `bpftool -j cgroup show`, `prog show`, `prog dump xlated` and `map dump` for
  the unit's cgroup. `bpftool` is `Recommends:` of the package. Without it, and for a user who is
  not root, the filter is `absent` with that reason.

For an address filter of systemd (`sd_fw_egress`, `sd_fw_ingress`) the read gives the addresses
allowed, the addresses denied, and whether every address is allowed or denied. systemd keeps the
verdict of an address in the value of its map entry, 1 allowed and 2 denied. `IPAddressDeny=any`
is not a map: the program sets the denied bit for every packet, an instruction no lookup precedes.
A packet is dropped when it is denied and not allowed. When a program does not have that form, it
is reported as not understood and nothing is concluded from it. Any other program attached to the
cgroup, such as the device filter, is named and not read.

A mount is reported writable when neither the mount nor its file system is read-only. That is the
mount's flag, not a statement that the agent's user may write there.

One read of a sandboxed agent with a filter took 271 and 302 ms as root on the two test targets,
most of it the calls of `bpftool`. Step 6 reads what is in force for the agent a command names,
not for every agent of a list.

An agent's process cannot change its IDs upward, leave its mount namespace or detach the
filter of its cgroup with the privileges the unit gives it. It can change its own command
line and environment, which is why neither is read here.

A unit that is not active has nothing in force: every fact is `absent`, reason "not running".

## How an agent runs

| Value | Rule, the first that holds |
|---|---|
| not known | systemd did not answer |
| `daemon` | The sandbox is given `--daemon` or one of its earlier names; or `TriggeredBy=` is empty and `Restart=` is not `no` |
| `scheduled` | `TriggeredBy=` names a timer |
| `triggered` | `TriggeredBy=` names a unit and none is a timer |
| `manual` | None of the above |

Built (steps 1 to 3), unchanged: `mode`, `stays`, `triggers`, `sandboxed`, `timer_not_started`,
and `nobby.agent.mode` on spans.

## The reader's output

`nobby show AGENT --json`, section `facts`: one object for each fact of the table, with the
keys `loaded`, `started`, `in_force`, and section `declared` for the unit's files. Each is `{"value", "source", "at"}`, or
`{"status": "not_observable"}`, or `{"status": "absent", "why"}`. `started` also has the
invocation ID it was paired with. A fact has `"agree": false` when two kinds that both observed it differ, with
the pair that differs.

When a fact agrees (decision 15):

| Fact | Loaded and started with | With what is in force |
|---|---|---|
| Command | The argument lists are equal | Not compared |
| How it runs | The mode, the triggering units and `Restart=` are equal | Not compared |
| User and group | Equal | Each process of the unit has that user's and that group's ID as all four of its IDs |
| No new privileges | Equal | Set for every process |
| Memory limit | Equal | The cgroup's limit is that number, as the kernel rounds it to a page |
| Network | The address lists are equal | For each direction the filter allows the allow list and denies the deny list, as sets of networks, "every address" included. A filter that is not understood is compared with nothing |
| Paths | The sandbox's path options and the bind paths are equal | In the processes inside the sandbox each `--rw` path is a writable mount, each `--ro` path a read-only mount, each `--tmp` path a writable tmpfs. Other writable mounts are listed and not judged |
| Namespaces | The sandbox's options are equal | The processes inside the sandbox have their own cgroup, ipc, mnt, pid, user and uts namespaces; not pid with `--host-pids` or `--systemd` |
| Environment, credentials | The names are equal | Not compared |
| Every other setting | The two digests are equal | Not compared |

The processes inside the sandbox are those whose mount table is not PID 1's. What was started with
is compared with what is in force by the same rules. A fact whose loaded value differs from the
started one and is the one in force has `applied`: systemd applied the change to the running unit.
A comparison that cannot be made, such as a user this machine does not have, is reported with its
reason and is not a difference.

A user who is not root reads loaded, and in force except the namespaces and the filter. The start
record is readable by root alone: `started` is then `absent` with that reason.

`nobby show AGENT` and `nobby check` read the three kinds. `nobby list` reads loaded and started,
8 ms for an agent, and not what is in force, about 260 ms for an agent with a filter.

| The kinds that differ | What it states |
|---|---|
| The files and the loaded unit (`NeedDaemonReload=yes`) | The files changed and systemd has not read them |
| Loaded and started with | The running invocation was given an earlier setting. For a setting systemd applies without a restart this is not a defect: see the next row |
| Started with and in force, or loaded and in force | A setting is not what constrains the agent. For the network filter and the memory limit, in force follows loaded after a reload |

`nobby show AGENT` prints, for each fact that does not agree, the loaded value and one sentence
under it, then one line `evidence` that states how many facts agree, how many could not be
compared and why, and once the command that makes the running agent use what is loaded. When every
fact agrees it prints that one line. `nobby list` prints a line under its table for each agent
with a fact whose loaded value is not the started one. `nobby check` prints a note for each fact
that does not agree, with every kind read. No command refuses because of one, and none reloads or
restarts. `nobby show AGENT --json` has the same sentences as `said` in the section `facts`, which
Nobby Desktop shows in the Activity view.

`read_by_systemd` of `declared` is systemd's `NeedDaemonReload`, negated. systemd also reports
that a reload is needed when the file of another unit changed, so the sentence states what systemd
reports and not that this unit's files changed.

This replaces `differences` and `notes` of step 2, and the test `started_before_change`, which
compared the modification time of the unit's files with the start of the process.

## A unit that runs no sandbox

It is an agent. Commands that work through systemd apply to it. `nobby paths add`, `nobby paths
remove` and `nobby exec` change and run nothing and print one sentence: the unit runs no
`libexec/sandbox`, and its access to files is what its unit and its user allow. Its paths and
namespaces in force are what the kernel reports, as for any agent. When systemd does not answer,
whether the unit runs the sandbox is not known, and these commands read the unit file as before.

Whether an agent is a daemon is read in one place, `agent_config.stays()`, from what systemd has
loaded. `nobby run`, `nobby remove`, `nobby paths` and `nobby user set` read it there; none reads
the text of a unit file for it.

## Commands that change a unit

For a packaged unit the command writes the changed unit to `/etc/systemd/system`, which is a
copy of the package's file with the change (`unit-location.md`, decision 1, "The copy"). The
preview states the copy as an effect. No command writes under `/usr/lib` or `/run/systemd`.
`nobby approvals on` and `off` and `nobby telemetry on` and `off`, which ask no question
otherwise, ask one before they write a packaged unit, and take `--yes` (`unit-location.md`,
decision 3). `nobby remove` refuses a packaged unit.

## `nobby run`

`nobby run AGENT` starts the agent's own unit: `systemctl start --wait`, with the lines of that
invocation from the journal (`_SYSTEMD_INVOCATION_ID`), and the invocation's exit status as its
own (`nobby_harness/run_unit.py`). There is no second unit and no copy of a setting. When the unit
is already running, nothing new is started, `nobby run` says so and prints what the unit writes
from then on ("A unit that is running already", below). For a daemon agent `nobby run` does what it does today. The output is lines of the
journal: no terminal, no input, both streams together.

The exit status and the invocation ID are read from PID 1's journal entries about the unit, not
from `systemctl show`: systemd unloads a unit that has ended, and then reports no invocation and
no result for it. journald writes what a process printed some time after PID 1's entry that the
unit ended, so the last lines are read after `journalctl --sync`; without it, between a third and
three quarters of 3001 lines were there at once.

An entry of the unit that has no `_SYSTEMD_INVOCATION_ID` is printed as this invocation's while no
later invocation of the unit has begun. journald looks up a unit's invocation ID when it writes an
entry, and for a process that ended at once the unit has ended by then: its lines have the unit
and no invocation ID. That is the race of systemd issue 2913, which its maintainers state cannot
be closed without a change to the kernel. It was seen in 2 of 6 runs on Ubuntu 26.04.1, and it
lost every line of one run on Ubuntu 26.10 in the first build of this step. So selecting a run's
lines by `_SYSTEMD_INVOCATION_ID` alone is not correct, which the prototype of this section did.

A unit that is running already (step 13). Through step 12 `nobby run` said that nothing new was
started and then ran `systemctl start --wait`. An outside review of `280e67a` found that this
starts a second invocation when the first ends between the two, and a run on both test targets
confirmed it. Now `nobby run` issues no command to systemd for a unit that is running:

- It waits for PID 1's journal entry that the invocation ended, which the follower of the
  unit's journal gives it.
- An entry can be lost. Every 3 seconds it asks systemd for the unit's `ActiveState`,
  `SubState` and `InvocationID`, and stops waiting when the unit holds another invocation, or
  is `inactive` or `failed`, amended 2026-12-25 (step 16).
  Step 13 stopped only when the unit held another invocation ID. systemd keeps the ID of a
  `failed` unit until it is reset, and of an `inactive` one for under 3 s (both test
  targets), so for a joined run that failed and whose entry was lost that wait had no end. A
  second outside review, of `ded3bbd`, found it.
- The exit status is the joined invocation's, from PID 1's entries, as for a run it started.
- The invocation ended and the journal has no entry of how: it says so, with status 1.
- systemd gave no answer five times in a row: it says that whether the invocation has ended
  is not known, with status 1.
- Nothing is started after the joined invocation ends.

A run `nobby run` starts (step 16). The invocation it reports is the first one PID 1 writes
"Starting UNIT" for after the journal cursor. Through step 15 it was the first invocation
PID 1 named after the cursor, which is an earlier invocation when one ended between the cursor
and the start: the earlier one's result was reported, and the output of the run started was
not printed. The same review found it; it was not made to happen on a machine. A unit systemd
reports as running with no invocation ID is neither started nor joined, and `nobby run` says so
with status 1. A unit with `Restart=` is a daemon agent, which `nobby run` restarts and follows
by another path, so a pending automatic restart does not reach this code.

Not taken: `systemctl start --wait` with a comparison of invocation IDs afterwards, which finds
the second run after it has happened; a wait by asking systemd alone, since systemd unloads a
unit that has ended and reports no result for it.

The run span of such a run has no `nobby.run.trigger`: systemd names no unit for a start by
`systemctl`, and `nobby run` is one. Through step 7 a run by `nobby run` had `manual`. As a user
who is not root, for a user's own unit, `nobby run AGENT` still runs the agent's command in a
transient unit with `libexec/run-agent`. That form of `libexec/run-agent` (no command), the name
`agent-NAME.run-ID.service` and what reads it in `peer.py` and `run_span.py` are not removed in
step 8.

`nobby run AGENT -- COMMAND` is another command in a transient unit with the agent's settings,
as today. It is not the unit, and what it shows is evidence about a new transient unit. Its
arguments are passed to systemd unchanged: systemd expands `$NAME` and `${NAME}` in a
transient unit's command as it does in the unit's own (tested).

The probe of `nobby show` runs in such a transient unit. Its lines are labelled as what a new
run is given, not as what the running agent has.

## `nobby exec`, and a command the harness runs for its own purpose

Two things are separate ([#114](https://github.com/dendrobates/nobby-agents-harness/issues/114)).

**`nobby exec AGENT -- COMMAND`** is the owner's command inside the running agent. It gets
the environment of the agent's process, as before: the owner asked for a command where the
agent is. It enters the cgroup namespace of the agent's process as well as the mount, PID, IPC
and UTS namespaces. The process is written into the agent's cgroup before the namespaces are
entered, as before, so its own cgroup is inside the namespace it enters.

**A command the harness runs for its own purpose** is the agent's own program, run by
`nobby keys grant`, `nobby telemetry on` and `off`, and `nobby network limit` and `open`.
Through step 9 it ran through `nobby exec` when the agent was running, with the environment
read from `/proc/PID/environ`, which the agent's process chooses. It now runs in a transient
unit, whether the agent is running or not, as `nobby telemetry` already ran it for a stopped
agent. The harness reads nothing of the agent's process for it.

- The environment is what systemd gives a unit with the agent unit's `[Service]` lines. A
  variable the agent's process added to itself is not in it.
- The command's arguments and its input are passed to the unit through a pipe, and a
  program of the harness inside the sandbox reads them and becomes the command. They are
  not in the transient unit's `ExecStart=` or its description, which any user reads with
  `systemctl show` and which systemd writes to the journal: `nobby keys grant` passes a
  token as an argument of Hermes Agent's own command.
- `nobby keys grant` no longer refuses an agent that is not running. It restarts the agent
  after its commands, as before, which starts it. `nobby network limit` and `open` keep
  their own test of whether the agent is active: `open` for an agent of a kind with settings
  of its own that is inactive or failed still requires `--stopped`, and leaves those
  settings. With a transient unit `open` could revert them itself; that is not built
  ([#158](https://github.com/dendrobates/nobby-agents-harness/issues/158)).

What differs from a command inside the running agent, measured:

| | Inside the running agent | In a transient unit |
|---|---|---|
| The agent's state directory and the paths its unit grants | The same files | The same files |
| `/tmp` | The agent's | Its own |
| Processes it sees | The agent's | Its own |
| cgroup and `MemoryMax=` | The agent's | Its own unit, with the same limit |
| Time for `/bin/true` | 80 ms | 85 ms |

Not enforced, in either form: the command is the agent's program, at a path the agent can
often write, run as the agent's user. A compromised agent runs its code in it. The command
is given nothing the agent does not hold, and what it prints is not evidence.
`docs/threat-model.md` states this.

Not enforced: an `EnvironmentFile=` of the unit that the agent can write is read by systemd
for the transient unit too.

Not enforced: while the command runs, its arguments are in the machine's process list, and
in the output of `systemctl status` for the transient unit, which lists the unit's
processes. Every user of the machine reads both. That holds for any process, and held for a
command inside the running agent.

Built: `nobby_harness/own_command.py` and `libexec/command-from-pipe`. The pipe carries the
number of bytes of the command, the command as a JSON array, then the command's input.
`keys_cli`, `hosts_cli` and `telemetry_cli` call `own_command.run()`. `nobby telemetry`
retried its command after a restart until the agent was up; it no longer does. The retries of
`nobby keys grant` and `nobby network limit` for a command that fails stay as they were.
`agent_cli.inside()` keeps the parameters `input` and `capture`, which no code of the harness
uses now.

The transient unit is built by `libexec/run-agent` from the text of the unit's files, as
`nobby run AGENT -- COMMAND` is. That is the declared kind, and a unit whose files changed
since systemd read them gets the files' settings. `systemd-run --wait` reports success when
the start job failed ([#155](https://github.com/dendrobates/nobby-agents-harness/issues/155)); the check of
[#116](https://github.com/dendrobates/nobby-agents-harness/issues/116) for mounts stays.

The time of such a command is bounded by systemd, on the transient unit (step 14). Through step
13 `own_command.run()` stopped waiting after 300 seconds and the unit stayed: on both test
targets its command was still running after the harness had given up. `libexec/run-agent
--max-seconds N AGENT -- COMMAND` sets `RuntimeMaxSec=N` and `TimeoutStopSec=10`, after the
unit's own settings. `own_command.run()` passes 300 and waits 30 seconds longer, so that the
result it returns is the unit's. A command that failed at or after 300 seconds is reported with
the sentence that systemd stopped its unit. `nobby run AGENT -- COMMAND` passes no bound. Not
taken: the harness stopping the unit when its own wait ends, which does nothing when the `nobby`
process is killed first.

## The runtime directory of a running agent

A transient unit the harness starts for an agent had the agent unit's `RuntimeDirectory=`,
which every unit `nobby new` and `nobby adopt` write has. When the transient unit stopped,
systemd removed that directory: `nobby show AGENT` and `nobby run AGENT -- COMMAND` removed
`/run/nobby-agents/AGENT` on the machine while the agent ran
([#157](https://github.com/dendrobates/nobby-agents-harness/issues/157)).

The effect:

- For an agent in a sandbox, none. `libexec/sandbox` puts an empty read-only tmpfs at
  `$XDG_RUNTIME_DIR` inside the sandbox. The agent cannot write there, and that tmpfs stays as
  it is when the directory on the machine is removed.
- For a unit that runs no sandbox and has a `RuntimeDirectory=`, its processes use the
  directory on the machine, and lost it.

The first version of this section, of the issue and of the changelog entry said that what the
agent had written there was deleted, and that it was a daemon agent's directory. Both were
wrong: the file in the test was written by root from outside the agent.

Every transient unit the harness starts for an agent sets `RuntimeDirectoryPreserve=yes`.
The agent's own unit removes the directory when the agent stops. A transient unit started
while the agent is stopped leaves an empty directory until the agent next stops, or the
machine restarts.

## The run span

Its attributes that describe the unit's settings (the mode, the model services, the network, the
memory limit, the owner) are taken from the start record of the invocation the span is for, and
the span has `nobby.settings.kind` = `started`. Through 0.8.6.1 they were read after the run; they
still are when no record is found, and the span then has `loaded_after_run`. The record is the one with the ID of the job
that started the invocation ("The record of an invocation"). `NOBBY_AGENT`, `NOBBY_OTEL`, `NOBBY_OTEL_SERVICE` and
`NOBBY_AGENT_KIND` are read after the run: a start record holds no value of a variable.

For a run by `nobby run AGENT`, through step 7, the settings are read after the run from the
agent's unit, as before. The run span's program deletes the start records of a transient unit of
`nobby run` when that unit ends.

Not changed: the settings the telemetry proxy adds to the spans of an agent's own process, and
those on the spans of the key proxy and the egress proxy, are read from systemd during the run.
Those services do not run as root and cannot read a start record.

## Defects of systemd found

Reported upstream, not worked around (maintainer's rule, 2026-12-24). [#155](https://github.com/dendrobates/nobby-agents-harness/issues/155): `systemd-run --wait`
reports success when the start job failed. [#156](https://github.com/dendrobates/nobby-agents-harness/issues/156): `systemctl show` prints a command's arguments
unquoted ([systemd #40079](https://github.com/systemd/systemd/issues/40079)). `nobby run AGENT` no longer uses `systemd-run`; `nobby run AGENT --
COMMAND` keeps the check of [#116](https://github.com/dendrobates/nobby-agents-harness/issues/116) until a corrected systemd is in both test targets.

## Not implemented

- A probe run inside the running agent. It runs as the agent's user, where a compromised
  agent can interfere with it, so its result is a fifth kind of evidence, not "in force".
- A user unit (`systemctl --user`).
- The user namespace of the agent in `nobby exec` ([#114](https://github.com/dendrobates/nobby-agents-harness/issues/114), first part).
- An ID-mapped mount that follows a link
  ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107)): its own note.
- Network segregation: release 0.8.8 (decision 12). Its test uses "In force" of this note.

## Design decisions

| # | Decision | Taken |
|---|---|---|
| 1 | A command that acts on an agent acts on what systemd has loaded. The unit file's text is read by the commands that write it | 2026-12-23, restated 2026-12-24 |
| 2 | The word for how an agent runs states what starts it | 2026-12-23 |
| 3 | A difference is reported. No command refuses because of it or resolves it | 2026-12-23 |
| 4 | A unit that runs no sandbox is an agent, with the commands that apply to it | 2026-12-23 |
| 5 | Release 0.8.7 holds reads, `nobby run`, the commands that change a unit, `nobby exec` | 2026-12-23, extended by 12 |
| 6 | What an invocation started with is recorded by a program of the harness that systemd runs before the agent's command. It runs in a unit of the harness, never in the agent's unit | 2026-12-24, the second sentence the same day |
| 7 | What is in force is read from the kernel, from outside the agent. No probe inside the running agent | 2026-12-24 |
| 8 | The reader's output is by fact, with the value of each kind of evidence, its source and its time | 2026-12-24 |
| 9 | `nobby run AGENT` starts the agent's own unit | 2026-12-24 |
| 10 | The start record holds the reported facts, the names of environment variables and credentials, no value of either, and one digest | 2026-12-24, the digest replaced by 14 |
| 11 | The network filter is read with `bpftool`, a recommended package | 2026-12-24 |
| 12 | Release 0.8.7 holds this note whole. Network segregation is release 0.8.8 | 2026-12-24 |
| 13 | Declared is the unit's files and whether systemd has read them, with no value for each fact. `systemd-analyze security --offline` was tested as a source of declared values and is not one | 2026-12-24 |
| 14 | Two digests: one over the properties of the service that systemd marks constant, and one over the resource control settings by a list in the harness. Not one over every property | 2026-12-24 |
| 15 | When a fact agrees between two kinds is a rule for each fact, stated under "The reader's output". The paths and namespaces of the sandbox are judged by what the unit grants; other writable mounts are listed and not judged. `nobby show` and `nobby check` read every kind; `nobby list` reads loaded and started | 2026-12-24 |
| 16 | A command the harness runs for its own purpose runs in a transient unit with the environment systemd gives the unit, running agent or not. `nobby exec` keeps the environment of the agent's process, for the owner's command. In place of removing `LD_*` and setting `PATH` | 2026-12-24 |
| 17 | Every transient unit the harness starts for an agent sets `RuntimeDirectoryPreserve=yes` | 2026-12-24 |
| 18 | A start record is paired with its invocation by the ID of the start job, which the record holds and PID 1 writes to the journal with the invocation ID. No time is compared, and when there is no pair no other record is taken. In place of "the newest record written before the invocation began" | Taken 2026-12-25 |

## Unresolved design decisions

None.

## Implementation steps

Each stops for review. Steps 1 to 3 are built.

1. `agent_config.py`.
2. `nobby list`, `nobby show`, `nobby check`, `--json`: how an agent runs.
3. The spans and Nobby Desktop: how an agent runs.
4. The start record: `libexec/record-start`, `nobby-start-record@.service` and the drop-in.
   Nothing reads it.
5. In force: the reads of the kernel. Nothing uses them.
6. The reader returns the facts by kind; `nobby show`, `nobby list`, `nobby check`, `--json`,
   Nobby Desktop. `differences`, `notes` and the modification-time test are removed.
7. The run span takes the unit's settings from the start record.
8. `nobby run AGENT` starts the unit.
9. Commands that change a unit: the copy, and the sentence for a unit with no sandbox.
10. `nobby exec` enters the cgroup namespace, and `RuntimeDirectoryPreserve=yes` (first part).
    A command the harness runs for its own purpose runs in a transient unit, with its
    arguments and input through a pipe (second part).
11. Guides, man pages, `threat-model.md`, `direction.md`, changelog, release notes.
12. Decision 18: the record holds the job ID, and the two readers pair by it.
13. `nobby run AGENT` issues no start for a unit that is running.
14. systemd bounds the time of a command the harness runs for its own purpose.
15. The reader asks the journal for entries of a start job only, and takes neither of two
    records with one job ID.
16. `nobby run AGENT`: a joined wait ends when the unit is inactive or failed, and a run it
    starts is the invocation PID 1 writes "Starting UNIT" for.

## Test coverage

The first version of this note, steps 1 to 3:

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

Step 4, offline: `tests/test_start_record.py`, 25 tests, with the two answers of `busctl` built by
the test. They cover the record's fields, that no value of a variable or of a credential is in the
file, the two digests (what changes each and what changes neither, and a property a later systemd
marks constant), the file's mode and the 8 records kept, each refusal, and the packaged files. Ten
changes to the program each failed a test, among them a digest over every property, a value kept,
and the Unit interface in the digest. Not failed by a test: the mode given to `open()`, because
the program's umask gives the same mode.

Step 4, on both test targets with a test build of the package (`0.8.7-0ppa1~test202612241334`),
2026-12-24, the same on both:

- An agent from `nobby new`, started by `systemctl`: one record, mode 0600 in a directory of mode
  0700 owned by root, `mode` `manual`, `sandboxed` true, the command of 7 arguments, 228
  properties in `settings` and 60 in `resource_control`. A user who is not root could not list the
  directory.
- A daemon with no sandbox: the record was written 5.3 and 5.6 ms before
  `InactiveExitTimestampMonotonic`; after a restart a second record held the first invocation's ID
  as `previous`.
- A unit with `Environment=`, `EnvironmentFile=`, `LoadCredential=` and `SetCredential=`: the
  names were in the record and no value was. Its `EnvironmentFile=` set `LD_PRELOAD` to a file
  that does not exist: the dynamic loader's message was in the agent's journal once and not in the
  record unit's.
- A unit that fails and restarts every second: 5 invocations, 5 records. With more than 8
  restarts: 8 records.
- A unit started by a timer: `mode` `scheduled`, and `ActivationDetails` named the timer during
  the run.
- `nobby run AGENT`: exit 0, and a record in a directory named for the transient unit.
- With the record program replaced by `/bin/false`: the agent's start exited 0, no record, and the
  record unit was listed as failed.
- `Wants=` set to empty in a drop-in of the unit: a record at each start. An empty drop-in of the
  same name for the unit, and the instance masked: no record, and the start exited 0.
- `lintian` printed no error and no warning; its 4 informational and 11 pedantic tags name no
  file of this step. `systemd-analyze security` gave the record unit 3.5.

Not tested in step 4: a start at boot; a reload between the record and the start; a unit of a
package; the upgrade of an installed release to this one with agents running.

Step 5, offline: `tests/test_in_force.py`, 18 tests, with `/proc` and the cgroup tree as
directories of the test and `bpftool` a function that gives answers copied from bpftool 7.7.0.
They cover the four forms of a filter (an allowlist, every address denied, a denylist, with a
counting map), a program of another form, an answer `bpftool` did not give, the processes with
their IDs, namespaces and mounts, the limits, what a user who is not root may not read, and a unit
that is not running. Twelve changes to the module each failed a test.

Step 5, on both test targets with a test build (`0.8.7-0ppa1~test202612241347`), 2026-12-24, the
same on both:

- Five units with `IPAddressDeny=` and `IPAddressAllow=` in the four forms and none: for each, the
  addresses read from the kernel were the ones `systemctl show` reports, `deny_any` was true where
  `IPAddressDeny=any` was set and false for the denylist, every program was understood, and the
  unit with no setting had no program. With `DevicePolicy=closed` the device filter was named and
  not read.
- `MemoryMax=256M`, `TasksMax=40`, `User=nobody` and `NoNewPrivileges=yes`: `memory.max`
  268435456, `pids.max` 40, the four IDs 65534, `NoNewPrivs` set.
- A drop-in with one more allowed address and `MemoryMax=128M`, after `daemon-reload`, the same
  process: both were in force.
- An agent from `nobby new` with `nobby network limit`, running: three processes with the agent's
  IDs; the two inside the sandbox had their own cgroup, ipc, mnt, pid, user and uts namespaces and
  the machine's net namespace, and 48 mounts, of which the agent's state directory and
  `/proc/sys/fs/binfmt_misc` were writable mounts; the filter allowed `127.0.0.1/32`,
  `127.0.1.2/32` and `::1/128` and denied every other address.
- The same read by a user who is not root: the IDs, the mounts and the limits; no namespace; the
  filter `absent`.
- A unit that is stopped and one that does not exist: not running.
- `bpftool` 7.7.0 and 7.8.0, from the package `bpftool`, were in both images and not installed by
  hand.

Not tested in step 5: a filter set with `IPIngressFilterPath=` or `IPEgressFilterPath=`; a unit
with `Delegate=` and cgroups of its own; a seccomp filter; a default install of Ubuntu Server, for
`bpftool`.

Step 6, first part, offline: `tests/test_evidence.py`, 25 tests (one runs only as a user who is
not root). They cover a running sandboxed agent whose kinds agree, each fact differing between
each pair of kinds, a change systemd applied, the pairing of a start record by time, each kind
missing with its reason, and the files. Fourteen changes to the module each failed a test.

Step 6, first part, on both test targets with a test build (`0.8.7-0ppa1~test202612241404`),
2026-12-24, the same on both: for an agent from `nobby new` with `nobby network limit`, running,
all 11 facts agreed as root, in 259 ms; as a user who is not root the user, the privileges, the
memory limit and the paths agreed and the other facts had one kind, each with its reason. After
`MemoryMax=` and one more address in a drop-in and `daemon-reload`: the memory limit and the
network differed between loaded and started and had `applied`, and the digest of the resource
control settings differed. After the command and `User=` were changed and loaded: the command
differed between loaded and started, the user also between loaded and in force. With the file
changed and not loaded: `read_by_systemd` false. After a restart: 11 facts agreed. A daemon with
no sandbox: 11 facts agreed, the paths and namespaces with the reason they were not compared. A
unit started by a timer: `started_by` named the timer.

Step 6, second part, offline: `tests/test_evidence.py` has 35 tests with what the commands print,
and `tests/test_agent_state.py`, `tests/test_desktop_client.py` and `tests/test_start_record.py`
cover `nobby list`, `nobby show`, `nobby check`, the two JSON sections, the Desktop's rows and the
digests without the listed properties. `differences`, the notes `not_loaded` and
`started_before_change`, and the comparison of file modification times are removed from
`agent_config.py`.

Step 6, second part, on both test targets with a test build (`0.8.7-0ppa1~test202612241429` and a
later one of the same day), 2026-12-24, the same on both. For a running sandboxed agent, as root,
`nobby show` printed `evidence   11 facts: loaded, started with and in force agree` before the
probe; as a user who is not root, `4 of 11 facts agree. 7 could not be compared` with the three
reasons. After a drop-in with `MemoryMax=`, one more address and `ProtectHome=`, and the command
and `User=` changed in the unit file, all loaded and the agent not restarted: `nobby show` printed
the command and the user as differing from the start, the memory limit and the network as changed
and in force, a setting that is not listed, and `6 of 11 facts agree, 5 do not` with the restart
command once; `sudo nobby list` named the five under its table; `nobby list` as a user who is not
root said that root reads this; `sudo nobby check` had one note for each; `nobby show --json` had
the two sections with status `ok` and the same sentences in `said`. With the file changed and not
loaded: the line `unit files`. After a restart: 11 facts agreed. `nobby list` for three agents
took 116 ms as a user. `nobby check` exited 1 on these machines; which section set that was not looked at. A note of this section does not count in the exit status (offline test).

Not tested in the second part of step 6: Nobby Desktop's window; a unit of a package; `nobby
check` with an agent whose filter is not understood.

Not tested in the first part of step 6: a unit of a package; an agent started before the release
was installed; `--host-pids`, `--systemd`, `--tmp` and `--hide` on a machine.

Step 7, offline: 10 tests in `tests/test_run_span.py` (class `TheStartRecord`) and 3 in
`tests/test_start_record.py` (class `Found`): the settings of the start record and not those
loaded after the run, the pairing on both clocks, a record that cannot be read or is of another
unit, a run by `nobby run`, and the deletion of a transient unit's records and of no other. Seven
changes to the two modules each failed a test, one of them after a test was made stricter; an
eighth, the record of the transient unit used for a run by `nobby run`, changes nothing, because
those records are deleted first.

Step 7, on both test targets with a test build of 2026-12-24, the same on both. A oneshot unit
with `User=nobody`, `MemoryMax=256M` and an address filter, whose file was replaced with
`User=daemon`, `MemoryMax=128M` and no filter and loaded while it ran: its run span had
`nobby.settings.kind` `started`, `process.owner` `nobody`, `nobby.memory.max` 268435456 and
`nobby.network.limited` true. A unit that fails and restarts every 300 ms: 6 run spans, each
`started`, paired through the journal. A unit with an empty drop-in of the start record's name:
`loaded_after_run`. `nobby run AGENT`: `loaded_after_run` and `nobby.run.trigger` `manual`; after
it and after `nobby run AGENT -- /bin/true` no directory of a transient unit was left. No unit was
left failed. `systemd-analyze security` gave the run span unit 4.0.

Not tested in step 7: a run that ends while systemd is being reloaded; the run span of a unit of a
package.

Step 8, offline: `tests/test_run_unit.py`, 11 tests, with `systemctl` and `journalctl` as scripts
of the test. They cover the lines printed and those of another invocation that are not, an entry
with no invocation ID, the last lines read after `journalctl --sync` from the last entry printed,
the exit status of the main process, a signal and a limit, a unit that is running already, a unit
systemd does not start, and that nothing is started when the journal cannot be read. Ten changes
to the module each failed a test.

Step 8, on both test targets with a test build of 2026-12-24, the same on both, as root. `nobby
new` ran the new agent once and `nobby run` ran it again: its lines, `status 0`, no transient unit
named `agent-NAME.run-`, one directory of start records, and run spans with `nobby.settings.kind`
`started` and no `nobby.run.trigger`. A unit that writes to both streams and ends at once: its
three lines in order with their spaces, in 30 of 30 runs. Exit status 3: `status 3`. 3001 lines,
five runs: 3001 lines in order each time. A unit that was running already: the sentence that
nothing new was started, then its remaining line. A command that does not exist: systemd's two
lines and status 203. A run the memory limit ended: `oom-kill` and status 1. A name with no unit:
systemd's message and status 5. `nobby run AGENT -- COMMAND`: as before. One run of `/bin/true`
took 142 and 154 ms.

What step 8 changes for an owner: a run that fails leaves the agent's unit in the state `failed`,
as a run by its timer does; before, the transient unit was collected. Not tested in step 8: Ctrl-C
during a run; a daemon agent; `nobby adopt`'s first run; a unit with `Restart=`. As a user who is
not root `nobby run` of a system agent prints `no unit`, which is the behaviour before this step.

Step 9, first part, offline: tests in `tests/test_paths_cli.py` (class `NoSandbox`),
`tests/test_user_set.py` and `tests/test_agent_state.py`: `nobby paths add` and `remove` for a
unit that runs no sandbox write nothing, ask systemd for nothing and print the sentence; `nobby
exec` prints it; `nobby run` restarts and follows a unit that systemd has loaded as a daemon;
`nobby user set` restarts a daemon that is starting, and does not when the unit file has
`--daemon` and systemd gives no answer.

Step 9, first part, on both test targets with a test build of 2026-12-24, the same on both. For a
running unit with `Restart=always` and no sandbox: `nobby paths add`, `nobby paths remove` and
`nobby exec` each printed the sentence and exited 1, the unit file's SHA-256 was unchanged and the
unit kept running; `nobby run` restarted it and followed its log, though its file has no
`--daemon`. For an agent from `nobby new`: `nobby paths add` and `nobby run` as before. Not
tested: `nobby user set` and `nobby paths` for a daemon that is starting, on a machine.

`tests/run-all` on the development machine: one run of 19 on 2026-12-24 reported one failed test
file of 57; its output was not kept, so the file is not known. A test of
`tests/test_run_unit.py` that depended on how fast a script of the test ran was made independent
of it; that test passed 12 of 12 times under load before the change, so it is not shown to be the
one that failed. The suite was then run 45 times with its output kept: 2 runs failed, both in
`tests/test_keys_cli.py`, in a test that asserted that a token's random characters were not two
given characters. That file alone failed 14 times in 3000 runs. The test was corrected in
`2d8ea07` and then passed 1000 of 1000 runs. No other file failed in the 45 runs. Three failures
in 64 runs is more than the rate of that test alone predicts (1 in 214), so a second, less
frequent failure by chance is not excluded.

Step 9, second part (`nobby paths`, `nobby user set`, `nobby approvals` and `nobby telemetry` for a packaged unit): the tests and the
run on both test targets are in `unit-location.md`, "Test coverage". That run also covers what
steps 4, 6 and 7 had not tested: the start record, the four kinds of evidence and the run span of
an agent whose unit a package installed.

Step 10, first part, offline: `tests/test_run_agent.py` (every transient unit has
`RuntimeDirectoryPreserve=yes` as its last setting, after one of the unit's own, and for the
unit's own command too) and `tests/test_agent_cli.py` (the cgroup namespace among those entered,
by an open file for root). Three wrong changes, each made alone, each failed a test.

Step 10, first part, on both test targets with a test build of 2026-12-24, the same on both, for a
unit from `nobby new` with the command `/bin/sleep 600`. The unit had `RuntimeDirectory=` and
`XDG_RUNTIME_DIR` as `nobby new` writes them; the test added the same two lines again. One file
was written into the directory on the machine by root, from outside the agent:

- Before this part, `nobby show` and `nobby run AGENT -- /bin/true` each left the machine
  without `/run/nobby-agents/AGENT` while the agent ran ([#157](https://github.com/dendrobates/nobby-agents-harness/issues/157)). With it, the directory and that
  file were in place after `nobby show`, `nobby run AGENT -- /bin/true` and
  `nobby exec`. The directory was removed when the agent stopped. `nobby run AGENT -- /bin/true`
  for the stopped agent left an empty directory, which was removed when the agent next ran and
  stopped.
- With a build of the tag `v0.8.6.1`, the same on both targets: `nobby show` and
  `nobby run AGENT -- /bin/true` removed the directory on the machine, and `nobby exec` did not.
  Inside the sandbox of the running agent, `$XDG_RUNTIME_DIR` was an empty read-only tmpfs
  before `nobby show` and after it: the file the agent's command tried to write there at its
  start did not exist.
- `nobby exec` as root: the command read `0::/` from `/proc/self/cgroup`, as the agent's own
  process does, and was in the cgroup, mount, PID, IPC and UTS namespaces of the agent's
  processes. From the machine its cgroup was the agent unit's. `nobby show` printed that 11 facts
  agree. The exit status of the command was passed on.
- `nobby exec` as the agent's user: the command stays in the caller's cgroup, as before, which
  is outside the namespace it enters, and it read that cgroup as a path that begins with `/../`.
- For a unit whose sandbox has `--cgroup`, with `Delegate=yes`: the agent has the machine's
  cgroup namespace, and the command read the unit's cgroup path.

Step 10, second part, offline: `tests/test_own_command.py` runs `libexec/command-from-pipe` for
real, with a script in place of `libexec/run-agent` that writes down its arguments: the command,
its arguments and its input reach the program, input of 320,000 bytes arrives whole, the
arguments of the helper are the agent and `command-from-pipe` alone, what is not the form is
exit 125 and runs nothing, a program that cannot be started is exit 127. The tests of
`nobby keys`, `nobby network` and `nobby telemetry` have one way to run the agent's own command.
No transient unit is started offline.

Step 10, second part, on both test targets with a test build of 2026-12-24, the same on both. The
agent's own program was a mock: a script named `hermes` that writes down its arguments, its
input and its environment, and as the agent adds `LD_PRELOAD` and one more variable to its own
environment.

- A command run the earlier way, as the transient unit's command line: the journal had one line
  with its argument, the line systemd writes when it starts the unit.
- `own_command.run()`: the command got its argument and its input. The journal had no line
  with either. While the command ran, `systemctl show` of the unit, read by a user who is not
  root, had no line with the argument; `systemctl status` and the process list had it.
- `nobby telemetry on` and `off` for the running agent, and for the stopped agent: the mock
  was called once each, as the agent's user, without the two variables the agent had added,
  and the plugin's files and the agent's settings were as each command leaves them.
- `nobby keys grant` for the running agent and for the stopped agent, with a model service
  made for the test: the mock got the three calls, the last with a token of 64 characters
  as an argument. The journal had no line with the token.

Not tested in the second part of step 10: Hermes Agent's and OpenClaw's own programs;
`nobby network limit` and `open`, which need a kind with settings of its own for the egress
proxy; a unit with an `EnvironmentFile=`.

Not tested in the first part of step 10: a unit that runs no sandbox and has a
`RuntimeDirectory=`, which is the case the correction is for; the packages of release 0.8.6.1 as
published, where a build of its tag was used.

Not tested on a machine: `busctl` from inside `nobby-key-proxy.service`,
`nobby-host-proxy.service` and `nobby-telemetry-proxy.service` (no agent in the run sent a
request through one); Nobby Desktop's window.

Through step 3, `nobby remove`, `nobby run`, `nobby paths` and `nobby user set` read whether an
agent is a daemon from the unit file's text (`_stays()`). The first part of step 9 removed that.

Prototypes for decision 18, on Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3),
2026-12-25, in virtual machines, the same on both. A test unit ordered before the agent's unit, as
`nobby-start-record@.service` is, wrote the ID of the unit's property `Job`. No code of the
harness was changed.

| Start | The job ID read before the start | `JOB_ID` in PID 1's entries of the invocation |
|---|---|---|
| `systemctl start`, `Type=exec` | 1705 | 1705, in "Starting" and "Started" |
| An automatic restart by `Restart=` | 2588, with the unit `activating`, `auto-restart-queued` | 2588 |
| A timer, `Type=oneshot` | 1849 | 1849, in "Starting" and "Finished"; "Deactivated successfully" has none |
| A path unit, `Type=oneshot` | 2286 | 2286 |
| `Type=notify` | 4045 | 4045 |
| At boot, enabled in `multi-user.target` | 375 | 375 |
| `systemctl start` for a unit that is active | 4341, with the unit `active`, `running`; the invocation's job was 4193 | No entry is written; the invocation's entries have 4193 |

Not tested for decision 18: a start as a dependency of another unit; `systemctl restart`, where
the test unit was stopped by its own start limit; a journal that has rotated past the start of
a running invocation; the time one query takes.

Prototypes for this amendment, on Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10
(systemd 261.3), 2026-12-24, in virtual machines, with the same output on both. None uses
code of the harness except where stated.

- A drop-in with `ExecStartPre=-+PROGRAM %n` for `agent-.service`: the program ran as UID 0 once
  for each invocation. This mechanism is withdrawn: such a command has the agent unit's
  environment ("The start record").
- A drop-in with `Wants=` and `After=` a template unit of type oneshot, for `agent-.service`: 30
  starts by `systemctl` gave 30 records; a unit with `Restart=always` gave 4 records for 4
  invocations; a start by a timer and a transient unit from `systemd-run` gave 1 each. Each record
  saw the unit `inactive` or `auto-restart-queued` and never the new invocation ID. For each start
  after which systemd still held the unit (28 of 30 and 29 of 30), the newest record before
  `InactiveExitTimestampMonotonic` was that start's own, written 7 to 13 ms before it; for the
  others the oneshot unit had ended and was unloaded, and `systemctl show` gave no time. With
  `Wants=` and no `After=`: 8 records for 4 invocations.
- `ActivationDetails`, read with `busctl` while a unit started by a timer ran: the timer's name
  and its two times. Empty before the start.
- `busctl call ... org.freedesktop.DBus.Properties GetAll s ""` and
  `org.freedesktop.DBus.Introspectable Introspect`, as a user who is not root, on systemd 259.9:
  464 properties with their types, 299 of them marked `const`, 3 to 5 ms each.
- `systemctl show` of one unit after a start, a restart, a reload, a stop and a start, with no
  change to its files: 43 of 295 properties differed (44 of 297 on systemd 261.3), among them
  `After` on both and `Requires` on 261.3.
- For a running agent from `nobby new` with `nobby network limit` (test build installed):
  the IDs, `NoNewPrivs`, the namespaces, 48 mounts with one writable path of the agent's
  own, `memory.max`, and one program attached to the cgroup for each direction. As a user who
  is not root: the IDs, the mount table and `memory.max` were read; the namespaces were not.
- `bpftool`: the maps of the filter held `127.0.0.1/32`, `127.0.1.2/32` and `::1/128`. After
  `IPAddressAllow=192.0.2.0/24` in a drop-in and `daemon-reload`, with the same main process,
  the maps held it too.
- `systemctl start` of a oneshot unit with `journalctl -f _SYSTEMD_INVOCATION_ID=`: every
  line of both streams in order, `Result=exit-code`, `ExecMainStatus=3`; a second start while
  it ran kept one invocation ID.
- A unit with a quoted argument, `${WHO}`, `$WHO`, `$$WHO`, `%N`, an escaped space and `100%%`
  printed the same line when systemd started it and when a transient unit was given the
  arguments `busctl` reports.
- A command `nobby exec` started was in the agent's cgroup, as the agent's user.
- `systemd-analyze security --offline=yes --json=short FILE` read a unit file and its drop-in
  and exited 0. Each of its 81 rows is a check with `set` true or false (`User=/DynamicUser=`
  true, `NoNewPrivileges=` false). It reports no value of a setting.

Not tested: whether a default install of Ubuntu Server has `bpftool`;
a reload of systemd between the record and the start; anything of steps 6 to 11.

Step 12, offline: `tests/test_start_record.py`, `tests/test_evidence.py` and
`tests/test_run_span.py`. They cover a record of another job, an invocation whose record was not
written, a record of a start that was skipped, an automatic restart, a journal with no entry and
one that has it on the second read, an invocation ID that is not one, a record with no job ID,
two records with one job ID, a unit that is active, and a unit with no job queued. Twenty-three
changes to the three modules each failed a test.

Step 12, on both test targets with a test build (`0.8.7-0ppa1~test202612250121`), 2026-12-25,
the same on both, for an agent from `nobby new` whose command was replaced by `/bin/sleep`, with
the real record unit. For each row the job ID of the record `nobby show` took was compared with
the `JOB_ID` in the journal of the invocation the unit held:

| Case | Result |
|---|---|
| A start by `systemctl start` | The record of that job |
| The record unit masked and the memory limit changed, then a start | No record taken: "4 of 11 facts agree. 7 could not be compared: no start record was written for this invocation". The run span of that run had `loaded_after_run` |
| An automatic restart, `Restart=on-failure` and `RestartSec=1` | The record of the restart's job, which saw the unit `activating`, `auto-restart-queued` |
| `systemctl start` for the unit that runs | No record written: 3 records before and after. The record of the running invocation was still taken |
| `systemctl restart` | The record of the new invocation's job |
| A start that systemd skipped, `ConditionPathExists=`, then a start | A record was written for the skipped start. The start after it took its own |
| A start as a dependency, `Requires=` in another unit | The record of that job |
| The run spans of the eight invocations that ended | `started` for seven, and `loaded_after_run` for the one whose record was not written |

Not tested in step 12: a start at boot with the real record unit; a journal that has rotated
the start of a running daemon away; `systemctl start` for a unit that is `activating`; a
reload of systemd between the record and the start.

Step 13, offline: `tests/test_run_unit.py`, 19 tests. For a unit that is running they cover an
end read from the follower, an invocation the unit no longer holds at the first question, a
failed end and an end by a signal, a wait while the unit holds the invocation, an end the
journal does not have, and systemd not answering. Thirteen changes to the module each failed a
test.

Step 13, on both test targets with a test build (`0.8.7-0ppa1~test202612250941`), 2026-12-25,
the same on both, for an agent from `nobby new` whose command was replaced:

| Case | Result |
|---|---|
| The unit not running | Started: 1 invocation, its lines, status 0 |
| The unit running, ending 3 s after its start | Joined: 1 invocation, the line it wrote after, status 0, returned when it ended |
| The unit running, exiting with status 7 | Joined: 1 invocation, status 7 |
| A unit that runs 0.4 s, started and then `nobby run` after 0.11 to 0.30 s, 20 times | Joined 20 times, 20 invocations, status 0 each time |
| The unit running, stopped by `systemctl stop` from another process | Joined: `signal` printed, status 1 |

Not tested in step 13: Ctrl-C while joined; a journal entry of the end that is lost, on a
machine; systemd not answering, on a machine. In the row of 20 runs it is not known in how
many the invocation ended between the first question and the wait.

Step 14, offline: `tests/test_run_agent.py` (the option, its two settings and their place, the
values refused) and `tests/test_own_command.py` (the bound passed, the wait, the sentence).
Fourteen changes to the two files each failed a test.

Step 14, on both test targets with a test build (`0.8.7-0ppa1~test202612251102`), 2026-12-25,
the same on both, for an agent from `nobby new`, with `own_command.run()` and a bound of 5
seconds:

| Command | Result |
|---|---|
| Ends at once | Status 0, its output |
| Sleeps past the bound | Status 1 after 5.3 s, with the sentence. No transient unit and no process of it left |
| Ignores SIGTERM and sleeps | The same, after 5.2 to 5.3 s: the sandbox's processes ended with the first signal, so the kill after `TimeoutStopSec=10` was not reached |
| Starts a process in the background and exits | Status 0. No process left when the unit ended |

With the bound the harness uses, the transient unit had `RuntimeMaxUSec=5min` and
`TimeoutStopUSec=10s`. The transient unit of `nobby run AGENT -- COMMAND` had
`RuntimeMaxUSec=infinity`.

Not tested in step 14: a command that reaches 300 seconds; the kill after `TimeoutStopSec=10`;
a unit that runs no sandbox; `nobby keys grant`, `nobby telemetry on` and `nobby network limit`
with a real agent program that does not end.

Step 15, offline: `tests/test_start_record.py`: a journal that holds only the stop, the restart
or the reload of an invocation gives "not known"; with the start present the start's job is
taken; two records with one job ID give neither. Six changes to the module each failed a test.

Step 15, on both test targets with a test build (`0.8.7-0ppa1~test202612251357`), 2026-12-25,
the same on both. An invocation A with `MemoryMax=256M`, the limit changed to 128M,
`systemctl restart`, invocation B:

| Journal | The reader for A | The run span of A | The reader for B |
|---|---|---|---|
| Has the start of A | A's record, 256M | `started`, 256M | B's record, 128M |
| Vacuumed while A ran: its only entries with a job ID are `stop` and `restart`, with B's job ID | None: "the journal has no entry of the start of this invocation, so its start record is not known" | `loaded_after_run`, 128M | B's record, 128M |

The seven cases of step 12 were run again with this build, with the results of step 12.

Step 16, offline: `tests/test_run_unit.py`, 24 tests. Added: a failed unit that keeps the
invocation ID ends the wait; an inactive one does, with the ID kept or dropped; an answer of
systemd that lacks a property counts as no answer; the run started is the one with the
"Starting" entry when an earlier run's end follows the cursor; with no "Starting" entry no
invocation is taken; a unit reported as running with no ID. Eleven changes to the module each
failed a test.

Step 16, on both test targets with a test build (`0.8.7-0ppa1~test202612251434`), 2026-12-25,
the same on both:

| Case | Result |
|---|---|
| The five cases of step 13 | The results of step 13 |
| Joined, the `journalctl -f` process of `nobby run` killed, the unit exits 7 | Status 7 after 6.1 s. The unit was `failed` and still held the invocation ID |
| Joined, that process killed, the unit ends with success | Status 0 after 6.1 s, with the line the unit wrote |
| Joined, SIGINT to `nobby run` after 3 s | Status 130, "was left running". The unit kept its invocation |

Not tested on a machine in step 16: an earlier run that ends between the cursor and the start;
a unit reported as running with no invocation ID.
