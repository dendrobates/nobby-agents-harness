# Test record: `nobby-desktop` operations that change an agent

Design note: `design/desktop-operations.md`. Each run has its date, environment, commands and
observed results.

## 2026-12-20: `pkexec`, polkit and `systemctl` in a GNOME session on desktop installations

Implementation step 1 of `design/desktop-operations.md`. No code of the harness was changed.

### Environment

Two virtual machines made for this run (QEMU with KVM, 4 CPUs, 8 GiB, `virtio-vga`), each
installed from the distribution's desktop ISO by its installer with an autoinstall file:
`source` `ubuntu-desktop-minimal`, storage layout `direct`, one account `tester` with a
password, automatic login in GDM. The SHA-256 of each ISO equals the value in the release's
`SHA256SUMS`.

| Machine | ISO | Ubuntu | systemd | `pkexec`, `polkitd` | `gnome-shell` |
|---|---|---|---|---|---|
| A | `ubuntu-26.04.1-desktop-amd64.iso` | 26.04.1 LTS | 259 (259.5-0ubuntu3.4) | 127-2ubuntu1.1 | 50.1-0ubuntu1.5 |
| B | `ubuntu-26.10-desktop-amd64.iso` | 26.10 | 261 (261.3-0ubuntu3) | 127-3ubuntu1 | 51.0-2ubuntu3 |

In each machine `tester` is a member of `adm`, `cdrom`, `sudo`, `dip`, `plugdev`, `users`,
`lpadmin` and `lxd`, and has one session of class `user`, type `wayland`, `Active=yes`, with
`/usr/bin/gnome-shell --mode=ubuntu`. The released packages `nobby-agents-harness` and
`python3-nobby-harness`, version 0.8.5-0ppa1, were installed from the `.deb` files that were
uploaded, and `nobby new sched --no-run` was run as root.

Each command under test was started as `tester` in the user's systemd manager, which is
where GNOME Shell starts an application:

    systemd-run --user --collect --unit TAG sh -c 'COMMAND; echo $? > /tmp/TAG.status'

The screen was read from QEMU (`screendump`) and keys were sent with QEMU's `send-key`. A
dialog was dismissed with Escape. The results were the same on both machines except where a
row names one.

### Packages of a desktop installation

| Observation | A | B |
|---|---|---|
| `pkexec` in the ISO's `.manifest` | `pkexec 127-2ubuntu1` | `pkexec 127-3ubuntu1` |
| `pkexec` installed after the installation, with no package added | Yes | Yes |
| `/usr/bin/pkexec` | `-rwsr-xr-x root root` | `-rwsr-xr-x root root` |
| Installed packages that depend on `pkexec` (`apt-cache rdepends --installed`) | `gnome-initial-setup`, `update-notifier`, `rtkit`, `hplip`, `gvfs-backends`, `apport`, `update-manager` | `apport`, `hplip`, `update-notifier`, `update-manager`, `rtkit`, `gvfs-backends`, `gnome-settings-daemon`, `gnome-initial-setup`, `gamemode-daemon` |

### The policy file under test

`/usr/share/polkit-1/actions/dev.nobbyagents.nobby.policy`, mode 0644, with four actions.
Each has `allow_any`, `allow_inactive` and `allow_active` `auth_admin`, the annotation
`org.freedesktop.policykit.exec.path` `/usr/bin/nobby`, and:

| Action | `org.freedesktop.policykit.exec.argv1` | `message` |
|---|---|---|
| `dev.nobbyagents.nobby.adopt` | `adopt` | Authentication is required to adopt an agent |
| `dev.nobbyagents.nobby.paths` | `paths` | Authentication is required to change the paths of an agent |
| `dev.nobbyagents.nobby.remove` | `remove` | Authentication is required to remove an agent |
| `dev.nobbyagents.nobby.run` | `run` | Authentication is required to run an agent |

`pkaction` listed the four actions two seconds after the file was installed, with no restart
of `polkit.service`.

### `pkexec /usr/bin/nobby`

Every dialog had the title "Authentication Required", the name "Tester", one password field
and the buttons "Cancel" and "Authenticate".

| Command | Text of the dialog | Input | Exit status | Standard error |
|---|---|---|---|---|
| `pkexec /usr/bin/nobby adopt --help` | Authentication is required to adopt an agent | The password | 0, the help text on standard output | |
| `pkexec /usr/bin/nobby paths add sched --ro /srv` | Authentication is required to change the paths of an agent | Escape | 126 | `Error executing command as another user: Request dismissed` |
| `pkexec /usr/bin/nobby remove --help` | Authentication is required to remove an agent | Escape | 126 | the same |
| `pkexec /usr/bin/nobby run --help` | Authentication is required to run an agent | Escape | 126 | the same |
| `pkexec /usr/bin/nobby list` | Authentication is needed to run `/usr/bin/nobby list' as the super user | Escape | 126 | the same |
| `pkexec /usr/bin/nobby adopt --help`, started 3 seconds after one that was authenticated | Authentication is required to adopt an agent | A wrong password | The dialog stayed, with "Sorry, that didn't work. Please try again." | |
| the same dialog | | Escape | 126 | `Request dismissed` |
| `pkexec --disable-internal-agent /usr/bin/nobby adopt --help`, from an SSH session of `tester` | No dialog | | 127 | `Error executing command as another user: No authentication agent found.` |

- The action was selected by the first argument on both machines.
- A second `pkexec` three seconds after an authenticated one produced a dialog: no
  authorization was retained.
- `nobby` was not started by any dismissed request: `nobby paths` does not exist in release
  0.8.5, and the exit status was 126, not 2.

### Environment that `pkexec` gives the command

`pkexec /usr/bin/env`, authenticated, on both machines:

    SHELL=/bin/bash
    LANG=en_US.UTF-8
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games:/usr/local/games:/snap/bin
    LOGNAME=root
    USER=root
    HOME=/root
    PKEXEC_UID=1000
    SUDO_UID=1000
    SUDO_GID=1000

`SUDO_USER` is not set.

### `systemctl` as `tester`

`agent-sched.timer` was disabled and inactive before the first row.

| Command, in order | Dialogs | Text of the dialog | Input | Exit status and result |
|---|---|---|---|---|
| `systemctl enable --now agent-sched.timer` | 1 | Authentication is required to manage system service or unit files. | The password | 0; `enabled`, `active` |
| `systemctl stop agent-sched.timer`, seconds later | 1 | Authentication is required to stop 'agent-sched.timer'. | Escape | 4; `Failed to stop agent-sched.timer: Access denied` |
| `systemctl start agent-sched.service` | 1 | Authentication is required to start 'agent-sched.service'. | The password | 0; `Result=success`, `ExecMainStatus=0` |
| `systemctl disable --now agent-sched.timer` | 1 | Authentication is required to manage system service or unit files. | The password | 0; `disabled`, `inactive` |
| `systemctl start agent-sched.service`, from an SSH session of `tester` | 0 | | | 1; `Access denied as the requested operation requires interactive authentication. However, interactive authentication has not been enabled by the calling program.` |

- `enable --now` and `disable --now` each took one authentication.
- The default of `org.freedesktop.systemd1.manage-units` and of `manage-unit-files` for an
  active session is `auth_admin_keep` (`pkaction --verbose`). A second `systemctl` process
  seconds after an authenticated one produced a dialog all the same.
- Three requests started while one dialog was displayed were not shown at once: the dialog
  of the first stayed, and on machine A the third, `systemctl start`, ended after about 25
  seconds with `Connection timed out`, exit status 1.

### Files a preview reads

After the installation of the packages and `nobby new sched`, on both machines:

| Path | Mode | Owner and group |
|---|---|---|
| `/etc/nobby-agents` | 0755 | `root:root` |
| `/etc/nobby-agents/models` | 0755 | `root:root` |
| `/etc/nobby-agents/hosts` | 0755 | `root:root` |
| `/etc/nobby-agents/private` | 0700 | `root:root` |
| `/etc/nobby-agents/sched` | 0750 | `root:_nobby-agent-sched` |

### Not run

- `nobby model add` and `nobby keys add`: no model service file and no key proxy settings
  file existed, so their modes were not observed. From source they are written with mode
  0644 (`model_cli.py`, `keys_cli.py`), and the key proxy's tokens file with 0600
  (`key_proxy.py`).
- A polkit rule of the owner on one of the four actions.
- A session of an account that is not a member of `sudo`: the dialog then asks for another
  account's password.
- An X11 session, a desktop other than GNOME, a fingerprint reader.
- `pkexec` started by a GTK application through `Gio.Subprocess`.

## 2026-12-20: `nobby paths add` and `nobby paths remove`, as root

Implementation step 2 of `design/desktop-operations.md`.

### Environment

Machines A and B of the run above. In each, the directory `nobby_harness` of the working
tree was copied over the one the package `python3-nobby-harness` 0.8.5-0ppa1 installed;
`nobby --version` printed `nobby 0.8.6`. The working tree was commit `4b93c4d` with the
changes of this step, not committed. The results were the same on both machines.

### Setup, as root in each machine

    useradd -m someone                      (/home/someone, mode 0750)
    /home/someone/bot/run.py                prints what it reads of /srv/shared/f and /home/someone/notes/n
    /home/someone/bot/loop.py               sleeps
    /home/someone/notes   someone:someone 0700, with the file n
    /home/someone/out     someone:someone
    /srv/shared           root:root 0755, with the file f
    /srv/private          someone:someone 0700, with the file p
    nobby adopt cp --copy --no-model --network open --no-run --yes -- /usr/bin/python3 /home/someone/bot/run.py
    nobby adopt ip --daemon --no-model --network open --memory 256M --yes -- /usr/bin/python3 /home/someone/bot/loop.py

`cp` runs from a copy, as `_nobby-agent-cp`. `ip` is adopted in place, as `_nobby-agent-ip`,
with one mount unit, of `/home/someone/bot`.

### An agent that runs from a copy (`cp`)

| Command, in order | Exit status | Observed |
|---|---|---|
| `nobby run cp` | 0 | `/srv/shared/f -> No such file or directory` |
| `nobby paths add cp --ro /srv/shared --yes` | 0 | `/srv/shared    --ro, added`. The unit has `    --ro /srv/shared \` after its two paths and before the line of the command |
| `nobby run cp` | 0 | `/srv/shared/f -> the shared file` |
| `nobby paths add cp --ro /srv/shared --yes` | 0 | `Nothing to change`, `the agent has it already, --ro` |
| `nobby paths remove cp /srv/shared --yes`, after `add --rw /srv/shared` | 0 | `/srv/shared    --rw, removed`; `nobby run cp` then prints `No such file or directory` for the file |
| `nobby paths remove cp /etc/nobby-agents/cp --yes` | 1 | `is not removed: it is its settings directory, which the agent runs from` |
| `nobby paths remove cp /var/lib/nobby-agents/cp --yes` | 1 | The same, for its state directory |
| `nobby paths add cp --ro /srv/shared --yes`, as `tester` | 1 | `nobby: paths changes a unit. Run it as root.` |

Paths the agent's user cannot use. This run was of the build before design decision 11: it
added a path the agent's user cannot reach, and the test was `test(1)` run with
`setpriv(1)`.

| Command | What it printed before the change | Then |
|---|---|---|
| `nobby paths add cp --ro /home/someone/notes --yes` | `_nobby-agent-cp cannot reach /home/someone/notes (owned by someone, group someone, mode 0700, under a directory it cannot search). The sandbox cannot bind such a path, and the agent does not start until that is changed.` | `nobby run cp`: `bwrap: Can't find source path /home/someone/notes: Permission denied`, exit status 1 |
| `nobby paths add cp --ro /srv/private --rw /srv/shared --yes` | `cannot read /srv/private (owned by someone, group someone, mode 0700)` and `cannot write /srv/shared (owned by root, group root, mode 0755)` | `nobby run cp -- /usr/bin/cat /srv/private/p`: `Permission denied`. `nobby run cp -- /usr/bin/touch /srv/shared/w`: `Permission denied`. `nobby run cp -- /usr/bin/cat /srv/shared/f`: `the shared file` |

### A daemon agent adopted in place (`ip`)

| Command, in order | Exit status | Observed |
|---|---|---|
| `nobby exec ip -- /usr/bin/cat /home/someone/notes/n` | 1 | `No such file or directory` |
| `nobby paths add ip --ro /home/someone/notes --yes` | 0 | `agent-ip.service    stopped, then started`; two mount units after it, `...-idmap-ip-1.mount` and `...-idmap-ip-2.mount`; one `RequiresMountsFor=` line and one `BindPaths=` line with both paths; one `Environment=HOME=/home/someone`; the `MainPID` of the unit changed; `active` |
| `nobby exec ip -- /usr/bin/cat /home/someone/notes/n` | 0 | `the note` |
| `nobby exec ip -- /usr/bin/touch /home/someone/notes/t` | 1 | `Read-only file system` |
| `nobby paths add ip --rw /home/someone/out --yes` | 0 | Three mount units; restarted |
| `nobby exec ip -- /usr/bin/touch /home/someone/out/made-by-agent` | 0 | On disk the file is `someone:someone` |
| `nobby paths add ip --ro /srv/shared --yes` | 0 | No mount is needed. `agent-ip.service is running and keeps the paths it started with`; the `MainPID` did not change |
| `nobby exec ip -- /usr/bin/cat /srv/shared/f` | 1 | `No such file or directory` |
| `systemctl restart agent-ip.service`, then the same `exec` | 0 | `the shared file` |
| `nobby paths remove ip /home/someone/bot --yes` | 1 | `is not removed: it is its code directory, which the agent runs from` |
| `nobby paths remove ip /home/someone/notes --yes` | 0 | Two mount units remain, of `/home/someone/bot` and `/home/someone/out`; restarted; the `exec` of `cat /home/someone/notes/n` prints `No such file or directory` |

### A mount that cannot be made

| Source | Observed |
|---|---|
| A directory on a FAT filesystem (`mkfs.vfat`, mounted with `uid=someone`) | `nobby paths add ip --ro /mnt/fat/x --yes` made the ID-mapped mount: exit status 0, three mount units. FAT supports an ID-mapped mount on both kernels |
| A directory on `ramfs`, `someone:someone` 0700 | `nobby paths add ip --ro /mnt/ram/x --yes`: `It was not changed: run-nobby\x2dagents\x2dharness-idmap-ip-3.mount: the mount was made without the ID mapping: the filesystem of its source does not support one.` and `The unit and its mount units are as they were. What was running was restarted.`, exit status 1 |

After the refusal on `ramfs`: the unit file was byte for byte the file before the command;
the names and the text of the mount units were unchanged; `agent-ip.service` was `active`
with a new `MainPID`; the two mount units were `active mounted` and no third was loaded;
`nobby exec ip -- /usr/bin/touch /home/someone/out/after-the-failure` exited with status 0.

### A path the user of an agent with a copy cannot reach (design decision 11)

A second run in both machines, with the build that refuses such a path and tests with
`access(2)` as the agent's user.

| Command, in order | Exit status | Observed |
|---|---|---|
| `nobby paths add cp --ro /home/someone/notes --yes` | 1 | `_nobby-agent-cp, the user of the agent "cp", cannot reach /home/someone/notes (owned by someone, group someone, mode 0700): it cannot search /home/someone. The sandbox cannot bind such a path, and the agent would not start. Nothing was changed.` and the two `setfacl` commands below. The unit file was unchanged |
| `setfacl -m u:_nobby-agent-cp:x /home/someone`, `setfacl -R -m u:_nobby-agent-cp:rX /home/someone/notes` | 0 | |
| `nobby paths add cp --ro /home/someone/notes --yes` | 0 | `/home/someone/notes    --ro, added`, with no statement about the path |
| `nobby run cp` | 0 | `/home/someone/notes/n -> the note` |

With the two ACL entries in place, `test -r /home/someone/notes` run as `_nobby-agent-cp`
with `setpriv` exited with status 1 on both machines, while `ls /home/someone/notes` as the
same user listed the file. `/usr/bin/test` there is the one of uutils coreutils. The build
that used `test(1)` printed `cannot read /home/someone/notes` for this path, which the agent
then read; the build with `access(2)` printed no such line.

### Other commands, after the changes

`nobby list` printed `cp`, `ip` and `sched` with `ip` `daemon`, `active`. `nobby show ip`
as root printed its six lines and the probe's output. `nobby check` printed `nothing wrong
found` for the agents' users. `systemctl --failed` listed no unit of the harness; on machine
B it listed `fwupd-refresh.service` and `geoclue.service`.

### Not run

- A scheduled agent adopted in place, and an agent with a timer that is active.
- `nobby paths` without `--yes`, at a terminal.
- A path `nobby approvals on` or `nobby telemetry on` granted; the refusal is covered by
  offline tests.
- A unit that does not have the form the harness writes, and an agent whose unit a package
  installed; both are covered by offline tests.
- A command of `nobby run` in progress during a change of mounts.
- A failure of `systemctl daemon-reload`.

## 2026-12-21: `--preview`, `--expect` and `--json`, without root and through `pkexec`

Step 3 of `design/desktop-operations.md`.

### Environment

The two virtual machines of the first trial, A (Ubuntu 26.04.1, systemd 259) and B (Ubuntu
26.10, systemd 261), each with the GNOME session of `tester` on Wayland, the policy file of
"The policy file under test" installed, and the working tree's `nobby_harness` copied over
the installed package (`nobby --version`: 0.8.6). The key proxy was not set up in either: no
tokens file existed.

Commands without `sudo` or `pkexec` ran as `tester` over SSH. Each `pkexec /usr/bin/nobby`
command was started in the GNOME session with `systemd-run --user`, and the trial password
was typed into the polkit dialog through QMP. One screen capture on machine A showed the
dialog "Authentication is required to change the paths of an agent".

The results below were the same on both machines, apart from the SHA-256 values, which were
also the same, and `systemctl --failed`, which listed no unit on A and
`fwupd-refresh.service` and `upki-fetch.service` on B.

### Adopt of a daemon agent in place (`pv`)

The command was `/usr/bin/python3 /home/tester/bot/loop.py`, with `--in-place --no-model
--network open --daemon`.

| Command, in order | As | Exit status | Observed |
|---|---|---|---|
| `nobby adopt pv ... --preview` | `tester` | 0 | The unit text. No prompt |
| `nobby adopt pv ... --preview --json` | `tester` | 0 | One document, `status` `ok`. `values`: `code` `/home/tester/bot` default, `user` `_nobby-agent-pv` default, `mode` `daemon` given. `mounts`: 1. `effects`: `create_user`, `start_mounts`, `write_unit`, `start`. No unit file and no mount unit existed afterwards |
| `nobby adopt px ... --preview --json -- /usr/bin/python3 /home/someone/bot/run.py`, `/home/someone` mode 0750 | `tester` | 1 | `error.code` `refused`: `/home/someone/bot/run.py cannot be examined by this user` |
| `nobby adopt pv ... --json`, with neither `--preview` nor `--yes` | `tester` | 2 | Usage |
| `nobby adopt pv ... --preview --expect SHA256` | `tester` | 2 | Usage |
| `nobby adopt pv ... --yes --expect SHA256 --json` | `tester` | 1 | `error.code` `refused`: `Run it as root` |
| `pkexec /usr/bin/nobby adopt pv ... --yes --expect SHA256 --json` | `root`, after the dialog | 0 | `result.steps`: `create_user`, `start_mounts`, `write_unit`, `daemon_reload`, `start`, each `done`. `sha256sum` of the unit file was the `sha256` of the preview. `User=_nobby-agent-pv`. `agent-pv.service` `active` |

The preview as `tester` and the apply as `root` under `pkexec` computed the same unit.

### `nobby paths add`

| Command, in order | As | Exit status | Observed |
|---|---|---|---|
| `nobby paths add pv --ro /srv/shared --preview --json` | `tester` | 0 | `changes`: `/srv/shared --ro added`. `unit.changed` `true`. `mounts.replaced` `false`. `effects`: `write_unit`, `daemon_reload`. `service`: `active`, `restarted` `false` |
| `nobby paths add pv --ro /srv/shared --preview` | `tester` | 0 | The text before the prompt, and no prompt |
| `pkexec /usr/bin/nobby paths add pv --ro /srv/shared --yes --expect SHA256 --json` | `root`, after the dialog | 0 | `result.steps`: `write_unit`, `daemon_reload`, each `done`. `sha256sum` of the unit file was the `sha256` of the preview |
| `systemctl restart agent-pv.service`, `nobby exec pv -- /usr/bin/cat /srv/shared/f` | `root` | 0 | `the shared file` |

### A unit changed between the preview and the apply

| Command, in order | As | Exit status | Observed |
|---|---|---|---|
| `nobby paths add pv --ro /srv/other --preview --json` | `tester` | 0 | `sha256` S |
| `nobby paths add pv --ro /srv/third --yes` | `root` | 0 | The unit is changed |
| `pkexec /usr/bin/nobby paths add pv --ro /srv/other --yes --expect S --json` | `root`, after the dialog | 1 | `error.code` `preview_changed`. The unit file was byte for byte the file before the command |
| `sudo nobby paths add pv --ro /srv/other --yes --expect S` | `root` | 1 | The same sentence on standard error, nothing on standard output |

### `nobby remove`

| Command, in order | As | Exit status | Observed |
|---|---|---|---|
| `nobby remove pv --preview` | `tester` | 0 | What it removes and leaves. No prompt |
| `nobby remove pv --preview --json` | `tester` | 0 | `deletes`: 2 paths, `purge` `false`. `keeps`: 1 path, the user. `tokens`: `ok`, `count` 0. The unit was present and the agent `active` afterwards |
| `pkexec /usr/bin/nobby remove pv --purge --yes --expect SHA256 --json`, the hash of the preview without `--purge` | `root`, after the dialog | 1 | `error.code` `preview_changed`. The unit was present |
| `pkexec /usr/bin/nobby remove pv --yes --expect SHA256 --json` | `root`, after the dialog | 0 | `result.steps`: `stop`, `revoke_tokens`, `delete`, `daemon_reload`, each `done`. `tokens_revoked` 0. The unit was absent |

### A scheduled agent with a copy (`pc`), applied with `sudo`

| Command, in order | As | Exit status | Observed |
|---|---|---|---|
| `nobby adopt pc --copy --no-model --network open --every daily --preview --json -- /usr/bin/python3 /home/tester/bot/run.py` | `tester` | 0 | `unit.timer_path` set. `effects`: `copy_code`, `write_unit`, `run_once` |
| The same with `--yes --expect SHA256 --json` | `root` | 0 | Standard output: one document, `run_once` `done`. Standard error: `ran`, the output of the agent's first run. The SHA-256 of the unit text, a newline and the timer text was the `sha256` of the preview |
| `nobby adopt pc2 ... --every hourly --yes --expect`, the hash of `pc` | `root` | 1 | `error.code` `preview_changed`. No `agent-pc2.service` |
| `nobby remove pc --purge --preview --json`, then the apply with its hash | `tester`, `root` | 0, 0 | `deletes`: 5 paths. `result.steps` each `done` |

### Defects this trial found, corrected in the same step

| Defect | Correction | Run again in the machines |
|---|---|---|
| With `--json`, the output of the agent's first run preceded the document on standard output | Standard output of every program the command runs goes to standard error (`change.Run`) | Yes |
| `adopt --preview` without root took `/usr/bin` as the code directory when the command's argument was under a directory closed to the user | Refused | Yes |
| `result.steps` had `create_user` when the user existed already | The step is recorded when the user is created | No. Offline test |

### The step 2 trial, run again

The three scripts of the trial of 2026-12-20 ran again in both machines with this build.
The output of the last of them (design decision 11) was the same as before. The output of
the first two differed from the recorded one where design decision 11 changed the behavior
after they were recorded, and in process IDs; no other line differed.

### Not run

- `nobby remove --preview` with a tokens file the user cannot read: the key proxy was not
  set up. Covered by an offline test with a mock.
- `paths add --preview` for an agent with a copy as a user other than `root`, where the
  section `access` is `unavailable`. Covered by an offline test.
- A preview or an apply for an agent adopted in place whose mounts change.
- A failed step after `write_unit` in JSON mode on a machine. Covered by an offline test of
  a first run that fails.
- A polkit dialog that is dismissed, with `--json`: `pkexec` exits with 126 and prints no
  document (first trial).

## 2026-12-21: the dialog "Adopt an agent" of `nobby-desktop`

Step 4 of `design/desktop-operations.md`.

### Environment

Machines A and B of the trials above, with the working tree's `nobby_harness` copied over the
installed package and `nobby-desktop` started from the working tree's `desktop/bin` in the
GNOME session of `tester`, with `systemd-run --user`. The policy file was the one of the
first trial, which is byte for byte `desktop/data/dev.nobbyagents.nobby.policy`. `dpkg -S
/usr/bin/pkexec` printed the package `pkexec` on both.

The window was driven with key presses sent through QMP, and read from screen captures. No
pointer was used. The package `nobby-desktop` was not built or installed.

### Observed

| Action, in order | Machine | Observed |
|---|---|---|
| Ctrl+N; name `web`; Tab; command `/usr/bin/python3 /home/tester/bot/run.py` | A, B | The dialog. Under the two rows: "What adopting does, in order" with five lines, the first "Creates the Unix user _nobby-agent-web"; "Its network"; "Directories of another user"; "The unit it will have". The button Adopt became sensitive |
| Enter | A, B | "Adopting web", then polkit's dialog "Authentication is required to adopt an agent" |
| The trial password | A, B | The result page: "The agent is adopted", six steps each `done`, and `ran`, the output of the agent's first run, under the standard error title. `nobby list` had `web`. `agent-web.timer` was `disabled` |
| Enter | A, B | The dialog closed, the toast "web is adopted", and the page of `web` with Permissions |
| Ctrl+N; name `web` again; the same command | A, first build | The sentence `nobby adopt: there is an agent "web" already: /etc/systemd/system/agent-web.service. Nothing was changed.` in the line under Advanced. Adopt not sensitive. Not run again with the build that shows a failure in the banner |
| Name `adv`; in Advanced, Space on "Run from a copy" | A | The switch on; the subtitle of Advanced "Changed: Run from a copy"; a new preview |
| Ctrl+Enter; Escape in polkit's dialog; Ctrl+Enter; the trial password | A, first build | The form again after the Escape, then the result page. `/usr/local/share/nobby-agents/adv` existed: the changed value was applied |
| Name `dis`, previewed; Ctrl+Enter; Escape in polkit's dialog | A | The form again, with the banner "The authentication was dismissed or did not succeed. Nothing was changed." No `agent-dis.service` |
| Name `chg`, previewed; then `chown root /home/tester/bot` as root; Ctrl+Enter; the trial password | A | The form again, with the banner "What nobby would write changed after it was shown here. Nothing was written. ..." and the new preview, which had no line for a mount unit. No `agent-chg.service` |

The first build under test showed a failure in the line under Advanced, which was out of
view with Advanced open; the build recorded here shows it in the banner. The first build
also left the sentence about a changed unit to be replaced by the new preview; this one
keeps it.

### Not run

- The pointer: no click, no drag, the file chooser's result.
- A text row and a choice row of Advanced; a daemon agent; a model service; a kind.
- A first run that fails, in the dialog. The result document of that case is covered by an
  offline test, and its display by `documents.adopt_result()` offline.
- A session with no authentication agent; a machine without `pkexec`.
- A screen reader, a narrow window, the dark style, a larger text size.
- The installed package: its policy file path, its dependency on `pkexec`, lintian.
- Fedora and Debian.

## 2026-12-21: the agent menu, the path dialogs and the removal dialog of `nobby-desktop`

Step 5 of `design/desktop-operations.md`.

### Environment

Machines A and B as in the trial of the adopt dialog, each started with a `virtio-tablet-pci`
device, so that a pointer position and a button press could be sent through QMP beside key
presses. `nobby-desktop` ran from the working tree. The package was not built or installed.

### Observed

| Action, in order | Machine | Observed |
|---|---|---|
| The window opens | A, B | Each agent is one row: its name, how it runs, and one line "State: ... Last result: ... Network: ... Telemetry: ...", with an arrow at the end |
| Click the row of a scheduled agent | A, B | Its page. Permissions: "Unix user" as three rows with a small title and the value; "Readable paths" and "Writable paths" each with a + button in the header and a button at the end of each path |
| F10 | A | The menu: Run once now, Enable its timer, Disable its timer, Add a path…, Remove the agent… |
| Enable its timer; the trial password in systemd's polkit dialog | A, B | The toast "Done: sudo systemctl enable --now agent-NAME.timer". `systemctl is-enabled`: `enabled`. On A `is-active`: `active` |
| Run once now; the trial password | A, B | A dialog "NAME ran: exit status 0" with the lines the run printed, the last "status 0, 0.1 seconds" |
| Add a path…; `/srv/shared`; Read | A, B | The preview: "/srv/shared: added (--ro)"; "agent-NAME.service is inactive. The change applies from its next run."; for the agent with a copy, that reaching the path is not tested without root |
| Ctrl+Enter; the trial password | A, B | "The path is added", two steps `done`. The unit had the line `--ro /srv/shared`. The page showed the path after the dialog closed |
| The button at the end of the row of the agent's settings directory | A | "Remove a path" with the banner `nobby paths remove: /etc/nobby-agents/sched is not removed: it is its settings directory ...`. Remove not sensitive |
| The button at the end of the row `/srv/shared`; Ctrl+Enter; the trial password | A, B | The preview "/srv/shared: removed (--ro)", then the result. The unit had no such line |
| Remove the agent…; Ctrl+Enter; the trial password | A, B | The preview listed the unit, the timer, the drop-in directory, the list of hosts and, on A, the code; the result "The agent is removed", four steps `done`, "Key proxy tokens revoked: 0". After Close: the Agents view without it and the toast "NAME is removed" |
| The page of a daemon agent; F10 | A | Start, Stop, Restart, Enable and start, Disable and stop, Add a path…, Remove the agent… |
| Start; the trial password | A | `systemctl is-active`: `active` |
| Stop; Escape in the polkit dialog | A | The banner `"systemctl stop agent-ip.service" did not succeed (exit status 4). ...` with the button Dismiss. Still `active` |
| Stop; the trial password | A | `inactive` |
| Activity | A | "Last invocation of agent-ip.service" as rows; each trace a row that opens to its spans |
| Adopt an agent; on the result page the button "Enable its timer"; the trial password | A | `agent-en.timer` `enabled` |
| Disable its timer; Escape in the polkit dialog | A | The banner `"systemctl disable --now agent-en.timer" did not succeed (exit status 1). Failed to disable unit: Access denied`. Still `enabled` |

The first build under test showed the last line `systemctl` printed, "See system logs and
'systemctl status ...' for details."; the build recorded here shows the first.

### Found about the keyboard

Tab moves to the selectable text of a row before it moves to the row's button, so a row of
Permissions is two or three stops. Escape on an agent's page returns to the Agents view.
Neither was changed.

### Not run

- "Also delete its settings and state" in the removal dialog.
- A change that another command made between a preview and the apply, in these three
  dialogs. The adopt dialog's case was run in the trial above, and the commands' in the
  trial of step 3.
- A path for an agent adopted in place that needs an ID-mapped mount, and so a restart.
- Read and write for a path; a path the agent's user cannot reach; the directory chooser.
- Restart, "Enable and start", "Disable and stop" of a daemon agent; "Disable its timer"
  with the password.
- A run that fails or prints more than 60 lines; a second change started while one runs.
- "Copy command" in the three dialogs.
- A session with no authentication agent; a machine without `pkexec`.
- A screen reader, a narrow window, the dark style, a larger text size.
- The installed package.

## 2026-12-22: package build, installation and upgrade

Step 6 of `design/desktop-operations.md`.

### Environment

A test build of 0.8.6 made with `dpkg-buildpackage` from the source tree: the packages
`nobby-agents-harness`, `python3-nobby-harness` and `nobby-desktop`. Four virtual machines
made from Ubuntu cloud images, with no desktop: C and E with Ubuntu 26.04 (systemd 259), D
and F with Ubuntu 26.10 (systemd 261). Machine B of the trials above, Ubuntu 26.10 with a
GNOME session, with the working tree copied over the installed package.

### The build

| Check | Observed |
|---|---|
| `dpkg-buildpackage` | Three packages built |
| `lintian` on the three packages | No tag, exit status 0 |

### Installation on a machine that never had the harness (E and F)

The results were the same on both.

| Action | Observed |
|---|---|
| `apt-get install` of the three package files | Exit status 0. `nobby-telemetry-proxy.service` and `nobby-host-proxy.service` active |
| `sudo nobby check` | 7 lines `ok`, none `WRONG`, none `note` |
| `nobby adopt AGENT --copy --no-model --every daily --preview --json -- COMMAND` as an ordinary user, then the same with `sudo`, `--yes --expect SHA256` | `status` `ok`. The agent ran and its output was in the journal |
| `nobby show AGENT --json` | `identity.source` is `systemd` |
| `man -w nobby nobby-paths nobby-telemetry nobby-desktop` | A path for each |
| `systemctl --failed` | No unit |
| `apt-get purge` of the three packages | Exit status 0. The unit file of the adopted agent remained. Not compared with what the guides state for a purge |

### Upgrade from released 0.8.5 (C and D)

Set up with the commands of 0.8.5: two agents from `nobby new`, one unit written by hand,
one daemon agent adopted in place with one ID-mapped mount, the key proxy with a model
service that answers on the machine, an egress allowlist, one shared service, and a telemetry
export to a receiver on the machine. The SHA-256 of 30 files was recorded: each unit file,
mount unit, settings file and allowlist.

The same check was run four times: with 0.8.5, after `apt-get install` of the three package
files of the test build, after a restart of `nobby-key-proxy.service` and
`nobby-host-proxy.service`, and after a reboot. The results were the same on both machines.

| Check | Observed, each of the four times |
|---|---|
| Each agent started | `Result=success` |
| The 30 recorded files | Unchanged |
| `sudo nobby check` | No line `WRONG` |
| `systemctl --failed` | No unit |
| `nobby telemetry show AGENT` | The spans stored before the upgrade |
| `MemoryPeak` of `nobby-telemetry-proxy.service` | 13 MB to 15 MB |

After the upgrade, for the agents of 0.8.5: `nobby show AGENT --json` had `identity.source`
`systemd`, and `nobby paths add AGENT --ro PATH --preview --json` gave a preview document.

The receiver of the export counted 15 requests in some checks and 16 in others. The cause
was not found.

### The corrections of the code reviews, on Ubuntu 26.10 (B)

The nine scripts that were run on Ubuntu 26.04 for
[#88](https://github.com/dendrobates/nobby-agents-harness/issues/88) to
[#97](https://github.com/dendrobates/nobby-agents-harness/issues/97) were run on B. Each
case had the result it had on 26.04. `MemoryPeak` of the telemetry proxy after the requests
of the span limit was 128 MB, under its `MemoryMax=256M`.

After the cases of the ID-mapped mounts, `systemctl --failed` listed a mount unit that
`nobby` had deleted, as `not-found failed`. `idmap.remove()` now runs `systemctl
reset-failed` for each unit it deletes; with that change the same cases left no such unit.

In the window on B: the adopt dialog, the Permissions page with the Unix user, and the
Activity page for a trace of more than 5000 spans, with the sentence that states how many
are not shown.

### Found, and not corrected in 0.8.6

- The window showed "no run recorded" for a scheduled agent that had just run and whose timer
  was not active ([#98](https://github.com/dendrobates/nobby-agents-harness/issues/98)).
- With `nobby adopt --json`, what the agent printed in its first run was not in the result
  document ([#99](https://github.com/dendrobates/nobby-agents-harness/issues/99)).

### Not run

- `nobby-desktop` started from the installed package, and an agent whose unit a package
  installs: both were run later the same day, in the section below.
- Fedora and Debian.

## 2026-12-22: corrections from two outside reviews, and the release checks repeated

Two outside reviews of commit `082294b` named defects. Each was run on a machine before its
correction where a machine can show it, and after. The corrections are the commits `f2be888`,
`b606da0`, `363bd34`, `3e3af2f` and `e7d03ba`.

### Environment

Machines A (Ubuntu 26.04.1, systemd 259) and B (Ubuntu 26.10, systemd 261) of the trials
above, each with a GNOME session. "Before": the packages built from `082294b`, or from the
commit before the correction. "After": the working tree copied over the installed package,
and then again with the three packages built from the tree of `e7d03ba` and installed, where
`dpkg -V` reported no changed file before and after the runs. The results were the same on A
and B unless a row says otherwise.

### The telemetry proxy while one agent keeps port 4318 in use

One agent sent gzip requests with the body a byte at a time, four at once, and held 300 idle
connections, for 40 s. Another agent was started three times meanwhile.

| Measured | Before | After |
|---|---|---|
| The harness's run span of the other agent stored | 0 of 3 | 3 of 3 |
| The other agent's own span on the port | 503, or the connection closed | 503, or the connection closed, in most attempts ([#105](https://github.com/dendrobates/nobby-agents-harness/issues/105)) |
| The first agent's run span, after it ended | Stored | Stored |
| `nobby-telemetry-proxy.service` | Active, 0 restarts, `MemoryPeak` 30 MB | The same |

The requests of [#97](https://github.com/dendrobates/nobby-agents-harness/issues/97), run
again after: 10,000 spans 200 and all stored, 10,001 spans 413, four requests of 4 MiB of
empty spans at once 413, the service active with 0 restarts, `MemoryPeak` 137 MB to 138 MB.

### Python started before the sandbox

An agent with `--model` wrote a `.pth` file in `HOME/.local/lib/python3.14/site-packages`
from inside its sandbox, and was started a second time. The file's line wrote down the
number of entries of `/home` and `/run` where it was run.

| Measured at the second start | Before | After |
|---|---|---|
| The line was run outside the sandbox | Yes: 2 entries of `/home` and more than 50 of `/run`, with the unit's credentials directory | No |
| The line was run by the agent's own Python inside the sandbox | Yes: 0 entries of `/home`, 3 of `/run` | Yes, the same |

### A change of an agent while systemd has a reload pending

A daemon agent adopted in place, running. `User=` and `Group=` in its unit file were
changed to another user, and systemd was not reloaded.

| Command | `082294b` | `363bd34`, which refused | `e7d03ba`, which reloads first |
|---|---|---|---|
| `nobby paths add AGENT --rw PATH --yes` | Mount units for the earlier user. "It could not be started", exit status 1 | Refused, exit status 1, nothing changed | Mount units for the user of the file. The agent restarted and runs as that user |
| A file the agent then made in PATH | Not reached | Not reached | Owned on disk by the owner of the directory |
| `nobby user set`, `nobby approvals on` | Each reported success | Refused | Not run for this agent |

`363bd34` was found wrong in the release checks. On B a snap was refreshed by snapd while
`nobby-desktop` was open, seconds after an adopt in it, and the dialog "Add a path" then
showed the refusal for the agent just adopted. Reproduced on A and B: after `systemctl
--no-reload enable` of an unrelated mount unit, `systemctl show -p NeedDaemonReload` gave
`yes` for the agent's unit and for `cron.service`, until the next reload.

| With that unrelated reload pending | `363bd34` | `e7d03ba` |
|---|---|---|
| `nobby paths add --preview` without root | Refused | Exit status 0, and the reload stays pending |
| `nobby paths add --yes`, `nobby paths remove --yes`, `nobby user set --yes`, `nobby approvals on` | Each refused | Each exit status 0, and no reload pending afterwards |
| "Add a path" in `nobby-desktop` on B, started from the installed package | The refusal | polkit's dialog, and the path is in the unit |

`NeedDaemonReload` was `no` after each of eleven commands of `nobby` run one after another.

A unit with `Group=` naming a group that may use a directory of mode 0770: before, `nobby
paths add` printed that the agent's user cannot read it, and the agent wrote there; after, it
prints no such line, and the agent wrote there.

### The egress proxy, and request headers

From an agent with an egress allowlist. A name on the list resolved to `100.64.0.5`, an
address added to the loopback interface, where a server answered.

| Request | Before (run on B) | After |
|---|---|---|
| `GET` to the listed name | 200 | 403, `resolves-to-private-address` |
| A plain `POST` through the egress proxy with `Transfer-Encoding:` and then `Transfer-Encoding: chunked` | 200; the server received both headers | 400, `framing` |
| The same two headers to the telemetry proxy | 200 | 411 |
| `Content-Length: 2` and `Content-Length: 20` to the telemetry proxy | 200 | 411 |
| A span whose resource has the key `nobby_source` | 200 | 400 |
| A span whose resource has the key `service.namespace` | 200 | 200 |

### The release checks, repeated with the packages built from the tree of `e7d03ba`

| Check | Observed |
|---|---|
| Offline tests | 50 files, 0 failed |
| `dpkg-buildpackage`, `lintian` | Three packages, no tag |
| Installation on a machine that never had the harness, two machines made from the cloud images | As in the section above |
| Upgrade from released 0.8.5, two more such machines, four checks each | As in the section above; the differences were times |
| `nobby-desktop` started from GNOME's overview with the package installed | On A and B with the packages built from `082294b` and from `3e3af2f`, and on B with those of `e7d03ba`: `/usr/bin/nobby-desktop`; the list of agents |
| In that window on B, each through polkit's dialog with the policy file of the package | With the packages of `082294b`: an agent adopted, with its first run's output shown; its timer enabled; the agent removed with its settings and state. With those of `3e3af2f`: an agent adopted. With those of `e7d03ba`: a path added |

### An agent whose unit a package installs

In the two machines of the installation check. A package made there with `dpkg-deb` had
`/usr/lib/systemd/system/agent-pk.service`, with the text `nobby adopt` writes for an agent.
The results were the same on both.

| Command | Observed |
|---|---|
| `nobby list`, `nobby show pk`, `nobby show pk --json`, `nobby user list`, `nobby check`, `nobby run pk`, `systemctl start` | Each as for another agent. `nobby show` has the line `unit` with the file, "which a package installed" |
| `nobby adopt pk`, `nobby new pk` | Exit status 1: there is an agent "pk" already |
| `nobby paths add` with and without `--preview`, `nobby user set`, `nobby telemetry on`, `nobby remove` with and without `--preview` | Exit status 1: `nobby` changes no file there |
| `nobby network limit pk HOST` | Exit status 0: a drop-in in `/etc/systemd/system/agent-pk.service.d` |
| The SHA-256 of the packaged unit file after all of them | Unchanged |

A second package had a unit with the name of an agent `nobby adopt` had made. systemd went
on loading the unit in `/etc/systemd/system`. `nobby check` had a note, `nobby show --json`
had the other file in `agent.other_unit_files`, and `nobby remove` was refused with and
without `--preview`, with the unit still there. After `dpkg -r` of that package `nobby
remove` removed the agent.

### Found, and not corrected in 0.8.6

- One agent can keep other agents' spans from the port ([#105](https://github.com/dendrobates/nobby-agents-harness/issues/105)).
- After a purge and a new installation, `nobby user list` gave "the owner" for a user the
  harness had created ([#106](https://github.com/dendrobates/nobby-agents-harness/issues/106)).
- The findings of the security review that were not corrected: [#100](https://github.com/dendrobates/nobby-agents-harness/issues/100), [#101](https://github.com/dendrobates/nobby-agents-harness/issues/101), [#102](https://github.com/dendrobates/nobby-agents-harness/issues/102),
  [#103](https://github.com/dendrobates/nobby-agents-harness/issues/103) and [#104](https://github.com/dendrobates/nobby-agents-harness/issues/104).

### Not run

- On a machine: the key proxy's refusal of the two `Transfer-Encoding` headers; a shared
  service with nested brackets and with a request sent a byte at a time; a check of the
  telemetry proxy that fails with an error. Offline tests send each to the code.
- An ID-mapped mount for a unit with `Group=`.
- A drop-in an administrator wrote for the packaged agent.
- The dialogs for a path, a run and a removal on A with the package installed.
- Fedora and Debian.

## 2026-12-23: corrections from an outside review of `f2be888`, and the release checks repeated

An outside review of commit `f2be888` named six defects as critical and ten as high. Twelve
were corrected before the release, in the commits `f1c6e47`, `cd24596`, `00ad9db` and
`7b6a572`. The others are issues ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107) to [#116](https://github.com/dendrobates/nobby-agents-harness/issues/116)). Each correction was run on a
machine before it and after it where a machine can show it. Machines A (Ubuntu 26.04.1,
systemd 259) and B (Ubuntu 26.10, systemd 261) are those of the sections above. "Before"
and "after" are the working tree of the commit before the correction, and of the
correction, copied over the installed package. Where no machine is named the result was the
same on A and B.

### What was run before and after each correction

| Defect | Before | After |
|---|---|---|
| The telemetry proxy forwarded a request it had checked as another: a second gzip member, a key given twice in one JSON object, a key with spaces around it, keys in snake case | With an export to a receiver on the machine, the receiver got a request with `nobby.source`, and one with another agent's name | Each answered 400; the receiver got the agent's own span and the harness's run span |
| A model server on a local port offers a model ID with a newline and the lines `[env]` and `ld_preload = ...` | `nobby model add` wrote them into the root-owned service file: two sections | The ID is not offered; the file has one section |
| A member of `nobby-approvers` leaves a symbolic link `ID.json.new` to a file only root reads | `sudo nobby approvals approve` wrote the decision into that file and set its mode to 0644 | The file is unchanged, mode 0600; the decision is a regular file; the link is as it was |
| `nobby adopt --copy` in root's own shell, of a directory with a set-user-ID file | The copy: `-rwsr-x--- root` | `-rwxr-x--- root` |
| `sudo nobby exec AGENT -- grep NoNewPrivs /proc/self/status`, and the open descriptors of a command there | `NoNewPrivs: 0`; four descriptors of namespaces | `NoNewPrivs: 1`; none |
| `nobby keys grant --kind` and `nobby network limit --kind` with a kind that has a newline and `ExecStartPre=...` (B) | Exit status 1, and the line was in the agent's unit | Exit status 1, the unit unchanged |
| `pkexec /usr/bin/nobby adopt --help` on a terminal with no authentication agent (B) | It asks for the password as text and waits | With `--disable-internal-agent`: exit status 127, "No authentication agent found" |
| "Adopt an agent", a text row of Advanced typed in and not applied (B, after only) | Not run. By reading, Adopt stayed available | Adopt is not available. After Enter in the row it is, and the command polkit asks for has the value typed |
| A granted path that is a symbolic link to another user's directory, below a home of mode 0700 (before on B) | `nobby adopt` exit status 0; the agent read that user's file of mode 0600 and created a file there, owned on disk by that user | Exit status 1 with the link and what it leads to; nothing written |
| A granted directory replaced by such a link after adoption, and the mount unit stopped and started (before on B) | The mount was of the other user's directory; the agent listed it and read a file of mode 0644; it could not read one of mode 0600 or create a file | "Assertion failed" for the mount unit; nothing mounted; `systemctl start` of the agent exit status 1 |

After a reboot of B, `/run/nobby-agents-harness/idmap` had mode 0700 and root as owner, and
the mount units were inactive until an agent started.

### The release checks, repeated with the packages built from the tree of `7b6a572`

| Check | Observed |
|---|---|
| Offline tests | 50 files, 0 failed |
| `dpkg-buildpackage` | Three packages |
| Installation on a machine that never had the harness, two machines made from the cloud images | As in the sections above: `nobby check` 7 ok, 0 WRONG; an agent adopted with `--expect` and run; no failed unit; purge |
| Upgrade from released 0.8.5, two more such machines, four checks each | As in the sections above. One count differed by one, in both directions: the requests the mock backend received, 15 or 16 |
| The machine scripts of the corrections of 2026-12-22 and of this section, with the packages installed on A and B and no tree copied in | Each as in its "after" above; `dpkg -V` reported no changed file before and after |

### Found, and not corrected in 0.8.6

- `nobby run AGENT` printed `status 0, 0.0 seconds` and exited 0 when the agent's mount unit
  had failed its assertion and the agent had not run ([#116](https://github.com/dendrobates/nobby-agents-harness/issues/116)).
- After `nobby remove AGENT --purge` the agent's approval `requests` and `decisions`
  directories were there, and an agent adopted with the same name got the earlier agent's
  decision for the same action and key ([#111](https://github.com/dendrobates/nobby-agents-harness/issues/111)).
- A directory above a mapped path that is replaced by a symbolic link ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107)).

### Not run

- On a machine: the time a request's body has after it waited for its bytes, and a gzip body
  on `harness.sock` above that socket's limit. Offline tests send both over sockets.
- A model ID typed by hand with a control character: an offline test.
- A set-user-ID program started under the earlier `nobby exec`. The value of `NoNewPrivs`
  was read.
- `nobby paths add` and `nobby user set` with a path that is a symbolic link. They call the
  function `nobby adopt` calls.
- A replaced directory above a mapped path.
- The window with the packages of `7b6a572` installed: the Advanced row and the polkit
  dialog were run on B from the working tree.
- `lintian` on these packages. `packaging/release.sh` runs it on the packages it builds.
- The findings of the review that are issues, except where an issue says what was confirmed.
