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

## 2026-12-13: implementation step 2, `--json` on four commands

### Environment

The two machines of the run above, with their agents and accounts, and three more scheduled
agents with an egress allowlist (`t811`, `t812`, `t813`). The installed package is the
released 0.8.4-0ppa1. The nine modules that step 2 changes or adds (`agent_cli.py`,
`agent_state.py`, `cli.py`, `hosts_cli.py`, `journal.py`, `json_document.py`, `keys_cli.py`,
`telemetry_cli.py`, `telemetry_read.py`) were copied over the installed ones in
`/usr/lib/python3/dist-packages/nobby_harness`. No package was built: `nobby --version` and
the key `nobby` of each document are `0.8.4`.

Each command was run as `root`, `inst`, `sudoonly` and `plain`. Its standard output was
parsed with `json.loads`.

### Observed results, the same on both machines

| Command | `root`, `inst` | `sudoonly`, `plain` |
|---|---|---|
| `nobby list --json` | One line. `status` `ok`. `failer`: `active_state` `failed`, `last_result` `exit-code`, `last_exit` a time. `sched`: `network` `limited` | The same document |
| `nobby show failer --json` | `status` `ok`; sections `agent`, `systemd`, `identity`, `grants`, `network`, `telemetry`, `approvals` `ok`, `sandbox_view` `not_collected` (`requires_root`). `systemd`: `result` `exit-code`, `exit_status` 2, `invocation_id`, `started`, `exited`. `grants.paths`: `--ro /etc/nobby-agents/failer`, `--rw /var/lib/nobby-agents/failer` | The same document |
| `nobby show lr --json` | `agent.mode` `long-running`, `systemd.active_state` `active`, `systemd.started` a time, `systemd.result` `null`, `systemd.timer` `null`, `systemd.memory_max` 268435456 | The same |
| `nobby show sched --json` | `systemd.result` `null`, `systemd.exited` `null`, `systemd.timer`: `active_state` `inactive`, `last` `null`, `next` `null`. `network`: `policy` `limited`, `hosts` 1 | The same |
| `nobby show nobody --json` | `status` `error`, `error.code` `agent_not_found`, exit status 1, the message on standard error | The same |
| `nobby network show sched --json` | `status` `ok`; `policy`: `limited`, `127.0.1.2`, `hosts` `["example.com"]`; `connections` `ok` | `status` `partial`; `policy` `ok`; `connections` `unavailable` (`permission_denied`); exit status 0 |
| `nobby telemetry show failer --json` | `status` `ok`; the first trace `failed` `true`; its first span `status` `error`, `provenance` `harness`, with `run` | `status` `partial`; `traces` `unavailable` (`permission_denied`); exit status 0 |
| `nobby telemetry show sched --json` | `traces.since` `24 hours ago`, `truncated` `false`; the second span of the first trace has `provenance` `agent_unit` | As above |
| `nobby telemetry show sched --since sometime --json` | `status` `error`, `error.code` `invalid_since`, exit status 1 | `status` `partial`, exit status 0 |
| `nobby show sched` | The six lines and the probe's lines, exit status 0 (`root`). As `inst`: as in the next column | The six lines, then on standard error `nobby show: what its sandbox allows it to see and reach is measured in a transient unit, which requires root. Run: sudo nobby show sched`, exit status 1 |
| `nobby network show sched` | The allowlist and the counts | The allowlist, then `Today: not known. This user cannot read the journal of the system, where the egress proxy logs each connection. Run it with sudo, or as a member of the group adm or systemd-journal.`, exit status 0 |
| `nobby network list` | One line for each agent with its counts | `today: not known` on each line, then `The counts are not known: this user cannot read the journal of the system, ...` |

`systemctl show agent-failer.service -p InvocationID --value` and `trace_id` of the first trace
of `nobby telemetry show failer --json` were the same 32 characters, in each machine.

With `/etc/systemd/system/agent-sched.service.d/20-hosts.conf` moved away and
`systemctl daemon-reload`, the allowlist file left in place: `nobby list` printed
`sched   -     scheduled     inactive  limited, not loaded  -`, and `nobby list --json` and
`nobby show sched --json` had `limited_not_loaded`. With the file moved back and
`daemon-reload`: `limited`.

### Limits of `nobby telemetry show AGENT --json`

660 requests of one trace of 100 spans each were sent to `127.0.0.1:4318` under the agent name
`load`, and 660 under `load2`, 20 requests a second; every request was answered 200. journald
stored 59,297 entries for `load` on machine A and 58,297 on machine B, and 44,300 for `load2`
on both; its rate limit suppressed the others (`nobby telemetry list` reported 28,403 and
29,403).

| Command, as root | Machine A | Machine B |
|---|---|---|
| `nobby telemetry show load2 --json`: `truncated`, `limit` | `true`, `entries` | `true`, `entries` |
| Traces, spans, bytes of the document | 50, 5,000, 1,544,047 | 50, 5,000, 1,544,047 |
| Time, maximum resident set | 1.27 s, 140,616 KiB | 1.31 s, 140,760 KiB |
| `nobby telemetry show failer --json`: traces, time, maximum resident set | 2, 0.07 s, 29,736 KiB | 2, 0.07 s, 29,888 KiB |
| `nobby telemetry list`: time, maximum resident set | 1.41 s, 155,324 KiB | 1.44 s, 155,416 KiB |
| `nobby list --json`, `nobby show sched --json`: time | 0.08 s, 0.06 s | 0.07 s, 0.06 s |

`nobby telemetry list` printed `The journal holds more than 50,000 entries of
nobby-telemetry-proxy.service for this time. The latest 50,000 were read: what is printed
here is of those. A later --since reads fewer.`

Before `nobby telemetry show` read the entries of the agent named only, with the same
journal: `nobby telemetry show failer --json` took 1.39 s on machine A and 1.42 s on machine
B and had `truncated` `true`, `limit` `entries`. The number of traces it returned was not
recorded.

A first run sent the 660 traces of `load` with span times up to 660 s earlier than the time
each was sent. `nobby telemetry show load --json` then returned 0 traces with `limit`
`entries`: each root span began before the earliest entry read. The traces of `load2` were
stamped when sent.

`sudo nobby telemetry show failer --json`, with its standard output piped to a command that
exited at once, ended with a Python traceback, `BrokenPipeError`.

### Test files

Every file `tests/test_*.py`, 40 files, exited with status 0: as a user who is not root on
the machine that holds the clone (Ubuntu 26.04.1, Python 3.14), and as root and as a user who
is not root in a container. A first run as a user who is not root failed 5 tests of
`tests/test_agent_cli.py`: `nobby show` tested the effective UID before it called the helper
that those tests replace. The test of the UID is now `agent_cli._root()`.

### Not run

- A package built from the changed source, and lintian.
- `agent_removed`, and `/etc/systemd/system` made unreadable, on a machine.
- An allowlist file of mode 0600 with the changed modules.
- Any GTK program.

## 2026-12-14: a test build of the source of implementation step 2, and lintian

### Environment

The machine that holds the clone, Ubuntu 26.04.1, as a user who is not root. lintian
2.129.0ubuntu2.2. The source is commit `e810c12` with the changes of implementation step 2,
the changelog entry `0.8.5-0ppa1` and `__version__` `0.8.5`, committed in a copy of the clone.

### Commands

    for f in tests/test_*.py; do python3 "$f" || break; done
    OUT=DIRECTORY bash packaging/build-deb.sh

### Observed results

Every file `tests/test_*.py`, 40 files, exited with status 0.

`packaging/build-deb.sh` exited with status 0 and wrote
`nobby-agents-harness_0.8.5-0ppa1~test202612141037_all.deb` and
`python3-nobby-harness_0.8.5-0ppa1~test202612141037_all.deb`.

`lintian --info --display-info --pedantic` printed no `E:` line and no `W:` line. It printed
4 `I:` lines (`debian-watch-file-is-missing`, `out-of-date-standards-version 4.7.3`,
`package-contains-empty-directory`, `systemd-service-file-missing-documentation-key`) and 9
`P:` lines, `maintainer-manual-page`, one for each manual page in `packaging/debian`.

### Not run

- Installation of the built packages on a machine.
- Any GTK program.

## 2026-12-19: implementation step 3, the window and the Agents view

### Environment

The machine that holds the clone, Ubuntu 26.04.1, as a user who is not root, in a session
with no display. PyGObject 3.56.2, GTK 4.22.4, libadwaita 1.9.1. The source is the clone
with the files of implementation step 3, not committed. No package was built and nothing
was installed.

### Commands

    python3 tests/test_desktop_client.py
    python3 tests/test_desktop_runner.py
    GDK_BACKEND=x11 GSK_RENDERER=cairo xvfb-run -a python3 PROGRAM STUB IMAGE WIDTH HEIGHT

`PROGRAM` is not in the repository. It sets `client.NOBBY` to `STUB`, a shell script
that prints one document, opens the window of `desktop/nobby_desktop/app.py`, and saves the
window as a PNG file with `Gtk.WidgetPaintable` and the window's renderer.

### Observed results

`tests/test_desktop_client.py`: 17 tests, exit status 0. `tests/test_desktop_runner.py`: 9
tests, exit status 0, in 7 s.

| The stub prints | Window | Observed in the image |
|---|---|---|
| A document with four agents | 750 by 550 | Four rows. Each: the name, the kind and mode, and `State`, `Last result`, `Network`, `Telemetry` on one line. `active` and `success` in green, `failed` and `exit-code` in red, each as a word |
| The same | 350 by 630 | The same rows; the four cells on two lines. No horizontal scrolling |
| A document with no agent | 550 by 410 | "There is no agent on this machine" and "Make one: sudo nobby new NAME" |
| An error document, `units_unreadable`, exit status 1 | 550 by 410 | "The agents were not read" and the document's sentence |
| Nothing: the path of the stub does not exist | 550 by 410 | "The agents were not read" and "PATH is not installed, and nobby-desktop reads agents with the command "nobby list"." |
| Four agents, then on Refresh the error document | 550 by 510 | The four rows stay. A banner above them: "Not refreshed." and the document's sentence |

A window asked to be 760 or 360 wide was 750 or 350 wide in the image.

### Not run

- A GNOME session, a Wayland compositor, the GL renderer.
- Input: a key, a pointer, the clipboard, a screen reader.
- The installed `/usr/bin/nobby`. The stub printed documents written by hand in the form
  of `nobby list --json`.
- Ubuntu 26.10.

## 2026-12-19: implementation step 4, selection and the Permissions and Activity views

### Environment

The machine that holds the clone, Ubuntu 26.04.1, as a user who is not root, in a session
with no display. PyGObject 3.56.2, GTK 4.22.4, libadwaita 1.9.1. The source is the clone
with the files of implementation step 4, not committed. No package was built and nothing
was installed.

### Commands

    python3 tests/test_desktop_client.py
    python3 tests/test_telemetry_read.py
    GSK_RENDERER=cairo xvfb-run -a -s "-screen 0 1280x1400x24" python3 PROGRAM STUB IMAGE AGENT VIEW WIDTH HEIGHT

`PROGRAM` is not in the repository. It sets `client.NOBBY` to `STUB`, opens the window,
calls `activate()` on the row of `AGENT`, makes `VIEW` the visible view, and saves the
window as a PNG file 2.5 s later. `STUB` is a Python program that prints one document for
each of the four commands, written by hand in the form of `nobby --json`; with
`NOBBY_STUB=unreadable` in the environment the sections read from the system journal are
`unavailable` with `permission_denied`.

### Observed results

`tests/test_desktop_client.py`: 35 tests, exit status 0. `tests/test_telemetry_read.py`: 66
tests, exit status 0.

| Agent of the stub, view | Window | Observed in the image |
|---|---|---|
| Scheduled, Permissions | 750 by 890 | The agent's name in the header, a control to go back, Refresh, "Copy command", the switcher with Permissions selected. "Configured in the unit". `Unix user` with user, group and UID; two readable paths; one writable path; one model service; `Credential names`: `None`; `Network`: `limited`, DNS `blocked` |
| Scheduled, Activity | 750 by 1090 | `Last invocation of agent-mail.service` with `failed` and `exit-code, exit status 1` in red. `Tokens`: one sentence. Two traces; the first open with five span lines: the run span `sent by the harness`, the agent's `chat` span `sent by the agent's unit`, the key proxy's `sent by the key proxy`, two `CONNECT HOST:443` lines `sent by the egress proxy`, the refused one in red with `failed: host-not-allowed`. Three rows of connections; the row of host `-` titled "Refused before a request was read, not attributed to the agent" |
| The same | 350 by 890 | The same content; each span line on two lines. No horizontal scrolling |
| Daemon, Activity | 750 by 1190 | `State`: `active, running` in green. `Result`: "none yet: the unit has not exited". One trace of five spans of the agent's unit. Under it the five spans of `proxy_spans` under `Run ID ...`, each with its time. The sentence under the view with the time the document was generated |
| Scheduled, Activity, `NOBBY_STUB=unreadable` | 750 by 790 | The last invocation as above. `Tokens`, `Traces`, the proxies' spans and the connections each show one sentence in place of rows: "... could not be read: this user has no permission to read the source." |

The program printed the commands "Copy command" would copy: `nobby show AGENT` and
`nobby network show AGENT` for Permissions; those two and `nobby telemetry show AGENT` for
Activity.

### Not run

- A GNOME session, a Wayland compositor, the GL renderer.
- Input: a key, a pointer, the clipboard, a screen reader. The row was activated by the
  program. Going back, Refresh on an agent's page, opening a second trace and a failed
  refresh on an agent's page were not exercised.
- The installed `/usr/bin/nobby`, and `totals` and `sender` printed by `nobby` on a machine
  with stored spans.
- Ubuntu 26.10.

## 2026-12-20: `totals` and `sender` on stored spans, and `documents.py` with the installed `nobby`

### Environment

One virtual machine, Ubuntu 26.04, with the test build `0.8.5-0ppa1~test202612192005` of
`nobby-agents-harness` and `nobby_harness/telemetry_read.py` of commit `55b38d1` copied
over the installed file. The rest of the installed package is from before the rename of
`long-running` to `daemon`. The journal held the spans of the Hermes Agent 0.23.5 and
OpenClaw runs of 2026-12-20 through hosted model services (`trials/proxy-spans.md`). No
request to a model service was made. GTK is not installed in the machine: no window was
opened.

### Commands

As root, with `SINCE` `2026-12-19 00:00:00`:

    nobby telemetry list --since SINCE
    nobby telemetry show AGENT --since SINCE --json
    nobby telemetry show AGENT --since SINCE

Then a Python program, not in the repository, as root and as an account in no supplementary
group: for each of `nobby list`, `nobby show AGENT`, `nobby network show AGENT` and
`nobby telemetry show AGENT` it runs the argument vector of `client.request()`, gives the
output to `client.interpret()`, and prints what `documents.agents()`,
`documents.permissions()` and `documents.activity()` return.

### Observed results

| | `hermes` | `openclaw` |
|---|---|---|
| `nobby telemetry list`, tokens in and out | 45,393 and 276 | 55,408 and 178 |
| `totals` of `show --json` | 45,393 and 276 | 55,408 and 178 |
| Traces, spans in `proxy_spans`, spans in all | 4, 26, 36 | 2, 1, 5 |
| Sum of the traces' `tokens_in` and `tokens_out` | 44,839 and 249 | 55,408 and 178 |
| Sum over `proxy_spans` | 45,393 and 276 | 0 and 0 |
| `sender` `run_span`, `key_proxy`, `egress_proxy` | 2, 18, 8 | 1, 3, 1 |
| `provenance` `agent_unit`, `sender` `null` | 8 | 0 |
| `provenance` `harness`, `sender` `null` | 0 | 0 |
| Lines of `show` ending `sent by the harness`, `sent by the key proxy`, `sent by the egress proxy` | 2, 18, 8 | 1, 3, 1 |

- For `hermes` the sum of the traces and of `proxy_spans` is 90,232 tokens in, and `totals`
  is 45,393: each call has the Hermes Agent plugin's span in a trace and the key proxy's
  span in `proxy_spans`.
- As root, `documents.permissions()` returned for each agent the Unix user, the readable
  and writable paths of the unit, `Other sandbox options` with `--tmp /home/tester`,
  the network policy and the allowlist entry. `documents.activity()` returned the last
  invocation, the sentence "45,393 tokens in, 276 out since 2026-12-19 00:00:00. Each model
  call is counted once.", 4 traces with their span lines, the spans of `proxy_spans` under
  two run IDs (12 and 14), and the egress proxy's counts for each host.
- As the account in no supplementary group: the documents had the statuses `ok`, `partial`
  and `partial`. `documents.activity()` returned the last invocation, and for the tokens
  and the traces "... could not be read: this user has no permission to read the source."
- `documents.agents()` showed the mode `long-running`, which the installed package prints.

### Not run

- The window. `app.py` was not imported in the machine.
- Ubuntu 26.10.
- A package built from commit `55b38d1`.

## 2026-12-20: implementation step 5, the package `nobby-desktop` installed, run and removed

### Environment

Two new virtual machines made from the distributions' cloud images, each with 2 CPUs and
4 GiB: Ubuntu 26.04.1 (systemd 259) and Ubuntu 26.10 (systemd 261). No graphical session.
The account that ran the program is a member of no supplementary group.

The packages are a test build of commit `3ef5249`, version `0.8.5-0ppa1~test202612200050`,
made with `bash packaging/build-deb.sh` on the machine that holds the clone. lintian
2.129.0 with `--info --display-info --pedantic` printed no error and no warning for it.
Release 0.8.4.1 was installed from its package files.

### Commands

In each machine, as root unless stated:

    apt-get install -y OLD/nobby-agents-harness_0.8.4.1-0ppa1_all.deb OLD/python3-nobby-harness_0.8.4.1-0ppa1_all.deb
    (three agents, the key proxy with a mock model service, and an egress allowlist set up, and each agent run)
    apt-get install -y NEW/nobby-agents-harness_*.deb NEW/python3-nobby-harness_*.deb
    systemctl restart nobby-key-proxy.service nobby-host-proxy.service
    (each agent run again)
    nobby check
    apt-get install -y NEW/nobby-desktop_*.deb
    dpkg -L nobby-desktop
    desktop-file-validate /usr/share/applications/dev.nobbyagents.Desktop.desktop
    appstreamcli validate --no-net /usr/share/metainfo/dev.nobbyagents.Desktop.metainfo.xml
    GSK_RENDERER=cairo xvfb-run -a timeout 8 nobby-desktop          (as the account)
    nobby-desktop --help-all                                        (as the account, no display)
    GSK_RENDERER=cairo xvfb-run -a python3 PROGRAM PREFIX AGENT     (as the account, then as root)
    apt-get remove -y nobby-desktop
    apt-get install -y NEW/nobby-desktop_*.deb
    apt-get purge -y nobby-desktop
    nobby check

`PROGRAM` is not in the repository. It imports `nobby_desktop` from
`/usr/share/nobby-desktop`, leaves `client.NOBBY` as `/usr/bin/nobby`, opens the window,
saves the Agents view as a PNG file, calls `activate()` on the row of `AGENT`, and 7 s
later saves the Permissions view and the Activity view.

### Observed results

The output of the two machines differed only in the release, the systemd version and the
versions of the dependencies.

| Step | Observed |
|---|---|
| Upgrade of the two harness packages from 0.8.4.1 | Exit status 0. `nobby-desktop` not installed; `/usr/bin/nobby-desktop` and `/usr/share/nobby-desktop` absent; `gir1.2-adw-1` not installed. The agents ran; `nobby check` exit status 0 |
| Install of `nobby-desktop` | Exit status 0. On Ubuntu 26.04.1: 127 packages set up, `python3-gi` 3.56.2, GTK 4.22.4, libadwaita 1.9.1. On Ubuntu 26.10: 123 packages, 3.57.1, 4.24.1, 1.10.0 |
| Installed files | The desktop entry, the metainfo, the two icons, the man page, `changelog.Debian.gz` and `copyright`, the launcher (mode 0755) and four modules under `/usr/share/nobby-desktop`, `/usr/share/python3/runtime.d/nobby-desktop.rtupdate`, and `/usr/bin/nobby-desktop` as a symbolic link to `../share/nobby-desktop/bin/nobby-desktop`. Four byte-compiled files. Maintainer scripts: `postinst` and `prerm`, generated by `dh_python3`. No unit file. No import statement names `nobby_harness` |
| `desktop-file-validate` | Exit status 0, no output |
| `appstreamcli validate` | "Validation was successful", with two remarks of the level pedantic: the ID has an uppercase letter, and the component lists no release |
| `timeout 8 nobby-desktop` | Exit status 124: the program was running after 8 s. No line on standard error other than those of the display. No process of it afterwards |
| `nobby-desktop --help-all`, no display | Exit status 0 |
| The window, as the account | The module was `/usr/share/nobby-desktop/nobby_desktop/app.py`; the icon name was `dev.nobbyagents.Desktop` and the icon theme had it. Agents: three rows. Permissions of one agent. Activity: the last invocation, and for the tokens, the traces, the proxies' spans and the connections one sentence each, "... could not be read: this user has no permission to read the source." |
| The window, as root | The same Agents and Permissions. Activity: the last invocation; "0 tokens in, 0 out since 24 hours ago. Each model call is counted once."; two traces, the first open with the run span `sent by the harness`, a `chat` span `sent by the key proxy`, two `CONNECT ADDRESS:PORT` lines `sent by the egress proxy`, one of them refused and in red, and three spans `sent by the agent's unit`; the egress proxy's counts for two hosts |
| Files of the account after the runs | None newer than the install, outside the caches of Mesa and fontconfig |
| `apt-get remove nobby-desktop` | Exit status 0. None of its files was left. dpkg had no record of the package |
| `apt-get purge nobby-desktop`, from the installed state | Exit status 0. No file or directory named `nobby-desktop`, `nobby_desktop` or `dev.nobbyagents*` on the machine outside `/tmp`, `/home` and apt's own directories |
| `nobby check` after the removal | Exit status 0 |

- The mock model service of this setup states no usage, so the token counts were 0.
- `apt-get purge nobby-desktop` after `apt-get remove` printed "Unable to locate package"
  with exit status 100: the package has no configuration file, so `remove` leaves no record
  to purge, and the package file is not in an archive apt knows.

### Not run

- A GNOME session, a Wayland compositor, the GL renderer.
- Input: a key, a pointer, the clipboard, a screen reader. The row was activated by the
  program.
- The launcher entry and the icon in GNOME Shell and in GNOME Software.
- A desktop installation of either release.
- An install from the PPA: the packages were installed from files.

## 2026-12-21: `telemetry_proxy` in `nobby telemetry show AGENT --json`, and the Activity view

The fix of [#84](https://github.com/dendrobates/nobby-agents-harness/issues/84).

### Environment

One virtual machine, Ubuntu 26.04.1, systemd 259, with the working tree's `nobby_harness`
copied over the installed package and `nobby-desktop` started from the working tree in the
GNOME session of `tester`. Commands ran as `tester`, a member of `adm`, unless `root` is
named. The agent `sched` had four traces in the last 24 hours.

### Observed

| State made, in order | `telemetry_proxy` of `nobby telemetry show sched --json` | Activity view of `sched` |
|---|---|---|
| `nobby-telemetry-proxy.service` `active` | `active_state` `active`, `port` 4318, `port_listening` `null`, `port_held_by` `null` | Not captured |
| `systemctl stop` of it, as `root` | `inactive`, `port_listening` `false`, `port_held_by` `null`. `traces`: `ok`, 4 traces | A row with a warning icon between the last invocation and Tokens: "The telemetry proxy is not running: nobby-telemetry-proxy.service is inactive. Nothing listens on port 4318: every span agents send is dropped." |
| `python3 -m http.server 4318` on 127.0.0.1 as `tester` | `inactive`, `port_listening` `true`, `port_held_by` `python3` | After a refresh: "... is inactive. python3 receives the spans agents send to port 4318, and nothing is stored on this machine." |
| The same listener as `root` in place of the one of `tester` | `inactive`, `port_listening` `true`, `port_held_by` `null` | Not captured |
| `systemctl start nobby-telemetry-proxy.service` as `root` with that listener | `systemctl is-active`: `inactive`. The section as in the row above | Not captured |
| The listener stopped; the service started, then `systemctl kill -s KILL` of it | `activating`, `port_listening` `false`. `systemctl show`: `SubState=auto-restart`, `Result=signal` | Not captured |

`nobby telemetry show sched`, the text form, printed in the second state: "The telemetry proxy
is not running, so nothing is stored now. See: systemctl status
nobby-telemetry-proxy.service". It printed that line before this fix.

### Not run

- The state `failed`: the service restarts after a signal, and does not start while another
  program holds the port. Covered by an offline test of the sentence.
- An agent with no trace in the time read, for "None is stored for this time.": every
  agent of the machine had traces. Covered by an offline test.
- Ubuntu 26.10.
- The sentence for a listener whose name the user cannot see, in the window.
