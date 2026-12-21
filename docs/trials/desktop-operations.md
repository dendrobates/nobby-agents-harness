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
