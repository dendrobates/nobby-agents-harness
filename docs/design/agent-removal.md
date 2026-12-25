# Removal of an agent: revocation of authority, and the approval records

Status: proposal, 2026-12-22, for release 0.8.7. Decisions 1 to 9 are final; none is
unresolved. Built, 2026-12-23: implementation steps 1 to 10 ("Test coverage" states where
each was run). Guides: `existing-agent.md`, `new-agent.md`, `approvals.md`,
`writing-a-service.md`, `private-network.md`.

Terms. The owner is the person who administers the host. An agent unit is
`agent-NAME.service`. Authority is a setting or a file that a service of the harness reads
to decide whether it answers an agent. A record is a file that states what was asked or
answered and that no service reads to decide anything.

## Defect in 0.8.6: `nobby remove` leaves authority that names the agent

`nobby remove AGENT` revokes the agent's key proxy tokens and deletes its unit, timer,
drop-ins, mount units, `/etc/nobby-agents/hosts/AGENT.conf` and code. It does not change:

| Left in place | Read by | Effect for a later agent of the same name |
|---|---|---|
| `AGENT` in `agents =` of a section of `/etc/nobby-agents/services.conf` | `service.served()`, at the start of `nobby-service@NAME.service` | The service creates the socket for `AGENT` and answers a caller in `agent-AGENT.service`. The agent reaches the socket once its unit has the `--ro-try` line for it |
| The socket directory `/run/nobby-agents-harness/services/NAME/AGENT` of a running service | `service.serve()` | As above, until the service is restarted |
| `AGENT.ACTION = approve` in `[standing]` of `/etc/nobby-agents/approvals.conf` | `approval.settle()` | The action is approved by the rule |
| `/var/lib/nobby-agents-harness/approvals/AGENT/decisions/ID.json` | `approval._stands()` | An approved decision that was not used counts for a request with the same agent, action, key, effects, summary and detail |
| A record in `/var/lib/nobby-agents-harness/approval-service/shown.json` whose request is gone | `approval_service.Service.step()` and `clicked()` | The message stays as posted. A later request with the same ID and hash is matched to it, no new message is posted, and a click on the earlier message is written as the decision of the later request |

`nobby new AGENT` and `nobby adopt AGENT` give a later agent of that name the same Unix user
(`design/agent-identity.md`, decision 17). No command reports any of the five.

A retained name in `services.conf` is not access by itself: the sandbox hides `/run`, and the
unit of the later agent has no line for the socket until its owner adds one. A unit that does
not run `libexec/sandbox` reaches the socket with no such line.

## Behavior of `nobby remove AGENT`

Unchanged: what it deletes, what `--purge` adds (`/etc/nobby-agents/AGENT`,
`/var/lib/nobby-agents/AGENT`), and the Unix user, which is never deleted.

### Checks before anything is changed

All of these are made before the agent is stopped. When one fails, `nobby remove` states it,
changes nothing, and exits with status 1.

- `services.conf` and `approvals.conf`, where they exist, parse with `nobby_harness.config`.
- Each of the two that will be rewritten, and the key proxy's tokens file, can be replaced.
- The retired location can be created, and is on the filesystem of
  `/var/lib/nobby-agents-harness/approvals`.
- With `--expect SHA256`: the hash of the plan, which includes the new text of each file.

### Steps, in order

| Step | Effect name | What it does | Without `--purge` / with |
|---|---|---|---|
| 1 | `telemetry_off` | As in 0.8.6 | Same |
| 2 | `stop` | Stops the timer and the agent unit. As in 0.8.6 | Same |
| 3 | `revoke_tokens` | As in 0.8.6 | Same |
| 4 | `revoke_services` | Removes `AGENT` from `agents =` in every section of `services.conf` that names it. A section left with no agent is removed: its heading and its `agents =` line | Same |
| 5 | `stop_serving` | Ends the socket of `AGENT` at each affected shared service | Same |
| 6 | `revoke_standing` | Removes every line `AGENT.ACTION = WORD` from `[standing]` of `approvals.conf`, whatever `WORD` is | Same |
| 7 | `retire_approvals` | The directory `/var/lib/nobby-agents-harness/approvals/AGENT` | Retired / deleted |
| 8 | `stop_mounts` | As in 0.8.6 | Same |
| 9 | `delete` | As in 0.8.6 | Same |
| 10 | `daemon_reload` | As in 0.8.6 | Same |

Step 1 is reported as failed when the plugin was not removed, and the removal goes on, as in
0.8.6: `nobby telemetry off` refused, or returned status 1 after printing why (the unit is
not one it changes, or `systemctl daemon-reload` did not succeed). Amended 2026-12-25: a
returned status 1 was not read, and the step was reported as done; a second outside review, of
`ded3bbd`, found it. The plugin is in the agent's own directory, which `--purge` deletes.

A step that finds nothing to do is done. Each step is reported as done, failed or not
attempted, in the output and in the result document.

When step 4, 5, 6 or 7 fails, the steps after it are not attempted, the agent stays stopped,
its unit stays, and the exit status is 1. No completed step is reverted. The command can be
repeated: the unit is deleted in step 9, so a repeat finds the agent.

### Rewriting `services.conf` and `approvals.conf`

One function in `nobby_harness/config.py` writes both. It removes the affected lines, or the
one word of an `agents =` value, and changes no other byte: comments, blank lines, order and
spacing stay. It parses the new text and compares the result with the earlier settings less
what was removed. It writes a new file with the owner and mode of the existing one and
replaces the existing one with `os.replace()`.

### Step 5: the affected shared services

A shared service is affected when its section named `AGENT` before step 4, or when
`/run/nobby-agents-harness/services/NAME/AGENT` exists. The second condition finds a service
that an earlier, interrupted removal took the name from and did not restart.

| `nobby-service@NAME.service` | Action |
|---|---|
| Active, with the directory of `AGENT` | `systemctl try-restart`. At its start `service.serve()` unlinks the socket and removes the directory of every agent it no longer serves |
| Active, with no directory of `AGENT`, amended 2026-12-23 | Nothing: the service has no socket of `AGENT`, and a restart would end a call of another agent |
| `inactive` or `failed`, before or after the restart | `nobby remove` unlinks the socket and removes the directory itself. No process listens there |
| Any other state (`activating`, `deactivating`, `reloading`), or no answer from systemd, before or after the restart, amended 2026-12-25 | The state is awaited for 30 s. When it becomes `active`, `inactive` or `failed`, the row of that state applies. When it does not, the step fails and nothing is removed: a process of the unit that is starting, stopping or reloading may serve the agent |

The step is done when the path does not exist, and failed when it exists 30 s after the
restart. The exit status of `systemctl` does not decide it. A service that is `inactive` or
`failed` after its restart is stated, the removal continues, and the exit status is 1.

Through commit `224d714` every state other than `active` was taken as "no process listens
there": for a service that was `activating`, `nobby remove` removed the agent's socket and
reported the step as done. An outside review of `280e67a` found it. The failed step names the
unit, its state and the path, and the command can be repeated once the service has started or
stopped.

The list `nobby remove` prints before it asks names each affected service and states: a call
of another agent that is in progress at that service is ended.

Only a service that list names is restarted, amended 2026-12-25. The list, the detail of the
`stop_serving` effect and so the plan hash hold the services that are `active` when the plan
is made. A service that is `active` when the step runs and is not among them is not
restarted. Its process may have started after `services.conf` was rewritten, and then it
removes the agent's directory itself as it starts, so the path is awaited for 30 s. When the
path is still there the step fails, the socket is left, and the sentence says the restart
was not in what was confirmed. The repeat names it. For a service that is starting, stopping or
reloading when the list is made, the list says so and says that the removal stops at that
step if the service is active and still has the socket by then. The result (`services_restarted`, and the line
"Restarted, so that ...") names the services that were restarted, not those of the plan.
Through commit `959a5a2` a service that became active after the plan was restarted, and the
result repeated the plan's list. A second outside review, of `ded3bbd`, found it; the wait
for a state to settle, of `5906d90`, had widened it. Not taken: waiting for the states to
settle before the plan is made, which makes a preview wait up to 30 s and does not hold the
state until the step runs.

A service that reads `services.conf` once as it starts leaves an interval, amended
2026-12-25. The service reads the file with the agent's name in it; `nobby remove` rewrites
the file and finds no directory of the agent, so it restarts nothing; the service then
creates the directory and listens there. The agent's unit is deleted and the socket of its
name stays until the service is restarted, and an agent made later with that name would be
answered on it. `service.serve()` now reads the file a second time, once every socket
exists, and closes and removes the socket and the directory of each agent that read no
longer lists. A name taken out before the second read is dropped by the service. A name
taken out after it has its directory by then, which `nobby remove` finds, and it restarts
the service. The second outside review found the interval by reading the code. It has not
been made to happen on a machine.

### Step 7: retiring the approval records

The retired location is
`/var/lib/nobby-agents-harness/approvals-removed/AGENT.YYYYMMDDTHHMMSSZ`, with the UTC time
of the removal. `approvals-removed` is owned by root with mode 0700.

- The directory is created with `mkdir`. When that name exists, `-2`, `-3` and so on are
  appended. An existing directory is never written into.
- `requests` and `decisions` are moved into it with `rename()`. Nothing is copied, no link
  inside them is followed, and their contents, owners and modes stay.
- Amended 2026-12-23: every entry of `approvals/AGENT` is moved, and the directory, then
  empty, is removed. `nobby approvals on` creates `requests` and `decisions` and nothing
  else there.
- When a `rename()` fails, the step is failed and what was not moved stays where it was.

No command and no library function reads the retired location. A directory retired by an
earlier removal is not deleted by a later `nobby remove --purge` of an agent of the same
name: it is the record of another agent.

With `--purge` the directory `approvals/AGENT` is deleted, and it is in the list of what is
deleted before `nobby remove` asks.

### A name with authority and no agent unit

`nobby remove NAME` for a name that has no unit, no timer and no code, and that
`services.conf`, `[standing]`, the approvals directory, a socket directory or the tokens
file names, runs steps 3 to 7. Release 0.8.6 refuses it with "there is no agent". This is
the command for what release 0.8.6 or earlier left on a host.

### `--preview`, `--expect` and `--json`

`design/desktop-operations.md` applies. The hash is over what `nobby remove` would do: the
text the agent unit and the timer have, the text it would write to `services.conf` and to
`approvals.conf`, the paths deleted, and the effects in order. It is not over the text those
two settings files have before the change. A change to one of them between the preview and
the apply gives `preview_changed` when the text the command would write, or an effect, is
another than the one previewed. It is accepted when both are the same: a line of the agent
in `[standing]` changed from `approve` to `deny` is taken out in either case, the file
written is the one previewed, and `--expect` matches. Steps 4 to 7 are effects of the plan. The detail of `stop_serving` is the
units restarted. A file that the user running a preview cannot read is reported as
`unavailable` with `permission_denied`, as the token count is.

## `nobby new NAME` and `nobby adopt NAME`

Both refuse, before anything is written and in a preview, when any of these names `NAME`:
`agents =` of a section of `services.conf`; a line of `[standing]`; the directory
`approvals/NAME`; a socket directory of a shared service. The message names each one found
and the command that clears them, `sudo nobby remove NAME`.

A name the owner lists before the agent exists has no effect in release 0.8.6: the unit also
needs the `--ro-try` line of the socket, or `nobby approvals on NAME`. The owner lists the
agent after it is created.

## `nobby-approval-service.service`: a record whose request is gone

`shown.json` holds, for each request shown on the frontend, its ID, hash, message reference
and the request as shown, with its `asked_at`.

| Case | Release 0.8.6 | Release 0.8.7 |
|---|---|---|
| A record that is not settled, and no request with its ID exists | Not visited. The message keeps its buttons | `step()` replaces the message with its settled form, "The request no longer exists", and marks the record settled |
| A request with the ID and hash of a record and another `asked_at` | Matched to the record. No message is posted | `step()` handles it as a request with another hash: the earlier message is settled as replaced, the record deleted, and the request shown |
| A click on a message whose record has another `asked_at` than the request | Written as the decision of the request | Refused, with the message a click on an outdated request gets |

The third row does not depend on the frontend being reachable. A decision that
`approval.decide()` writes while step 7 runs is either moved with `decisions`, or fails with
`NotAllowed` because the directory is gone. Neither is read for a later agent. The service
is not restarted.

## `nobby check`

One `note` line, not counted in the exit status, for each of:

- a name in `agents =` of `services.conf` with no agent unit;
- a line of `[standing]` in `approvals.conf` whose agent has no agent unit;
- a directory under `/var/lib/nobby-agents-harness/approvals` whose name has no agent unit;
- a code directory under `/usr/local/share/nobby-agents` that other users can read.

Each of the first three names `sudo nobby remove NAME`. An upgrade changes none of the four.

## Amendment to `design/private-network.md`: `nobby network open` for an agent that is not running

Release 0.8.6: for an agent whose kind has `network()` in `nobby_harness/agents` (OpenClaw),
`nobby network open AGENT` runs the agent's own commands inside the running agent to revert
its settings that name the egress proxy, and refuses when the agent unit is not active. An
agent that cannot start with its egress allowlist cannot be opened.

| `ActiveState` systemd reports | Command | Behavior |
|---|---|---|
| `active` | `nobby network open AGENT`, with or without `--stopped` | As in 0.8.6 |
| `inactive` or `failed` | `nobby network open AGENT` | Refused, as in 0.8.6. The message names `--stopped` |
| `inactive` or `failed` | `nobby network open AGENT --stopped` | Deletes `20-hosts.conf` and `hosts/AGENT.conf` and runs `daemon-reload`. States that the agent's own settings still name the egress proxy, and prints each command that reverts one, the commands `hosts_cli._own()` runs, as a `sudo nobby exec AGENT -- ...` line to run once the agent is active |
| No answer, or any other state | Either | Refused. No answer from systemd is not "stopped" |

On every path, after `daemon-reload`, the `IPAddressDeny` property of the agent unit is
read. When it still holds `0.0.0.0/0` and `::/0`, or systemd gives no answer, the command
says the limit is still loaded and exits with status 1. Release 0.8.6 does not read the
result of `daemon-reload` and reports the agent as not limited.

Until the printed commands are run, the agent's component that was configured for the
egress proxy (OpenClaw's browser) sends its requests to an address where
`nobby-host-proxy.service` refuses them.

## Amendment to `design/agent-identity.md`: mode of the code directory `nobby new` creates

Release 0.8.6: `nobby new` creates `/usr/local/share/nobby-agents/AGENT` and the program in
it with mode 0755, and `nobby adopt --copy` removes the access of other users from what it
copies. Since release 0.8.4 each agent has a Unix user of its own, so every agent reads the
code of every agent `nobby new` created.

Release 0.8.7: `nobby new` creates the directory and the program with mode 0750, owner as in
0.8.6 (the person who ran `sudo`, else root), group the group of the agent's user. The
comment in the unit, "Its code is under /usr/local, which every agent can read and none can
write", is replaced. A directory an earlier release created is not changed.

## Not enforced

- A unit that does not run `libexec/sandbox` reaches the socket of any agent a shared
  service lists. `serve()` answers it only when its unit is that agent's.
- An agent writes its own request file, `asked_at` included. The match by `asked_at`
  separates the requests of two agents of one name. It does not bind an agent that writes a
  chosen value. Approvals remain cooperative (`threat-model.md`).
- A decision file is read by every user while its agent exists
  ([#100](https://github.com/dendrobates/nobby-agents-harness/issues/100)).
- Two commands that rewrite `services.conf` or `approvals.conf` at the same time can lose
  one change ([#8](https://github.com/dendrobates/nobby-agents-harness/issues/8)).

## Not implemented

- A command that lists, shows or deletes a retired approvals directory.
- Removal of the agent's own settings that name the key proxy
  ([#11](https://github.com/dendrobates/nobby-agents-harness/issues/11)).
- An option of `nobby new` or `nobby adopt` that accepts authority found for the name.

## Design decisions

2026-12-22:

1. `nobby remove` revokes every authority that names the agent, with or without `--purge`:
   an agent created later under the same name is given none of it, as with key proxy tokens.
2. `nobby remove` retires the approval records, and `nobby remove --purge` deletes them and
   lists them before it asks: a record is deleted only when the owner asks for it.
3. `nobby network open` for an agent that is not active stays refused unless an option is
   given: the path that reverts the agent's own settings stays the default.
4. `nobby remove` rewrites `services.conf` and `approvals.conf`, and removes a section left
   with no agent: the owner does not have to find each line, and an empty `agents =` is not
   valid.
5. An affected shared service is restarted with `systemctl try-restart`, and the socket
   path decides whether the step is done: the service's own start removes the socket, and a
   command's exit status is not the state.
6. Retired records go to `approvals-removed/AGENT.YYYYMMDDTHHMMSSZ`, created exclusively:
   outside `approvals/`, where `approval._files()` reads every entry as an agent, and never
   over an earlier one.
7. The option of `nobby network open` is `--stopped`: it names the condition it is for.
8. A code directory an earlier release created is not changed, and `nobby check` reports
   it: an upgrade changes no working installation.
9. `nobby new` and `nobby adopt` refuse a name that authority already names: a `note` in
   `nobby check` does not keep a later agent from it on a host that release 0.8.6 or
   earlier left it on.

## Unresolved design decisions

None.

## Implementation steps

1. `config.py`: the function that rewrites a settings file.
2. `nobby remove`: the checks before the stop, steps 4 to 6, the per-step report, the plan.
3. `nobby remove`: step 7, with and without `--purge`.
4. `nobby remove NAME` for a name with no unit.
5. `nobby new` and `nobby adopt`: the refusal.
6. `approval_service.py`: the two changes.
7. `nobby check`: the four `note` lines.
8. `nobby network open --stopped`, and the read of `IPAddressDeny` on every path.
9. `nobby new`: mode 0750.
10. Guides, `threat-model.md`, release notes, the changelog entry.

## Test coverage

Implementation steps 1 to 4, 2026-12-23. The runs in a virtual machine used a test build of
commit e5be456 for steps 1 to 3, of commit f1ca5f0 for step 4, of commit a5ec024 for step 5, of commit 2332e71 for steps 7 and 8 and of commit 723c279 for step 9:

| What | Where |
|---|---|
| `config.without()` and `config.rewrite()`; `nobby remove` steps 4 to 7 with a failure at each, the repeat after it, a file changed between `--preview` and `--expect`, a retired directory whose name exists: `tests/test_config.py`, `tests/test_agent_cli.py` (`RemoveAuthority`, `RemoveApprovals`), `tests/test_desktop_client.py` | Offline, in temporary directories, with `systemctl` a mock |
| A shared service declared by the owner and run by `nobby-service@NAME.service`, three agents in its section, `nobby approvals on` for one with two lines of `[standing]`. `sudo nobby remove AGENT --yes`: the name is out of `services.conf` with the comments and the other agents as they were, the two lines are out of `[standing]`, the unit was restarted and has the sockets of the other two agents only, and `approvals/AGENT` is in `approvals-removed/AGENT.TIME` with the owners, groups and modes of `requests` and `decisions` unchanged; `approvals-removed` is `root`, 0700. An agent made again with that name: no file names it | One virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), as root |
| With the unit of the shared service stopped: `nobby remove` removes the agent's socket directory and does not start the unit. The last agent of the section, with `--purge --yes --json`: the heading of the section is removed, every step is `done`, and the unit is active with no socket | The same two virtual machines, as root |
| Step 4: `nobby remove NAME` for a name with no unit: `tests/test_agent_cli.py` (`RemoveNameOnly`) | Offline, with `systemctl` a mock |
| Step 4: a name with no unit that a section of `services.conf`, a line of `[standing]`, the approvals directory and a socket of the running shared service name. `nobby remove NAME --preview` as a user who is not root lists them; `sudo nobby remove NAME --yes` takes the name out of both files, restarts the unit, which then has the socket of the other agent only, and retires the records; the same command again is refused with "there is no agent" | One virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3) |
| Step 5: `nobby new` and `nobby adopt`, also with `--preview`, refuse a name that `services.conf`, `[standing]`, the approvals directory or a socket directory names, each alone, and name `sudo nobby remove NAME`; after that command the name is accepted: `tests/test_agent_cli.py` (`NameStillNamed`) | Offline, with `systemctl` a mock |
| Step 5: `sudo nobby new NAME` for a name that a section of `services.conf` and the approvals directory name is refused, names both and `sudo nobby remove NAME`, and writes no unit; after that command `nobby new NAME` exits 0 | One virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), as root |
| Step 6: a message whose request is gone, the same request of an agent made later, a click on the earlier message, and a request filed again after it was settled: `tests/test_approval_service.py` (`RecordAndRequest`), with a mock frontend | Offline |
| Step 7: the notes of `nobby check` for a name of `services.conf`, a line of `[standing]` and an approvals directory with no agent unit, and for an agent's code that other users read: `tests/test_removal.py` | Offline |
| Step 8: `nobby network open --stopped` for an OpenClaw agent that is `inactive` or `failed`, the refusal with no answer from systemd and in another state, and a limit that systemd still has loaded after `daemon-reload`: `tests/test_hosts_cli.py`, with systemd a mock and no OpenClaw | Offline |
| Step 8, for an agent of no kind: after `sudo nobby network open AGENT` systemd reports an empty `IPAddressDeny` and the command exits 0; with another drop-in of the unit that sets `IPAddressDeny=any`, the command removes its own drop-in and the list, prints the `IPAddressDeny` systemd still has, and exits 1. systemd 259 prints the two families as `::/0 0.0.0.0/0` and systemd 261 as `0.0.0.0/0 ::/0` | One virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), as root |
| Step 7: `sudo nobby check` prints a note for a name of `services.conf` with no agent, with `sudo nobby remove NAME`, and a note for an agent's code directory of mode 0755, with the `chgrp` and `chmod` commands | The same two virtual machines, as root |
| Step 9: the code directory and the program `nobby new` creates have mode 0750 and the group of the agent's user, with and without `sudo`: `tests/test_agent_cli.py` | Offline, with `chown` a mock |
| Step 9: `sudo nobby new AGENT` as a user of the machine: the directory and the program have mode 0750, that user as owner and the group of the agent's user; the agent runs; the owner appends to the program with no `sudo` and the agent runs the changed program; another agent, through `sudo nobby run OTHER -- /bin/cat` and `/bin/ls`, is refused the program and the directory with "Permission denied" and reads its own; `sudo nobby check` then has its ok line | One virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3) |
| An `approvals.conf` with `[standing]` twice: `nobby remove`, with and without `--preview`, is refused with the line number and changes nothing | The same two virtual machines |
| The state of a shared service, before and after the restart: `active`, `inactive`, `failed`, each other state and no answer; a state that settles within the wait; nothing removed for a state that does not: `tests/test_removal.py` (class `StopServing`), and one test of `nobby remove` in `tests/test_agent_cli.py`. Ten wrong changes to the code each failed a test | Offline, with the state and the clock given by the test |
| `nobby remove` when `nobby telemetry off` returns status 1: the step `telemetry_off` is failed with the sentence, in the text and in `--json`, and the later steps run: `tests/test_agent_cli.py`. Four wrong changes to the code each failed a test | Offline, with `telemetry_cli.off` a mock |
| The plan's list of restarts and the step: an active unit the plan did not name, one that was starting at the plan and is active at the step, one the plan named that has stopped; `nobby remove` for a service that becomes active after the list was shown, a preview made while it was starting and applied with `--expect` once it is active, and the result naming the services restarted: `tests/test_removal.py`, `tests/test_agent_cli.py`. Nine wrong changes to the code each failed a test | Offline |
| A shared service whose section loses an agent between its read of `services.conf` and its second read: the agent has no directory and is answered `unavailable`, the other agent is answered, and the service ends with no error; with the file unchanged both agents are answered: `tests/test_service.py`. Three wrong changes to the code each failed a test; two more, which leave a closed socket in the service's own lists, changed nothing a test can observe | Offline, with the real `service.serve()` in a thread and the file rewritten by the test |
| A shared service that takes 12 s to start (`ExecStartPre=/bin/sleep 12`), restarted, then: (a) `sudo nobby remove AGENT --yes` 2 s later: the list stated the service as `activating`, the service read `services.conf` after the name was out and dropped the socket, exit 0 after 10 s with no restart; (b) `sudo nobby remove AGENT`, the list shown while it was `activating` and `y` answered once it was active with the socket: exit 1 after 48 s with the sentence, the service not restarted, the socket and the unit left; (c) the command again: the list named the restart, the service was restarted, exit 0 | The same two virtual machines, as root, 2026-12-25, test build `0.8.7-0ppa1~test202612251448`. The wording of the line in the list was changed after this run |
| A shared service held in `activating` by `ExecStartPre=/bin/sleep 70`: `sudo nobby remove AGENT --yes` exited 1 after 30 s with the sentence, the agent's socket and unit were left and its name was out of `services.conf`; once the service was active the same command exited 0. A shared service in `deactivating` that stopped within the wait: `nobby remove` exited 0 after 10 s and the socket was gone | The same two virtual machines, as root, 2026-12-25, test build `0.8.7-0ppa1~test202612251122` |

Not tested on a machine: `nobby network open --stopped`, which needs OpenClaw; a step that fails; a shared service that is not active after its
restart; `--preview` and `--expect`; records that cannot be retired.

To write, for steps 4 to 10. Offline, against temporary directories and mocks:

- the last agent of a section; comments, order, owner and mode of a rewritten file;
- a failure at each of steps 4 to 7, and the repeat of the removal after each;
- a restart that fails, then a repeat that finds the leftover socket directory;
- a file changed between `--preview` and `--expect`;
- a retired directory whose name exists;
- a click on an earlier message after an agent of the same name files the same request, and
  a click handled while step 7 runs;
- `nobby network open --stopped` with no answer from systemd, and with `IPAddressDeny`
  still set after the reload.

In one virtual machine each of Ubuntu 26.04 and 26.10:

- removal of an agent listed for a shared service and for a standing rule, then an agent of
  the same name that calls the service;
- removal while another agent's call to the affected service is in progress;
- an agent removed with release 0.8.6, the upgrade, then `nobby new` and `nobby adopt` of
  that name, and `nobby remove NAME`;
- `nobby user set` on an agent `nobby new` created with mode 0750;
- OpenClaw: `nobby network open --stopped`, then the printed commands.
