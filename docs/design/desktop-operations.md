# `nobby-desktop`: operations that change an agent, and `nobby paths`

Status: proposal for [#86](https://github.com/dendrobates/nobby-agents-harness/issues/86),
2026-12-20. The maintainer has not named the release of this feature; what is built is
under the changelog entry of 0.8.6. Implementation step 1, the measurement, is run. Step 2,
`nobby paths add` and `nobby paths remove` with text output, is built. Decisions 1 to 11 are
the maintainer's. The section "Behavior of the commands in
release 0.8.5" is from reading the source at commit `92c9d5f`. The sections "Authorization"
and "Test coverage" state what was measured. Test record: `trials/desktop-operations.md`.
Earlier note: `design/desktop.md`, the read-only views of release 0.8.5.

"Owner" is the person who administers the host. "Agent unit" is `agent-NAME.service`.
"Window" is the process `nobby-desktop`, which runs as the signed-in user. "Changing command"
is a `nobby` command that writes a unit, a settings file, a Unix user or a mount unit.
"Preview" is the JSON document a changing command prints with `--preview`, having written
nothing. "Plan" is what a changing command computes before it changes anything: the files it
would write with their text, the paths it would delete, the mounts, the network policy and its
effects in order. "Plan hash" is the SHA-256, in hexadecimal, of the plan ("The plan hash").

## Scope

The window gains the operations below. The command line gains `nobby paths`, and
`--preview`, `--expect` and `--json` on each changing command the window runs.

| Operation in the window | Command the window runs | Privilege |
|---|---|---|
| Adopt an agent | `nobby adopt AGENT [OPTIONS] --yes --expect SHA256 --json -- COMMAND` | `pkexec` |
| Add or remove a path grant | `nobby paths add AGENT [--ro PATH]... [--rw PATH]...`, `nobby paths remove AGENT PATH...`, each with `--expect SHA256 --json` | `pkexec` |
| Remove an agent | `nobby remove AGENT [--purge] --yes --expect SHA256 --json` | `pkexec` |
| Run an agent once | `nobby run AGENT` | `pkexec` |
| Enable, disable | `systemctl enable --now UNIT`, `systemctl disable --now UNIT` | polkit, asked by systemd |
| Start, stop, restart | `systemctl start UNIT`, `stop`, `restart` | polkit, asked by systemd |

UNIT is `agent-AGENT.timer` for a scheduled agent and `agent-AGENT.service` for a daemon
agent, as `nobby adopt` prints them today.

## Default behavior

- The window starts no privileged process until the owner activates a control that changes
  something and confirms the preview.
- A changing command run through `pkexec` produces one authentication dialog, after the
  preview is displayed. The unit written is the unit displayed, or nothing is written.
- With `pkexec` not installed, or with no polkit authentication agent in the session, a
  changing control stays sensitive, and its use changes nothing and gives one sentence with
  the command that does the same at a terminal. The read-only views are unchanged. A desktop
  installation of either test target has `pkexec` installed.
- The window runs one privileged command at a time. A second request made while a dialog is
  displayed is not shown, and `systemctl` ends such a request after about 25 seconds.
- At a terminal, each changing command behaves as in release 0.8.5 when none of `--preview`,
  `--expect` and `--json` is given.

## Behavior of the commands in release 0.8.5

From source: `nobby_harness/agent_cli.py`, `unit_file.py`, `idmap.py`,
`desktop/nobby_desktop/client.py`.

| Subject | Behavior | Consequence for this note |
|---|---|---|
| `adopt()`, before its first prompt | Refuses unless `/etc/systemd/system`, `/usr/local/share/nobby-agents` and `/etc/nobby-agents` are writable, and creates the three with `os.makedirs` | A preview as the signed-in user needs that check moved to the write |
| `adopt()`, from its first prompt to `Write it? [y/N]` | Reads only: path existence and owners (`idmap.plan`, `idmap.foreign`), NSS, `/etc/nobby-agents/models/*.conf`, the key proxy's settings with `--keys`, one DNS lookup for a model service named by host | The unit text can be computed without root where those files are readable. Not verified: their modes on an installed machine |
| `adopt()`, after the confirmation | Creates the user, writes and starts the mount units, writes the unit and the timer, `daemon-reload`, `nobby network limit`, then runs the agent once or starts it, then `keys grant`, `telemetry on` | One invocation does several changes. Its JSON result has one entry for each |
| `adopt()`, defaults | `asked()` returns the option when given, else with `--yes` the default of the prompt | The defaults exist in one place. A preview returns them |
| `adopt()`, last lines printed | `sudo systemctl enable --now agent-NAME.timer` or `.service` | The window runs that command |
| `_author()`, `_login()` | `_author()` reads `SUDO_UID` and `SUDO_GID`; `_login()` reads `SUDO_USER` | Measured: `pkexec` 127 sets `PKEXEC_UID`, `SUDO_UID` and `SUDO_GID`, and not `SUDO_USER`. `_author()` returns the invoking user. `_login()` returns `root` |
| `unit_file.add()`, `unit_file.remove()` | Add or remove one `--OPTION PATH` line of `ExecStart=`. Return `None` and write nothing for a unit that does not have the form the harness writes | `nobby paths` uses both |
| `idmap.write()` | Refuses when the agent has mount units already | Adding a path that needs an ID-mapped mount to an agent adopted in place replaces the agent's whole set of mount units, as `nobby user set` does (`user_set.py`) |
| `remove()` | Prints what it deletes and what it leaves, then prompts. Reads the key proxy's tokens file for the count of tokens | The count is not readable by the signed-in user |
| No command | Changes a path grant. `existing-agent.md` instructs the owner to edit `ExecStart=` and run `systemctl daemon-reload` | `nobby paths` |
| `client.py` | `COMMANDS` is four read commands. `request()` refuses any other | New request builders, one for each changing command, in the same module |

## Authorization

### `pkexec`, for `nobby` commands

| Property | Value |
|---|---|
| Invocation | `Gio.Subprocess`, argument vector `['/usr/bin/pkexec', '/usr/bin/nobby', ...]`. No shell |
| Policy file | `/usr/share/polkit-1/actions/dev.nobbyagents.nobby.policy`, installed by the package `nobby-desktop` |
| Actions | Four: `dev.nobbyagents.nobby.adopt`, `dev.nobbyagents.nobby.paths`, `dev.nobbyagents.nobby.remove`, `dev.nobbyagents.nobby.run`. Each has `org.freedesktop.policykit.exec.path` `/usr/bin/nobby` and `org.freedesktop.policykit.exec.argv1` `adopt`, `paths`, `remove` or `run` |
| Defaults of each action | `allow_active` `auth_admin`; `allow_inactive` and `allow_any` `auth_admin`. polkit retains no authorization: each change is one authentication |
| Message of each action | Names the operation: "Authentication is required to adopt an agent", "to change the paths of an agent", "to remove an agent", "to run an agent" |
| A `nobby` command with none of those first arguments | Matches no action of the file. `pkexec` then asks for its own action, `org.freedesktop.policykit.exec` |
| Package dependency | `nobby-desktop` gains `Depends: pkexec`, as the Debian maintainers of polkit require of a package that runs `/usr/bin/pkexec` |
| Environment, measured | `SHELL`, `LANG`, `PATH`, `LOGNAME=root`, `USER=root`, `HOME=/root`, `PKEXEC_UID`, `SUDO_UID`, `SUDO_GID`. `_login()` is changed to take the login from `PKEXEC_UID` when `SUDO_USER` is absent |
| Dialog, measured | GNOME Shell's, titled "Authentication Required", with the action's `message`, the account's name and a password field. A wrong password leaves the dialog displayed |
| Dismissed dialog, measured | `pkexec` exits with status 126, standard error `Request dismissed`, and `nobby` is not started. The window states that nothing was changed |
| No authentication agent, measured | `pkexec --disable-internal-agent` exits with status 127, `No authentication agent found.` The window passes that option, so that `pkexec` never prompts on a terminal |
| Retention, measured | None: a second `pkexec` three seconds after an authenticated one displays a dialog |
| Owner's control | A polkit rule on each action, by user or group. The harness installs no rule |

### systemd's own polkit actions, for `systemctl`

The window runs `/usr/bin/systemctl` as the signed-in user. systemd asks polkit for
`org.freedesktop.systemd1.manage-units` (`start`, `stop`, `restart`) and
`org.freedesktop.systemd1.manage-unit-files` (`enable`, `disable`), and passes the unit name
and the verb to polkit, so a polkit rule can allow or deny by unit. Rule 5 of
`design/commands.md` is unchanged: `nobby` does not wrap `systemctl`.

Measured in a GNOME session on both test targets:

| Command | Dialogs | Text |
|---|---|---|
| `systemctl enable --now UNIT`, `systemctl disable --now UNIT` | 1 | "Authentication is required to manage system service or unit files." The unit is not named |
| `systemctl start UNIT`, `stop`, `restart` | 1 | "Authentication is required to start 'UNIT'." and the same for `stop` |

- Each `systemctl` process displays a dialog. The actions' default is `auth_admin_keep`, and
  the authorization of one `systemctl` process did not authorize the next.
- A dismissed dialog: exit status 4, `Access denied`.
- With no authentication agent: exit status 1, `interactive authentication has not been
  enabled by the calling program`.
- The window displays the unit and the verb beside the control, because the dialog of
  `enable` and `disable` names neither.

## Preview and apply

Every changing command of the table in "Scope" except `nobby run` accepts:

| Option | Behavior |
|---|---|
| `--preview` | Computes the change, writes nothing, starts nothing, requires no root. Implies `--yes` for prompts: an option not given takes its default. With `--json` prints the preview document; without it prints the text the command prints before its confirmation prompt today |
| `--expect SHA256` | Computes the change again. When the SHA-256 of what it would write is not SHA256, writes nothing and exits with status 1, `error.code` `preview_changed` |
| `--json` | One result document, as `design/desktop.md`, "JSON output". Requires `--yes` or `--preview`: a prompt and a JSON document are not combined |

The value of `--expect` is the plan hash.

### The plan hash

The plan hash is the SHA-256 of one JSON document in UTF-8, its keys sorted, with no white
space between tokens (`change.plan()` in `nobby_harness/change.py`). The document has:

| Key | Value | Commands |
|---|---|---|
| `command` | `adopt`, `paths add`, `paths remove` or `remove` | All |
| `files` | Array of `{path, text}`. For `adopt`, `paths add` and `paths remove`: the agent unit, then the timer, with the text the command would write. For `remove`: the agent unit and the timer with the text they have, since an agent whose unit changed is another agent than the one previewed; then `services.conf` and `approvals.conf`, each only when the command takes the agent out of it, with the text the command would write (`design/agent-removal.md`) | All |
| `deletes` | The paths the command would delete, sorted | `remove` |
| `mounts` | Array of `{path, owner, group}`, and `new` for `paths add` and `paths remove`: the section `mounts` of the preview without the two `foreign_` keys | `adopt`, `paths add`, `paths remove` |
| `network` | `{policy, hosts, private_address}`: the section `network` of the preview | `adopt` |
| `effects` | Array in order of `{effect, detail}`: the section `effects` of the preview | All |
| `replaces_mounts`, `changed` | The keys `mounts.replaced` and `unit.changed` of the preview | `paths add`, `paths remove` |
| `purge` | Whether `--purge` was given | `remove` |

A key a command does not use is `[]` or `null`. Each value is in the preview document, so a
program that has the preview can compute the hash and compare it with `sha256`.

The unit that is written is the text that was hashed. `nobby paths` writes it with
`unit_file.replace()`, which first compares the unit on disk with the text the plan was
computed from: a unit that changed since then is not written over, and its change is not
merged into what is written. The result is `preview_changed`; with a change of mounts the
earlier mounts are put back first. Through commit `e8f9006`, `nobby paths` read the unit and
computed its text again after the comparison, and wrote that.

The apply computes the plan again as `root` and compares the hash before it changes
anything. A plan that differs in any of these gets `preview_changed`. Examples: an agent that
became active after the preview has a `stop` and a `start` among its effects; a model service
whose host changed gives other `hosts`; a directory whose owner changed gives another
`owner`; `--no-run` given at the apply and not at the preview removes `run_once`.

In text mode with `--expect`, the command prints nothing it computed until the hash has been
compared. A refusal prints the error only.

Through commit `00dc7b6` the value was the SHA-256 of the unit and timer text, and for
`nobby remove` of the paths. An apply then stopped a running agent, replaced mounts or limited
the network to other hosts than the preview stated, when the unit text was the same
([#90](https://github.com/dendrobates/nobby-agents-harness/issues/90), decision 14).

### Preview document

`command` is `adopt`, `paths add`, `paths remove` or `remove`. `schema` is 1. A section has
`status` `ok`, or `unavailable` with `reason`, as `design/desktop.md`, "JSON output".

| Command | Section | Keys |
|---|---|---|
| `adopt` | `values` | `code`, `copy`, `user`, `ro`, `rw`, `model`, `mode`, `memory`, `cgroup`, `network`, `every`, `kind`, `keys`, `telemetry`, `run`: each `{value, source}`, `source` `given` or `default`. `choices`: `model`, the names of the model services, and `kind`, the kinds the harness supports |
| `adopt` | `unit` | `path`, `text`, `timer_path`, `timer_text` (both `null` for a daemon agent), `sha256`, the plan hash |
| `adopt` | `mounts` | `mounts`: array of `{path, owner, group, foreign_count, foreign_first}`, one for each path that gets an ID-mapped mount. `foreign_count` is `null` with `reason` `permission_denied` for a directory the user cannot read |
| `adopt` | `network` | `policy` (`open` or `limited`), `hosts`, `private_address` |
| `adopt` | `effects` | `effects`: array in order of `{effect, detail}`: `create_user`, `copy_code`, `start_mounts`, `write_unit`, `limit_network`, `start` or `run_once`, `grant_key`, `telemetry_on` |
| `paths add`, `paths remove` | `changes` | `changes`: array of `{path, option, change}` |
| `paths add`, `paths remove` | `unit` | As for `adopt`, with `timer_path` and `timer_text` `null`, `changed`: `false` when the unit already has the form asked for, and `copy_of`: the packaged unit file that `path` will be a changed copy of, else `null` (`unit-location.md`, "The copy") |
| `paths add`, `paths remove` | `mounts` | `replaced`: whether the mount units are written again. `mounts`: as for `adopt`, with `new` |
| `paths add` | `access` | `paths`: array of `{path, reach, read, write}`, the result of `access(2)` as the agent's user, for an agent with a copy. `unavailable`, `permission_denied`, when the user who runs the preview cannot start a process as the agent's user: that is every user except `root`. The apply runs the test as `root` and refuses a path the agent's user cannot reach |
| `paths add`, `paths remove` | `effects` | As for `adopt`: `stop`, `replace_mounts`, `copy_unit` for a packaged unit, `write_unit`, `daemon_reload`, `start` |
| `paths add`, `paths remove` | `service` | `unit`, `active_state`, `restarted` |
| `remove` | `deletes` | `paths`: array of `{path, what}`. `sha256`, the plan hash. `purge` |
| `remove` | `unit` | `path`, `text`, `timer_path`, `timer_text`: the unit and the timer as they are, `null` for one that is absent |
| `remove` | `keeps` | `paths`: array of `{path, what}`. `user` |
| `remove` | `tokens` | `count`. `unavailable`, `permission_denied`, when the tokens file is not readable: that is every user except `root` (decision 12) |
| `remove` | `authority` | What names the agent outside its unit (`design/agent-removal.md`): `services`, the sections of `services.conf` that name it; `services_path` and `services_text`, that file and its new text, `null` when no section names it; `sockets`, the shared services with a socket directory of the agent; `restarts`, the units `nobby remove` restarts; `standing`, the keys of its lines in `[standing]`; `standing_path` and `standing_text`, `approvals.conf` and its new text. `unavailable`, `permission_denied`, when one of the two files is not readable by this user |
| `remove` | `approvals` | `path`, the directory of the agent's approval requests and decisions, `null` when there is none; `retired_to`, the directory it is moved into a new directory of, `null` with `--purge`, which deletes it and lists it in `deletes` |
| `remove` | `effects` | `telemetry_off`, `stop`, `revoke_tokens`, `revoke_services`, `stop_serving`, `revoke_standing`, `retire_approvals`, `delete`, `daemon_reload`. `retire_approvals` is there when the agent has the directory of `approvals`; its `detail` is that path. `revoke_services` and `revoke_standing` are there when the file names the agent; their `detail` is `{path, sections}` and `{path, lines}`. `stop_serving` is there when a shared service is affected; its `detail` is the units restarted. The hash of `remove` covers the new text of each of the two files, as a file written |

A refusal is an error document: `error.code` `refused`, or `preview_changed` for `--expect`,
and `error.message`, the sentence the command prints in text mode. Exit status 1. This
includes the refusal for an agent whose unit a package installed
(`design/unit-location.md`).

The apply of `adopt` computes the plan hash twice: before anything is written, and again
after the user is created, the code is copied and the mount units are started, before the
unit is written. The unit's text contains the user's IDs, which exist only then. When the
second differs, the mount units are removed and the unit is not written. The user, the
agent's settings directory and the copy of its code remain: a user is never deleted
(`design/agent-identity.md`, decision 17). The error message names each of them
([#94](https://github.com/dendrobates/nobby-agents-harness/issues/94)).

### Result document

After an apply with `--json`: one section, `result`, with:

| Key | Value |
|---|---|
| `exit_status` | The exit status of the command |
| `steps` | Array in the order run of `{step, status, message}`, `status` `done` or `failed`. `step` is a name of `effects`. For `remove`: every step of `design/agent-removal.md` in its order, `telemetry_off`, `stop`, `revoke_tokens`, `revoke_services`, `stop_serving`, `revoke_standing`, `retire_approvals`, `stop_mounts`, `delete`, `daemon_reload`, with `done` for a step that found nothing to do and `not_attempted` for each step after one that failed and ended the command |
| `output` | Array of the lines the command prints in text mode |
| `tokens_revoked` | For `remove`: the number of key proxy tokens revoked |
| `services_revoked`, `standing_revoked` | For `remove`: the sections of `services.conf` the agent's name was taken out of, and the keys of the lines removed from `[standing]` |
| `approvals_retired` | For `remove`: the directory the agent's approval records were moved into, `null` when there were none or `--purge` deleted them |
| `services_restarted`, `services_not_active` | For `remove`: the units of shared services restarted, and those of them that were not active after the restart. With one that was not active the exit status is 1 |

With `--json`, standard output carries the one document and nothing else. What a program
the command runs prints on its standard output, the agent's first run included, goes to the
command's standard error. It is not in the document.

The document's `status` is `ok` when a step failed: the document was produced, and
`steps` and `exit_status` state the failure. The exit status is the one the command has in
text mode: for `adopt`, the exit status of the agent's first run. A failed step after
`write_unit` leaves the unit written, as in text mode.

## `nobby paths`

| Command | Behavior |
|---|---|
| `nobby paths add AGENT [--ro PATH]... [--rw PATH]...` | Adds each path as a line of `ExecStart=` in the agent unit, before the command line. For an agent adopted in place, recomputes `idmap.plan` for the unit's grants plus the new ones and, when the set of mounts changes, stops the agent, replaces its mount units and the unit's `RequiresMountsFor=`, `BindPaths=` and `TemporaryFileSystem=` lines. `systemctl daemon-reload` |
| `nobby paths remove AGENT PATH...` | Removes each `--ro PATH` or `--rw PATH` line, and a mount unit no remaining grant needs. Refuses the agent's settings directory, its state directory and its code directory, and a path inside one (decision 10). Refuses a path `nobby approvals on` or `nobby telemetry on` granted, and names the command that removes it |

- A path already granted with the same option: exit status 0, reported as present. A path
  granted `--ro` and added `--rw` replaces the line. A path granted `--rw` and added `--ro`
  changes nothing.
- `unit_file.refuses()` decides which paths no command writes into a unit: a path with `%`,
  `$`, a backslash, `"`, `'`, whitespace, a control character or a byte that is not UTF-8,
  and, for a path that gets an ID-mapped mount, `:`. `nobby paths add` and `nobby adopt`
  (`--code`, `--ro`, `--rw`) refuse such a path before anything is written, at `--preview`
  as at the apply, with exit status 1 and a message that names the character and the path.
  `idmap.plan()` and `idmap.write()` give the same reason for a path to map, so
  `nobby user set` refuses, before its prompt, a granted path with `:` that the new user
  needs a mount for. `unit_file.add()` and `unit_file.paths_text()` return `None` for such a path. A
  path that the unit on disk has already is not examined and is written again unchanged.
- The path grants are written in the order `agent_cli._ordered()` gives: a directory before
  a granted path inside it. `libexec/sandbox` applies them in order, and a directory applied
  after a path inside it would replace that path's grant.
- Both commands print what they change and prompt `Change it? [y/N]`; `--yes` skips the
  prompt.
- A unit that does not have the form the harness writes: nothing is written, exit status 1,
  and the line to add is printed, as `nobby approvals on` does.
- A running agent keeps the grants it started with. The command states that and does not
  restart it. The window offers Restart after the result. The exception is a change of the
  set of ID-mapped mounts of an agent adopted in place: a mount unit cannot be replaced
  under a running unit that requires it, so the command stops the agent and its timer,
  replaces the mount units and the unit's lines, and starts what was running. A mount that
  cannot be made puts back the earlier mount units and the unit.
- For an agent that runs from a copy no mount is made. The command tests each added path as
  the agent's user: `access(2)` in a process with that user's UID, GID and supplementary
  groups. `test(1)` is not used: the `test` of uutils coreutils on both test targets reported
  a directory that an ACL grants as not readable. A path the user cannot
  reach, under a directory it cannot search, is refused (decision 11). A path it reaches and
  cannot read, or cannot write, is added, and that is stated before the prompt.
- A unit file in `/usr/lib/systemd/system` is copied to `/etc/systemd/system` first and the
  copy is changed
  ([#85](https://github.com/dendrobates/nobby-agents-harness/issues/85)).
- `nobby show AGENT` lists the paths. There is no `nobby paths list`.
- Man page `nobby-paths(1)`, a row in `design/commands.md`, and `existing-agent.md` names the
  command in place of the instruction to edit the unit.

## The window

### Adopt

| Step | Content |
|---|---|
| 1. Entry | `AdwDialog` titled "Adopt an agent". Two rows: Name (`AdwEntryRow`), Command (`AdwEntryRow` with a button that opens `GtkFileDialog`). One `AdwExpanderRow`, "Advanced", closed |
| 2. Preview read | When both rows are valid, the window runs `nobby adopt NAME --preview --json -- COMMAND` with the options the owner has changed, and no others |
| 3. Advanced | Each key of `values` is one row, prefilled with `value`: `AdwEntryRow` for a path or a schedule, `AdwComboRow` for `model`, `mode`, `network` and `kind` with `choices`, `AdwSwitchRow` for `copy`, `telemetry` and `run`. A row the owner edits is sent as its option on the next preview; a row not edited is not sent, so the command's default applies |
| 4. Unit | "The unit it will have": `unit.text` in a monospace `GtkTextView`, not editable; the mounts with their counts; the network sentence; the list of `effects` |
| 5. Apply | The button "Adopt", style `suggested-action`; Ctrl+Enter, or Enter in Name or Command. The window runs the command of "Scope" with `--expect` and the `sha256` of the preview displayed. The authentication dialog follows. Until the command exits the dialog cannot be closed, and the window neither ends the command nor limits its time |
| 6. Result | Each step of `steps` with its status. On success an `AdwToast`, the agent's page opens, and one button offers the `systemctl enable --now UNIT` of "Scope" |

The window computes no default and validates nothing but the form of the name
(`[a-z0-9][a-z0-9-]*`) and that the command is not empty. Every other refusal is the
command's error document.

| Outcome of the apply | The dialog |
|---|---|
| A result document | The result page: each step, and the last 60 lines of the command's standard error |
| `error.code` `preview_changed` | The form, with a banner that states that nothing was written, and the preview read again |
| Another error document | The form, with the command's sentence in a banner |
| `pkexec` exits with 126 and prints no document | The form, with "The authentication was dismissed or did not succeed. Nothing was changed." |
| `pkexec` exits with 127 and prints no document, or `/usr/bin/pkexec` does not exist | The form, with one sentence that has the `sudo nobby adopt` command |

A text or path row of the advanced form is sent when its apply button or Enter is used.
While such a row holds text that was typed and not applied, the preview shown is not of
that text: Adopt is not available, a preview that arrives is not accepted, and one sentence
says to apply the row or to use nobby's values. Through 2026-12-22 Adopt stayed available
with the earlier preview, which did not have the typed value (an outside review). A
switch or a choice is sent when it is changed. An emptied text row, and the choice `none`
of Kind, drop the change: `nobby adopt` has no option that states them.

### Other operations

| Operation | Control | Confirmation |
|---|---|---|
| Add a path | The agent's menu, and in the Permissions view a button in the header of "Readable paths" and of "Writable paths". The dialog "Add a path": a path row with a `GtkFileDialog` button for a directory, and Read or Read and write | The preview: the change, whether the agent restarts, the mount units, the effects. Then "Add" |
| Remove a path | A button at the end of the path's row | The same dialog with the path fixed, then "Remove", style `destructive-action` |
| Start, stop, restart, enable, disable, run once | The agent's menu, an `AdwHeaderBar` menu button that F10 opens. The controls are those of `documents.controls()` for how the agent runs | None in the window. polkit's dialog is the confirmation |
| Remove an agent | The agent's menu | The dialog "Remove the agent": the paths of `deletes` and `keeps`, the token sentence, a switch for `--purge`, the button "Remove" with style `destructive-action` |
| Enable after an adopt | A button of the adopt's result page | None in the window |

The three dialogs with a preview are one class, `ChangeDialog`, an `AdwDialog` with the form,
the progress page and the result page of the adopt dialog. The removal uses it in place of an
`AdwAlertDialog`, which has no place for a switch whose change reads a new preview.

"Copy command" of each of the three copies the command as typed at a terminal, with `sudo`
in place of `pkexec` and without `--expect` and `--json`.

| Outcome of `systemctl` or `nobby run` | The agent's page |
|---|---|
| `systemctl` exits with 0 | A toast with the command. The agent is read again |
| `systemctl` exits with another status | A banner: the command, the exit status, the first line of its standard error. Measured for a dismissed authentication: exit status 4 from `stop`, 1 from `disable --now` |
| `nobby run` exits | An `AdwAlertDialog`: the exit status and the last 60 lines of its output |
| `pkexec` exits with 126 or 127 and prints nothing | The banner, with the sentences of the adopt dialog |
| Another change is in progress | A toast. The command is not started |

### GNOME Human Interface Guidelines

Every control is a GTK 4 or libadwaita widget with its default style. No widget is drawn by
the application and no style sheet sets a color.

Differences found in `desktop/nobby_desktop/app.py` at `92c9d5f`, by its imports and
constructors, not by running it:

| Now | Guideline form |
|---|---|
| Agent rows and span rows are `Gtk.ListBoxRow` with boxes of labels | `AdwActionRow` in a `GtkListBox` of style `boxed-list` |
| A trace opens with `Gtk.Expander` | `AdwExpanderRow` |
| Groups of the Permissions view are titled boxes | `AdwPreferencesGroup` |

The three were corrected in step 5: an agent is an `AdwActionRow` whose subtitle has its
values and whose end has its state, when active or failed, in its color and as text; a group
of Permissions and of Activity is an `AdwPreferencesGroup` of `AdwActionRow`s with the style
`property`; a trace is an `AdwExpanderRow`. Not reviewed: spacing, label
capitalization, keyboard navigation and the header bar against the guidelines; that needs
the window in a GNOME session.

## Not enforced

- The preview is computed as the signed-in user and the apply as `root`. A file that changes
  between the two changes the plan hash, and nothing is written. The plan hash covers what is
  listed in "The plan hash" and nothing else. Not covered: the content of a directory that
  is granted or copied, the result of the test in the section `access`, the number of key
  proxy tokens, the content of a drop-in, a list of hosts or a mount unit that `remove`
  deletes, and anything that changes between the comparison and the end of the apply. The
  commands hold no lock for that interval. `nobby paths` compares the unit once more
  immediately before it replaces it; a change in the instant between that comparison and
  the replacement is written over.
- A preview by a user who cannot read the owner of a path the agent is granted, or of the
  agent's code, is refused: "PATH cannot be read by the user who runs this command". The
  mounts depend on that owner. The window shows the sentence and offers no button; the
  change is made at a terminal with `sudo`. Through commit `00dc7b6` such a preview left
  the path out, showed a unit without its mount, and its apply was refused each time.
- The second comparison of `adopt` follows the creation of the user. A refusal there leaves
  the user, the settings directory and the copy of the code.
- An action is selected by the first argument only. `dev.nobbyagents.nobby.paths` authorizes
  `nobby paths add` and `nobby paths remove` alike, with any agent and any path, and the
  plan hash is checked by `nobby`, not by polkit.
- systemd's two actions authorize any unit, not only agent units. An owner's polkit rule on
  `action.lookup("unit")` restricts `manage-units`; the harness installs none.

## Not implemented

- A helper on the system D-Bus with one polkit action for each method. The Fedora
  maintainers of polkit describe `pkexec` as legacy and recommend that form. `client.py` is
  the only module that starts a process, so the replacement changes that module and no
  `nobby` command.
- Any other changing command in the window: `nobby new`, `network`, `keys`, `model`,
  `telemetry on` and `off`, `approvals`, `services`, `user set`. Each gets `--preview`,
  `--expect` and `--json` when the window gains it.
- Editing a unit as text in the window.
- `--provider` of `nobby adopt` in the advanced form: the preview document has no such
  value.
- A time limit for an apply. The first run of a scheduled agent that does not exit keeps the
  dialog on "Adopting" until the unit's own limit ends the run.
- Streaming the output of `nobby run AGENT`. The window shows the exit status and the
  agent's page.
- Undo of an applied change.

## Rejected alternatives

| Alternative | Reason |
|---|---|
| `run0 /usr/bin/nobby` | The polkit action is systemd's, so the owner cannot authorize `nobby` apart from every other command, and it requires systemd 256 |
| Preview as `root` | Authentication before the owner has seen what is authorized, and twice |
| One `root` process that prints the preview and reads `y` | The output is not one JSON document, and authentication precedes the preview |
| `nobby start`, `stop`, `enable`, `disable` | Rule 5 of `design/commands.md`; systemd has the commands and their polkit actions |
| `nobby grant AGENT`, `nobby revoke AGENT` | `nobby keys grant` and `revoke` use those verbs for a key proxy token |

## Design decisions

2026-12-20, by the maintainer:

1. The window runs a changing `nobby` command as `pkexec /usr/bin/nobby`, with a polkit
   policy file the package `nobby-desktop` installs. It gives `pkexec` the option
   `--disable-internal-agent`: with no authentication agent in the session, `pkexec`
   otherwise asks for the password as text on the terminal the window was started from. It adds no service and no listener, and the
   owner changes who is authorized with a polkit rule. `pkexec` is packaged on Debian,
   Ubuntu and Fedora; a D-Bus helper is the later form ("Not implemented").
2. A changing command has `--preview`, which runs without root and writes nothing, and
   `--expect SHA256`, which writes only what was previewed. One authentication dialog, after
   the owner has read the unit.
3. The window enables, disables, starts, stops and restarts an agent by running `systemctl`
   as the signed-in user. systemd's own polkit actions authorize it, on every distribution
   with systemd and polkit. `direction.md` is amended: every operation the window offers is
   a `nobby` command, or the `systemctl` command that `nobby show AGENT` prints.
4. The first release of this feature has: adopt, enable and disable, start, stop and
   restart, run once, remove, and adding and removing a path grant. A first run that fails
   on a path the unit does not grant, the usual failure (`existing-agent.md`), is then
   corrected in the window.
5. The path grant commands are `nobby paths add AGENT [--ro PATH]... [--rw PATH]...` and
   `nobby paths remove AGENT PATH...`: a group, the verbs of rule 2 of `design/commands.md`,
   and the options `nobby adopt` and the unit's `ExecStart=` use.
6. Each operation has a form that works with the fewest values, and an advanced form in
   which every value is editable and prefilled. The values come from the command's preview
   document; the window computes none.
7. The window follows the GNOME Human Interface Guidelines and uses libadwaita's widgets
   with their default style.
8. Each polkit action of the policy file has the default `auth_admin`. An authorization that
   polkit retains is not tied to the change the owner read, and the owner changes the
   default with a polkit rule.
9. The policy file has one action for each command the window runs through `pkexec`:
   `adopt`, `paths`, `remove`, `run`. The authentication dialog then names the operation,
   and an owner's polkit rule can allow one and not another. If `pkexec` on a test target
   does not select an action by the first argument, the file has one action for
   `/usr/bin/nobby`.
10. `nobby paths remove` refuses the agent's settings directory, its state directory and
    its code directory, and names `nobby remove AGENT`: without one of them the agent does
    not start, and the unit file remains editable.
11. `nobby paths add`, for an agent that runs from a copy, refuses a path the agent's user
    cannot reach, and prints the `setfacl` commands that give it access. Measured: `bwrap`
    cannot bind such a path and the agent does not start. The test is `access(2)` as the
    agent's user, so its groups and ACLs count.
12. The preview of `nobby remove` states that the agent's key proxy tokens will be revoked
    and that their number is not readable without root. No file about tokens becomes
    readable to a user other than `root`. The result of the apply states the number revoked.
13. The adopt in the window runs the agent once after writing the unit, as the command does.
    The window passes `--no-run` only when the owner turns off "Run once after adopting" in
    the advanced form.

2026-12-22, by the maintainer:

14. The value of `--expect` is the hash of the whole plan: the files with their text, the
    paths deleted, the mounts, the network policy with its hosts, and the effects in order.
    This replaces the hash of the unit text, which an apply could match while it stopped an
    agent or replaced mounts the preview had not stated ([#90](https://github.com/dendrobates/nobby-agents-harness/issues/90)). With it: the message
    of the second refusal of `adopt` names what remains ([#94](https://github.com/dendrobates/nobby-agents-harness/issues/94)); and the window counts
    a revision of each form and discards a preview that is not of the form's current revision
    ([#93](https://github.com/dendrobates/nobby-agents-harness/issues/93)).

## Unresolved design decisions

None.

## Implementation steps

Each step ends with the maintainer's review.

1. Run on 2026-12-20 (`trials/desktop-operations.md`). Measurement on both test targets, desktop installations: whether `pkexec` is installed;
   the dialog of `pkexec /usr/bin/nobby` with the policy file, in a GNOME session, and
   whether the action is selected by the first argument; the
   dialogs of `systemctl start` and `enable --now` as the signed-in user, and their number;
   the modes of `/etc/nobby-agents/models/*.conf` and of the key proxy's settings; the exit
   statuses of a dismissed dialog. `trials/desktop-operations.md` begun. No code.
2. `nobby paths add` and `remove`, text output only, with tests and the guide. Built:
   `nobby_harness/paths_cli.py`, `unit_file.set_paths()`, the group `paths` in `cli.py`,
   `tests/test_paths_cli.py`, `nobby-paths(1)`, the section "Change the paths of an
   installed agent" of `existing-agent.md`. Run as root in the two trial virtual machines
   for an agent adopted with `--copy` and one in place (`trials/desktop-operations.md`).
3. `--preview`, `--expect` and `--json` on `adopt`, `paths add`, `paths remove` and
   `remove`; `PKEXEC_UID` in `_login()`; the write-access check of `adopt` moved to the
   write. Built: `nobby_harness/change.py`, `unit_file.paths_text()`, the three options in
   `agent_cli.py` and `paths_cli.py`, `tests/test_change.py` and tests in
   `tests/test_agent_cli.py` and `tests/test_paths_cli.py`. Text output without the three
   options is unchanged.
4. The window: `client.py` request builders and `pkexec`; the adopt dialog; the policy file
   and `Depends: pkexec`. Built: `client.adopt()`, `Runner.apply()` and the reading of
   standard error in `client.py`; `adopt_form()`, `adopt_plan()` and `adopt_result()` in
   `documents.py`; `AdoptDialog` in `app.py`; `desktop/data/dev.nobbyagents.nobby.policy`.
   Not in this step: the button that offers `systemctl enable --now UNIT` after the result,
   which is built with the `systemctl` controls of step 5.
5. The window: path controls, the `systemctl` controls, run once, remove, the enable button
   after an adopt, and the three corrections of "GNOME Human Interface Guidelines". Built:
   `paths_add()`, `paths_remove()`, `remove()`, `run_once()`, `systemctl()` in `client.py`;
   `paths_plan()`, `remove_plan()`, `applied()`, `controls()` in `documents.py`; the agent's
   menu, `ChangeDialog`, `PathDialog` and `RemoveDialog` in `app.py`.
6. Package build, lintian, install and upgrade on both test targets; guides, man pages,
   release notes; `direction.md` and `design/commands.md`. Run on 2026-12-22
   (`trials/desktop-operations.md`): the three packages built with no lintian tag, an
   installation on a machine that never had the harness, and an upgrade from released 0.8.5,
   on both test targets. `direction.md` and `design/commands.md` are revised.

## Test coverage

Run on 2026-12-20 in two virtual machines installed from the desktop ISOs, Ubuntu 26.04.1
(systemd 259, polkit 127, GNOME Shell 50.1) and Ubuntu 26.10 (systemd 261, polkit 127, GNOME
Shell 51.0), each with a GNOME session on Wayland and released 0.8.5
(`trials/desktop-operations.md`). The results were the same on both: `pkexec` is installed
by a desktop installation; a policy file of four actions selects the action by the first
argument of `/usr/bin/nobby`, and a command with another first argument gets `pkexec`'s own
action; the text of each dialog; exit status 126 for a dismissed dialog and 127 with no
authentication agent; no retained authorization between two `pkexec` processes; the
environment `pkexec` gives the command; one dialog for each of `systemctl enable --now`,
`disable --now`, `start` and `stop`, and the exit statuses of `systemctl`; the modes of the
directories under `/etc/nobby-agents`.

Run on 2026-12-20 in the same two virtual machines, as root, with the working tree's
`nobby_harness` copied over the installed 0.8.5 package (`trials/desktop-operations.md`).
The results were the same on both: `nobby paths add` and `remove` for an agent that runs
from a copy and for a daemon agent adopted in place, each change read back from inside the
sandbox with `nobby run` or `nobby exec`; a change of the set of ID-mapped mounts, with the
agent restarted and a file it created owned on disk by the directory's owner; a path that
needs no mount, with the agent not restarted; a path the user of an agent with a copy cannot reach, cannot read and cannot write, each
followed by the behavior the command states;
the refusals for the settings, state and code directories; a mount on `ramfs` that cannot
be ID-mapped, after which the unit and the mount units were unchanged and the agent ran.

Covered by offline tests (`tests/test_paths_cli.py`, 32 tests, with systemd and
`idmap.plan` mocked): each case of `add` and `remove`; the order of the lines; the
refusals, including a path `nobby approvals on` or `nobby telemetry on` granted, a unit of
another form and a packaged agent; an answer other than yes; a failed `daemon-reload`; the
stop, the mount units and the start for a change of mounts; a mount that fails; a command
of `nobby run` in progress; `unit_file.set_paths()`.

Covered by offline tests of the paths `unit_file.refuses()` names (`tests/test_unit_file.py`,
`tests/test_paths_cli.py`, `tests/test_agent_cli.py`, `tests/test_idmap.py`,
`tests/test_user_set.py` and `tests/test_telemetry_cli.py`, with systemd mocked): the reason
for each character; the refusal by `nobby paths add` and by `nobby adopt` for `--code`,
`--ro` and `--rw`, with `--preview` and without; the same reason from `idmap.plan()` and
`idmap.write()`; a path with `:` that needs no mount, which is written; a path with `-`,
`_`, `.`, `+`, `@` and `,`, which is written; a path with `%` that the unit has already,
beside which another path is added. Not tested: what systemd does with such a path in a
unit.

Not tested:

- `nobby paths` for a scheduled agent adopted in place, and without `--yes` at a terminal.
- `pkexec` and `systemctl` started by `nobby-desktop` through `Gio.Subprocess`. Each was
  started with `systemd-run --user`.
- An account that is not a member of `sudo`, an owner's polkit rule, an X11 session, a
  desktop other than GNOME.
- The modes of a model service file and of the key proxy's settings file on a machine: none
  existed. From source both are written with mode 0644.
- Fedora and Debian.

Run on 2026-12-21 in the same two virtual machines (`trials/desktop-operations.md`): `adopt`,
`paths add` and `remove`, each previewed as an ordinary
user without root and applied as `pkexec /usr/bin/nobby ... --yes --expect SHA256 --json`
after the polkit dialog in the GNOME session; the unit file written had the SHA-256 of the
preview; an apply after the unit was changed, and an apply with other options than the
preview, wrote nothing and had `error.code` `preview_changed`.

Not tested on a machine: `nobby paths remove` with the three options; the `tokens` section
when the tokens file exists; the `access` section for an agent with a copy. Offline tests
cover each.

Run on 2026-12-21 in the same two virtual machines (`trials/desktop-operations.md`), the
window started from the working tree and driven with the keyboard: an adopt with the two
values only, on both machines; on one machine a refusal, a value changed in the advanced
form and applied, a dismissed authentication, and a unit that changed between the preview
and the apply, which wrote nothing.

Not tested in the window: the pointer; a text row and a choice row of the advanced form; a
first run that fails; a session with no authentication agent; accessibility with a screen
reader; the installed package.

Run on 2026-12-21 in the same two virtual machines, with the pointer and the keyboard
(`trials/desktop-operations.md`): on both machines the timer enabled, a run, a path added and
removed, and an agent removed, each through polkit's dialog; on one machine the controls of a
daemon agent, two dismissed authentications, a refused path, and the enable button after an
adopt.

Not tested in the window: `--purge`; a changed preview in the path and removal dialogs; a
path that needs an ID-mapped mount; a path the agent's user cannot reach; "Copy command" of
the dialogs; a failed run.

Run on 2026-12-22 (`trials/desktop-operations.md`), with a test build of 0.8.6 made by
`dpkg-buildpackage` from the source tree: lintian reported no tag for the three packages. In
two virtual machines made from the cloud images of Ubuntu 26.04 and Ubuntu 26.10 that never
had the harness: the three packages installed, `nobby check` reported nothing wrong, an
agent was adopted with `--preview` and then `--expect` and ran, and no unit was failed. In
two more, with released 0.8.5 installed and in use (four agents, one of them adopted in
place with an ID-mapped mount, the key proxy, an egress allowlist, a shared service and a
telemetry export): the upgrade to the test build. Every agent started with the result
`success` before the upgrade, after it, after a restart of the key proxy and the egress
proxy, and after a reboot; the unit files, settings and allowlists recorded before the
upgrade were unchanged after it; `nobby check` reported nothing wrong; and `nobby paths add
--preview` and `nobby show --json` gave their documents for the agents of 0.8.5.

Run later on 2026-12-22, with test builds of that day installed in the two machines that
have a GNOME session (`trials/desktop-operations.md`, "corrections from two outside reviews"):
`nobby-desktop` started from GNOME's overview on both; on one of them an adopt, the timer
enabled, a path added and a removal with its settings and state, each through polkit's
dialog with the policy file the package installs.

Not tested: the dialogs for a path, a run and a removal from the installed package on the
other machine. Fedora and Debian.
