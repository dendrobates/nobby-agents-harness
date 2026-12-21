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
