# Test record: `nobby-desktop` and JSON output

Design note: `design/desktop.md`. Each run has its date, environment, commands and observed
results.

## 2026-12-13: access of root and of three accounts to the reads of release 0.8.4

Implementation step 1 of `design/desktop.md`. No code of the harness was changed.

### Environment

Two virtual machines made for this run from the distributions' cloud images (QEMU with KVM,
2 CPUs, 4 GiB), with the released packages `nobby-agents-harness` and
`python3-nobby-harness`, version 0.8.4-0ppa1, installed from the `.deb` files that were
uploaded.

| Machine | Ubuntu | systemd | Python |
|---|---|---|---|
| A | 26.04.1 LTS | 259 (259.9-0ubuntu0.1) | 3.14.4 |
| B | 26.10 | 261 (261.3-0ubuntu3) | 3.14.8 |

Neither machine has a graphical session or a desktop installation.

### Setup, as root in each machine

    nobby new sched
    nobby new failer --no-run
    (the file /usr/local/share/nobby-agents/failer/agent.py replaced with text that is not a valid program)
    systemctl start agent-failer.service
    nobby adopt lr --long-running --copy --no-model --network open --memory 256M --yes -- /bin/bash /opt/lr/run.sh
    systemctl start agent-lr.service
    nobby network limit sched example.com
    nobby run sched

`agent-failer.service` ended with `Result=exit-code`, `ExecMainStatus=2`. `agent-lr.service`
was `active`. `agent-sched.service` ended with `Result=success`.

| Account | Groups |
|---|---|
| `root` | `root` |
| `inst` | `inst adm cdrom sudo dip plugdev users lpadmin` |
| `sudoonly` | `sudoonly sudo` |
| `plain` | `plain` |

No account but `root` used `sudo`. Each command below was run as each account with
`sudo -n -u ACCOUNT -H` from the machine's administrative account.

### File modes and the journal's ACL, both machines

    755 root:root /etc/systemd/system
    644 root:root /etc/systemd/system/agent-sched.service
    755 root:root /etc/systemd/system/agent-sched.service.d
    644 root:root /etc/systemd/system/agent-sched.service.d/20-hosts.conf
    755 root:root /etc/nobby-agents
    755 root:root /etc/nobby-agents/hosts
    644 root:root /etc/nobby-agents/hosts/sched.conf
    700 root:root /etc/nobby-agents/private
    751 nobby-agents:nobby-agents /var/lib/nobby-agents
    2755 root:systemd-journal /var/log/journal

    # file: /var/log/journal/MACHINE-ID/system.journal
    # owner: root
    # group: systemd-journal
    user::rw-
    group::r-x	#effective:r--
    group:adm:r--
    mask::r--
    other::---

### Observed results, the same on both machines except where a row names one

| Command | `root` | `inst` | `sudoonly` | `plain` |
|---|---|---|---|---|
| `nobby list` | Three agents, exit status 0 | Same | Same | Same |
| `nobby show sched` | The six summary lines and the probe's lines, exit status 0 | The first line is `nobby run: no unit agent-sched.service`, then the six summary lines; exit status 2 | As `inst` | As `inst` |
| `nobby network show sched` | The allowlist and the counts, exit status 0 | Same | The allowlist and `Today: it requested no host.`, exit status 0 | As `sudoonly` |
| `nobby network list` | One line for `sched` with counts, exit status 0 | Same | The same line, exit status 0 | As `sudoonly` |
| `nobby telemetry show failer` | One trace, `failed`, `invoke_agent failer ... failed: exit-code: exit status 2    sent by the harness`, exit status 0 | Same | `this user cannot read the journal of the system, where the spans are stored. Run it with sudo, or as a member of the group adm or systemd-journal.`, exit status 1 | As `sudoonly` |
| `nobby telemetry show sched`, `nobby telemetry list` | Two traces for `sched`, exit status 0 | Same | The same sentence, exit status 1 | As `sudoonly` |
| `nobby user list` | Three users, exit status 0 | Same | Same | Same |
| `systemctl show agent-failer.service -p ActiveState -p SubState -p Result -p ExecMainStatus -p InvocationID -p ExecMainExitTimestamp -p NRestarts` | `failed`, `failed`, `exit-code`, `2`, the invocation ID, the time, `0` | Same | Same | Same |
| `systemctl show agent-sched.service -p IPAddressDeny -p User -p MemoryMax` | `0.0.0.0/0 ::/0`, `_nobby-agent-sched`, `536870912` | Same | Same | Same |
| `systemctl show agent-lr.service -p ActiveState -p ActiveEnterTimestamp -p MemoryMax` | `active`, the time, `268435456` | Same | Same | Same |
| `cat /etc/systemd/system/agent-sched.service`, `cat /etc/nobby-agents/hosts/sched.conf` | Read | Read | Read | Read |
| `journalctl -u agent-failer.service`, `journalctl -u nobby-host-proxy.service` | Read | Read | `No journal files were opened due to insufficient permissions.`, exit status 1 | As `sudoonly` |
| `ls /var/lib/nobby-agents`, `ls /etc/nobby-agents/private` | Read | `Permission denied` | `Permission denied` | `Permission denied` |

The invocation ID that `systemctl show agent-failer.service` printed to every account was
the trace id of the run span that `nobby telemetry show failer` printed to `root` and `inst`.

On machine A the egress proxy logged no line for `sched`, and `nobby network show sched`
printed `Today: it requested no host.` to all four accounts. On machine B the egress proxy
logged `agent=sched host=- refused=unidentified n=1`: `root` and `inst` got

    Today:
      refused   -                                            1    unidentified

and `sudoonly` and `plain` got `Today: it requested no host.`, exit status 0.

With `/etc/nobby-agents/hosts/sched.conf` set to mode 0600, as `plain`, both machines:

    AGENT   KIND  RUNS          STATE     NETWORK    TELEMETRY
    failer  -     scheduled     failed    open       -
    lr      -     long-running  active    open       -
    sched   -     scheduled     inactive  not known  -
        [exit status 0]
    nobby network: /etc/nobby-agents/hosts/sched.conf: cannot be read (Permission denied)
        [exit status 1]

### Packages for `nobby-desktop`, candidate versions in the archive

| Package | Ubuntu 26.04.1 | Ubuntu 26.10 |
|---|---|---|
| `python3-gi`, `python3-gi-cairo` | 3.56.2-1 | 3.57.1-1 |
| `gir1.2-gtk-4.0`, `libgtk-4-1` | 4.22.4+ds-0ubuntu0.2 | 4.24.1+ds-1 |
| `gir1.2-adw-1`, `libadwaita-1-0` | 1.9.1-0ubuntu0.2 | 1.10.0-0ubuntu2 |

None was installed.

### The groups of the account an Ubuntu desktop installer creates

Read on one machine that was installed from an Ubuntu 26.04 desktop image
(`/var/log/installer/media-info`: `Ubuntu 26.04 "Resolute Raccoon" - Daily amd64
(20260325)`), now Ubuntu 26.04.1: the account created at installation is a member of `adm`,
`cdrom`, `sudo`, `dip`, `plugdev`, `users` and `lpadmin`, and of groups added since. Which of
those the installer added and which were added later was not determined.

### Not run

- An Ubuntu 26.10 desktop installation, and a new Ubuntu 26.04 desktop installation.
- Any command in a graphical session. Any GTK program.
- `/etc/systemd/system` made unreadable.
- An agent of a kind with a telemetry plugin, an agent with a key proxy token, an agent
  with approvals on.
- The cause of `refused=unidentified` on machine B: not examined.
