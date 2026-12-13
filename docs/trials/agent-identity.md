# Agent identity: trial record

The dated runs behind `design/agent-identity.md`: what was run, on what, and what was not.
The text below is as it was written at the time of each run.

In this record `P` is a login on the virtual machine with UID and GID 1000 and home
`/home/P`, mode 0750. `Q` is a second login, UID 1001.

## Test run: `systemd-sysusers` and an agent adopted in place as a user of its own (2026-12-10)

One virtual machine, Ubuntu 26.04.1, amd64, systemd 259.9, kernel 7.0.0-44, ext4,
util-linux 2.41.3. A test build of 0.8.3. Every command was run as root.

Hermes Agent and OpenClaw were already adopted with `--in-place` as `P`:

| Unit | Directories the unit grants | `ExecStart=` command |
|---|---|---|
| `agent-hermes.service` | `--rw /home/P/.hermes`, `--ro /home/P/.hermes/hermes-agent` | `hermes gateway run` |
| `agent-openclaw.service` | `--rw /home/P/.openclaw`, `--ro /home/P/.npm-global` | `node .../openclaw/dist/index.js gateway --port 18789` |

### Baseline, as `P`

Each unit was started, read after 20 s, and stopped.

| Unit | State | `NRestarts` | User of the main process |
|---|---|---|---|
| `agent-hermes.service` | `active` | 0 | `P` |
| `agent-openclaw.service` | `active` | 0 | `P` |

### `systemd-sysusers`

| Check | Result |
|---|---|
| `/etc/sysusers.d` | Does not exist. `/usr/lib/sysusers.d` exists |
| `systemd-sysusers --dry-run` of a `u` line with a 31-character name | `Would write /etc/shadow…` |
| The same with a 32-character name | `'nobby-agent-aaaaaaaaaaaaaaaaaaaa' is not a valid user or group name.` |
| A `u` line with the GECOS field `"Agent: hermes"` | `'Agent: hermes' is not a valid GECOS field.` No user was created |
| `u nobby-agent-hermes - "Agent hermes" /home/P /usr/sbin/nologin` | `Creating group 'nobby-agent-hermes' with GID 982.` and `Creating user 'nobby-agent-hermes' (Agent hermes) with UID 982 and GID 982.` |
| The same line for `nobby-agent-openclaw` | UID 981 and GID 981 |

### With POSIX ACLs

The package `acl` was installed for this run; the image does not have it. For each agent,
with `U` its user and `D` each of its two directories:

    setfacl -m u:U:--x /home/P
    setfacl -R -m u:U:rwX D
    find D -type d -exec setfacl -m d:u:U:rwX,d:u:P:rwX {} +

and a drop-in of the unit with `User=U` and `Group=U`. Each unit was started and read after
30 s.

| Unit | State | `NRestarts` | Lines in the unit's journal |
|---|---|---|---|
| `agent-hermes.service` | `activating` | 3 | `[gateway] Warning: SQLite session store unavailable, falling back to JSONL: [Errno 1] Operation not permitted: '/proc/self/fd/14'`; `RuntimeError: SessionStore SQLite handle unavailable`; `state.db did not open: PermissionError: [Errno 1] Operation not permitted: '/proc/self/fd/14'` |
| `agent-openclaw.service` | `active` at the time of the reading | 4 | `[openclaw] The CLI command failed.`; `[openclaw] log file append failed; records dropped; check that the path is a writable regular file; file=openclaw-2026-12-10.log`; `agent-openclaw.service: Failed with result 'exit-code'.` three times |

- A file the agent's user created had the ACL `user::rw- user:U:rwx #effective:rw-
  user:P:rwx #effective:rw- group::--- mask::rw- other::---`. `P` could read it and append to
  it.
- Files the run created were owned by `U` (`state.db-shm`, `gateway-starts.log`,
  `openclaw.sqlite-wal`) and files that existed before stayed owned by `P`.

The ACLs were removed with `setfacl -R -b`, and the 12 files owned by the two agent users
were given back to `P`, before the next run.

### With an ID-mapped mount

For each agent, with `A` and `G` the UID and GID of its user and `D` each directory:

    mount --bind -o "X-mount.idmap=u:1000:A:1 g:1000:G:1" D /run/nobby-idmap/NAME_D

and a drop-in of the unit:

    [Service]
    User=nobby-agent-NAME
    Group=nobby-agent-NAME
    TemporaryFileSystem=/home/P:mode=0755
    BindPaths=/run/nobby-idmap/NAME_D:D

`/run/nobby-idmap` was mode 0711, owned by root. Each unit was started and read after 35 s.

| Unit | State | `NRestarts` | User of the main process | `HOME` | Files under its directories not owned by `P`, on disk |
|---|---|---|---|---|---|
| `agent-hermes.service` | `active` | 0 | `nobby-agent-hermes` | `/home/P` | 0 |
| `agent-openclaw.service` | `active` | 0 | `nobby-agent-openclaw` | `/home/P` | 0 |

- Files the runs created or changed were owned by `P`, with the modes the agent gave them:
  `state.db-shm` 600, `kanban.db-wal` 644, `openclaw.sqlite` 600, `openclaw-2026-12-10.log`
  600.
- The journal of `agent-hermes.service` had no line matching `denied`, `EACCES`, `EPERM`,
  `error`, `traceback`, `not permitted` or `failed`.
- The journal of `agent-openclaw.service` had four such lines. Two report a failure:
  `[gateway] Unable to read systemd stop timeout; system manager agent-openclaw.service:
  systemctl show exited 1: System has not been booted with systemd as init system (PID 1).
  Can't operate.` and `[gateway] remote model catalog refresh failed; next check in 6 hours,
  or run openclaw models refresh`. One of the two also appeared in a 20 s run as `P` after
  the restore; which one was not recorded.
- Each unit stopped with the result `success`.

### Restore

The drop-ins, the mounts, the two users and their `sysusers.d` files were removed. No ACL
entry was left under `/home/P`, and no file under the three directories had an owner other
than `P`. Each unit, started as `P`, was `active` with 0 restarts after 20 s. The package
`acl` stayed installed.

## Test run: the peer of a connection, read by an unprivileged confined service (2026-12-10)

The same virtual machine. The listener was a transient unit:

    systemd-run --unit peer-trial -p User=nobby-telemetry -p RuntimeDirectory=peer-trial \
      -p RuntimeDirectoryMode=0755 -p ProtectSystem=strict -p NoNewPrivileges=yes \
      -p CapabilityBoundingSet= -p "RestrictAddressFamilies=AF_INET AF_UNIX AF_NETLINK" \
      python3 -u peer.py

It listened on `127.0.0.1:4399` and on `/run/peer-trial/sock`, mode 0666, as UID 107.

- For a TCP connection it sent one `SOCK_DIAG_BY_FAMILY` request with `NLM_F_DUMP` for every
  TCP socket, took the entry with the peer's address and port, and read `idiag_uid` and the
  attribute `INET_DIAG_CGROUP_ID`. It found the cgroup path by comparing that number with
  `st_ino` of each directory under `/sys/fs/cgroup`.
- For a Unix domain socket it read `SO_PEERCRED`, `SO_PEERPIDFD` and `/proc/PID/cgroup`.

Each client opened one connection of each kind. The first four were transient units started
with `systemd-run --wait --collect`; the first three ran the client in `libexec/sandbox --ro
/run/peer-trial`.

| Client | TCP: UID, cgroup | Unix domain socket: UID, cgroup | `SO_PEERPIDFD` |
|---|---|---|---|
| `agent-peera.service`, `User=P` | 1000, `/system.slice/agent-peera.service` | 1000, `0::/system.slice/agent-peera.service` | Returned a descriptor |
| `agent-peerb.service`, `User=P` | 1000, `/system.slice/agent-peerb.service` | 1000, `0::/system.slice/agent-peerb.service` | Returned a descriptor |
| `agent-peerc.service`, `User=Q` | 1001, `/system.slice/agent-peerc.service` | 1001, `0::/system.slice/agent-peerc.service` | Returned a descriptor |
| `agent-peerd.service`, `User=P`, `Delegate=yes`, `DelegateSubgroup=main`, no sandbox | 1000, `/system.slice/agent-peerd.service/main` | 1000, `0::/system.slice/agent-peerd.service/main` | Returned a descriptor |
| `P`, from an ssh session, in no unit of its own | 1000, `/user.slice/user-1000.slice/session-180.scope` | 1000, `0::/user.slice/user-1000.slice/session-180.scope` | Returned a descriptor |

The command of `agent-peerd.service` created a second child cgroup, `other`, and wrote its
own PID into it before it started the client. The listener reported `main` for the client,
so that move did not take effect. Why was not examined.

## Test run: the invocation ID from a unit's cgroup (2026-12-11)

One physical machine, Ubuntu 26.04.1, systemd 259.9, as a login user with no privilege, not
in a confined unit. For `cron.service`:

| Source | Value |
|---|---|
| `systemctl show -p InvocationID --value cron.service` | `821464a4774a4a6b9ded782359920c60` |
| `readlink /run/systemd/units/invocation:cron.service` | `821464a4774a4a6b9ded782359920c60` |
| `os.getxattr('/sys/fs/cgroup/system.slice/cron.service', 'user.invocation_id')` | `821464a4774a4a6b9ded782359920c60` |

`/run/systemd/units` had 140 entries, all named `invocation:UNIT`.

## Not tested

- A turn, a model call or a tool call of either agent under the ID-mapped mount. Each was
  started, ran 35 s and was stopped.
- The Hermes Agent plugin, the key proxy, an egress allowlist, `nobby exec` and `nobby run`
  for an agent with a user of its own.
- An agent that updates its own code, and a person running the agent's own command line
  while the unit runs.
- An ID-mapped mount on a filesystem other than ext4, and one created inside a unit's mount
  namespace.
- A user supplied by authd.
- The lookup for a client on `::1`, for a client that has closed, and on a host with
  thousands of sockets; an exact `sock_diag` request in place of the dump.
- A socket created in one unit and used from another.
- `user.invocation_id` read from a unit with `ProtectControlGroups=yes`.
- Ubuntu 26.10, systemd 261; arm64.

## Test run: `nobby_harness/peer.py` on Ubuntu 26.04 and Ubuntu 26.10 (2026-12-11)

Implementation step 1 of `design/agent-identity.md`. Two virtual machines, amd64, every
command run as root:

| | Ubuntu 26.04.1 | Ubuntu 26.10 |
|---|---|---|
| systemd | 259.9 | 261.3 |
| Kernel | 7.0.0-48 | 7.3.0-11 |
| Python | 3.14.4 | 3.14.8 |
| Harness | A test build of 0.8.3, installed | Not installed. `libexec/sandbox` copied from the source, `bubblewrap` installed from the archive |
| User of the listener | `nobby-telemetry` | `nobody` |

The listener was a transient unit that called `peer.of()` for each accepted connection and
printed the result:

    systemd-run --unit peer-trial -p User=USER -p RuntimeDirectory=peer-trial \
      -p RuntimeDirectoryMode=0755 -p ProtectSystem=strict -p ProtectControlGroups=yes \
      -p ProtectHome=yes -p PrivateTmp=yes -p NoNewPrivileges=yes -p CapabilityBoundingSet= \
      -p "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK" python3 -u listen.py

It listened on `127.0.0.1:4399`, `[::1]:4399` and `/run/peer-trial/sock`. Each client was a
transient unit named `agent-*.service`, started with `systemd-run --wait --collect`.

`tests/test_peer.py` passed on Ubuntu 26.10 as `P` and as root (23 tests), and on a physical
machine with Ubuntu 26.04.1 as a login user.

### The peer of a client in `libexec/sandbox`

The client ran in `libexec/sandbox --ro /run/peer-trial`, opened one connection of each kind
and printed its `$INVOCATION_ID`. The results were the same on both releases.

| Client unit | Connection | `unit` | `agent` | `uid` | `cgroup` | `invocation_id` |
|---|---|---|---|---|---|---|
| `agent-peera.service`, `User=P` | `127.0.0.1`, `::1`, Unix domain socket | `agent-peera.service` | `peera` | 1000 | `/system.slice/agent-peera.service` | Equal to the client's `$INVOCATION_ID` |
| `agent-peerc.service`, `User=daemon` | The same three | `agent-peerc.service` | `peerc` | 1 | `/system.slice/agent-peerc.service` | Equal to the client's `$INVOCATION_ID` |

Inside the sandbox the client read `0::/` from `/proc/self/cgroup`: it is in a cgroup
namespace of its own. The listener's result is not affected.

### A socket created in one unit and used from another

`agent-passa.service` (`User=P`) opened a TCP connection and a Unix domain socket connection
to the listener, sent nothing, and passed both sockets with `SCM_RIGHTS` to a process of
`agent-passb.service` (`User=daemon`), which wrote one byte on each. The listener called
`peer.of()` when it accepted each connection and again when the byte arrived.

| Lookup | TCP | Unix domain socket |
|---|---|---|
| At accept | `agent-passa.service` | `agent-passa.service` |
| When the byte from `agent-passb.service` arrived | `agent-passa.service` | `agent-passa.service` |

The same on both releases. A connection is attributed to the unit that created the socket,
whichever process then uses it.

### A client that has exited before the lookup

`agent-peerx.service` connected to a second port and exited. Its unit was `inactive` and its
cgroup directory removed. The listener called `peer.of()` 1 s after accept. On both
releases: `Unknown: the peer's socket was not found, or the kernel reported no cgroup for
it`.

On the physical machine, a client in the test's own process that closed its socket and did
not exit was still found, with its own cgroup, immediately after the close.

### The cost of one lookup with 5,000 other loopback TCP connections open

Run in a transient unit as the listener's user, with `ProtectControlGroups=yes` and an empty
`CapabilityBoundingSet=`. Milliseconds, median and maximum.

| Measurement | Ubuntu 26.04.1 | Ubuntu 26.10 |
|---|---|---|
| TCP sockets in a dump; cgroup directories | 10,017; 69 | 10,014; 55 |
| The exact `sock_diag` request `peer.of()` sends, 200 lookups | 0.004, 0.034 | 0.005, 0.033 |
| A dump of every TCP socket, 20 lookups | 6.790, 8.740 | 4.845, 7.799 |
| The cgroup path from its inode number, nothing remembered, 20 lookups | 0.034, 0.164 | 0.033, 0.150 |
| The same, remembered, 200 lookups | 0.001, 0.004 | 0.001, 0.021 |
| `peer.of()` whole, 200 lookups | 0.010, 0.129 | 0.010, 0.128 |

The exact request returned `INET_DIAG_CGROUP_ID` to an unprivileged caller on both releases.
`peer.of()` did not fall back to the dump in any run.

### A unit with `Delegate=yes` whose process moves between child cgroups

`agent-peerd.service`, `User=P`, `Delegate=yes`, no sandbox. A Python process created the
cgroups `a` and `b` under the unit's cgroup, wrote its PID to `a/cgroup.procs`, connected,
wrote its PID to `b/cgroup.procs`, and connected again.

| Client in | `unit` | `cgroup`, TCP and Unix domain socket |
|---|---|---|
| `/system.slice/agent-peerd.service/a` | `agent-peerd.service` | `/system.slice/agent-peerd.service/a` |
| `/system.slice/agent-peerd.service/b` | `agent-peerd.service` | `/system.slice/agent-peerd.service/b` |

The same on both releases, with the unit's invocation ID in each result. The same steps
written for `/bin/sh` failed on both releases at `echo $$ > a/cgroup.procs` with `echo: I/O
error`, and that client never connected. Why was not examined. It is the step that did not
take effect in the run of 2026-12-10.

### `nobby run` and `nobby exec`, Ubuntu 26.04.1 only

The client opened one TCP connection to `127.0.0.1:4399`.

| Command | `unit` | `agent` | `uid` | `cgroup` |
|---|---|---|---|---|
| `nobby run peert -- python3 -c CLIENT`, for an agent made by `nobby new peert --no-run` | `run-p2008-i8673.service` | None | 103 | `/system.slice/run-p2008-i8673.service` |
| `nobby exec hermes -- python3 -c CLIENT`, with `agent-hermes.service` active | None | None | 1000 | `/user.slice/user-1000.slice/session-7.scope`, the cgroup of the shell that ran the command |

Neither is identified as its agent.

### Not tested in this run

- `nobby run` and `nobby exec` on Ubuntu 26.10: the harness is not installed there.
- A client on an address of `127.0.0.0/8` other than `127.0.0.1`.
- An `AF_INET6` listener that accepts an IPv4 connection.
- A kernel without `SO_PEERPIDFD`.
- arm64.

## Test run: `nobby run` and `nobby exec` identified as the agent (2026-12-11)

A test build of the working tree, `0.8.4-0ppa1~test202612110309`, installed with `apt-get
install` in both virtual machines: an upgrade from the 0.8.3 test build on Ubuntu 26.04.1
(systemd 259.9), a first install on Ubuntu 26.10 (systemd 261.3). No unit failed after
either install.

A listener run by root in its own unit accepted on `127.0.0.1:47046`, called `peer.of()`
for each connection and recorded the result. The agent `s1b` was made by `nobby new s1b`;
its `agent.py` opened one connection and sent one `nobby_harness.otel` step. A second client,
given to `python3 -c`, opened one connection. P is the login that ran `sudo`.

The results were the same on both releases, apart from the IDs and the UID of `nobby-agents`.

| # | Command | `unit` from `peer.of()` | `agent` | Spans stored by the telemetry proxy |
|---|---|---|---|---|
| 1 | `sudo nobby run s1b` | `agent-s1b.run-ID.service` | `s1b` | `invoke_agent s1b`, `nobby.source=harness`, `nobby.unit=agent-s1b.service`, `nobby.run.trigger=manual`; and the step, with the run span as its parent |
| 2 | `sudo nobby run s1b -- python3 -c CLIENT` | `agent-s1b.cmd-ID.service` | `s1b` | None. `NOBBY_RUN_SPAN` was `0` in the command |
| 3 | `systemctl start agent-s1b.service`, directly after 2 | `agent-s1b.service` | `s1b` | `invoke_agent s1b` with no `nobby.run.trigger`; and the step, with the run span as its parent |
| 4 | `sudo nobby exec s1b -- python3 -c CLIENT`, with the unit running | `agent-s1b.service` | `s1b` | Not applicable |
| 6 | `nobby exec s1b -- python3 -c CLIENT` as `nobby-agents`, without root | None | None | Not applicable |

After run 3 no unit was failed and no transient unit or `nobby-run-span-*` instance was
loaded.

Run 4, with `sudo nobby network limit s1b` and no host on the allowlist
(`IPAddressDeny=0.0.0.0/0 ::/0`):

- A TCP connection to `1.1.1.1:443` succeeded from a root shell, and timed out after 5
  seconds from `sudo nobby exec s1b`.
- `sudo nobby exec s1b -- sleep 471` was in the cgroup `/system.slice/agent-s1b.service`.
  After `systemctl stop agent-s1b.service` no such process remained.
- The journal had one entry for each of the three uses, with `SYSLOG_IDENTIFIER=nobby`:
  `NOBBY_EXEC_AGENT=s1b`, `NOBBY_EXEC_LOGIN` the login, `NOBBY_EXEC_PROGRAM` `python3` or
  `sleep`, and no argument in any field.

Run 5, Ubuntu 26.04.1 only, in the OpenClaw gateway adopted in place, whose unit has
`Delegate=yes` and the child cgroups `gateway`, `agent-exec` and `agent-exec/unscoped`:

- `sudo nobby exec openclaw -- python3 -c CLIENT`: `unit=agent-openclaw.service`,
  `agent=openclaw`, exit status 0.
- `sudo nobby exec openclaw -- sleep 472` was in
  `/system.slice/agent-openclaw.service/gateway`, the cgroup of the agent's process. The
  unit stayed `active` with 0 restarts. After `systemctl stop` no such process remained.

`tests/` passed on the host, 33 files, before the build.

### Not tested in this run

- Run 5 on Ubuntu 26.10: no agent with `Delegate=yes` is installed there.
- `packaging/release.sh`. Its as-root checks run `nobby run` and read the run span, which
  runs 1 and 3 cover; none runs `nobby exec`.
- A run started by a timer. Run 3 was started by `systemctl start`.
- `MemoryMax=` reached by a command of `nobby exec`. Only its cgroup was read.
- `nobby exec` in an agent whose process is in a cgroup with child cgroups and enabled
  controllers, where the kernel refuses the write.
- A command of `nobby exec` calling the key proxy, the egress proxy or a shared service:
  none looks up the peer yet.
- A Hermes Agent or OpenClaw command that installs a plugin through `nobby exec` with an
  egress allowlist.

## Test run: the ID-mapped mount made by a mount unit, across a reboot (2026-12-11)

Both virtual machines: Ubuntu 26.04.1 (systemd 259.9, kernel 7.0.0-48) and Ubuntu 26.10
(systemd 261.3, kernel 7.3.0-11). The results were the same on both. `P` is the person, UID
1000, with a home directory on ext4. `D` is `/home/P/idt`, mode 700, with one file of mode
600. The agent's user was a system user made for the run. The harness wrote none of these
files; each was written by hand.

### `BindPaths=` has no ID-mapping option

`systemd.exec(5)` gives `BindPaths=` the options `rbind` and `norbind`. `systemd-run -p
BindPaths=SRC:DST:OPTION` with `idmap`, `rbind,idmap` and `idmap=1000:65534` was refused
each time with `Unknown options`. The systemd source was not read.

### The mount unit

    [Mount]
    What=D
    Where=/run/nobby-idt/idmap/idt-d
    Type=none
    Options=bind,X-mount.idmap=u:1000:A:1 g:1000:G:1

and an agent unit, enabled for boot, with:

    RequiresMountsFor=/run/nobby-idt/idmap/idt-d
    User=nobby-agent-idt
    Group=nobby-agent-idt
    TemporaryFileSystem=/home/P:mode=0755
    BindPaths=/run/nobby-idt/idmap/idt-d:D

| Run | Mount unit and parent directory | At boot | Parent mode after boot |
|---|---|---|---|
| 1 | `After=systemd-tmpfiles-setup.service`; a `tmpfiles.d` entry for the parent at 0700 | The mount job was deleted: `local-fs.target: Found ordering cycle`. The agent did not run. `systemctl is-system-running`: `degraded` | 700 |
| 2 | Default dependencies; `DirectoryMode=0700`; `AssertPathIsDirectory=D`; no `tmpfiles.d` entry | Mounted about 5 s after boot, the agent's unit started about 7 s after boot and succeeded; `running`, no failed unit | 755 |
| 3 | As run 2, with the `tmpfiles.d` entry of run 1 | As run 2 | 700 |

In runs 2 and 3:

- systemd started the mount unit for the agent's unit. `RequiresMountsFor=` gave the agent's
  unit `Requires=` and `After=` on it.
- The agent's command ran as `nobby-agent-idt`, saw `D` and its file as its own, read the
  file, created a file and changed the owner of a file to itself.
- On disk, read by root, every file under `D` was owned by `P`, with the modes the agent
  gave: the created file 640.
- `findmnt` on the host showed the mount with the option `idmapped`.
- `P` was refused at the mount point. With the parent at 755 (run 2) the agent's user,
  outside the unit, listed the mount; with the parent at 700 (run 3) it was refused. The
  agent's user outside the unit was refused at `D` in every run.
- `systemctl stop` of the mount unit stopped an agent unit that was running.

### The source directory missing

With the mount unit stopped and `D` renamed, the agent's unit was started.

| Mount unit | Result |
|---|---|
| Without `AssertPathIsDirectory=D` (run 1) | The mount unit became `active`: systemd created `D`, empty and owned by root. The agent's command ran |
| With it (runs 2 and 3) | `Starting requested but asserts failed`. The agent's start failed with result `dependency`, exit status 1 of `systemctl start`. The agent's command did not run |

### Not tested in this run

- A home directory on its own filesystem, on a network filesystem, or supplied by authd.
- A filesystem without ID-mapped mount support.
- Hermes Agent and OpenClaw through a mount unit.
- The path `/run/nobby-agents-harness/idmap` and a `tmpfiles.d` entry of the package. The
  runs used `/run/nobby-idt/idmap` and a file in `/etc/tmpfiles.d`.
- The run span that systemd triggered for the start that failed on its dependency.
- More than one directory for one agent.

## Test run: shared services identify the caller by its unit (2026-12-11)

Implementation step 2 of `design/agent-identity.md`. Both virtual machines: Ubuntu 26.04.1
(systemd 259.9) and Ubuntu 26.10 (systemd 261.3). Each had the test build of the earlier run
installed, whose shared-service code and `postinst` are those of 0.8.3: the group
`nobby-callers` existed with the member `nobby-agents`.

The service was `examples/echo-service`, set up with `nobby services add echo` and run by
`nobby-service@echo.service`. Its `echo` operation returns the agent's name the service
received. Five agent units were written by hand, each with `libexec/sandbox` and one
`--ro-try` grant: `sa`, `sb` and the long-running `sl` as `nobby-agents`, each granting its own
socket directory; `su` as another system user, granting its own; `sx` as `nobby-agents`,
granting the service's whole directory and calling on the socket of `sa`. The owner's file
listed `sa sb sl su`.

### Through the upgrade

The same questions were asked at five points. The results were the same on both releases
except where the table says so.

| Caller | 1. Before the upgrade | 2. Package upgraded, service not restarted | 3. Service restarted, `tmpfiles.d` line of 0.8.3 | 4. `nobby services add echo` run again | 5. Group removed, service restarted |
|---|---|---|---|---|---|
| `agent-sa.service` | `sa` | `sa` | `sa` | `sa` | `sa` |
| `agent-sb.service` | `sb` | `sb` | `sb` | `sb` | `sb` |
| `agent-su.service`, another user | Unit failed | Unit failed | Unit failed | `su` | `su` |
| `agent-sx.service` on the socket of `sa` | `sa` | `sa` | `denied` | `denied` | `denied` |
| `nobby-agents` in a root shell, socket of `sa` | `sa` | `sa` | `denied` | `denied` | `denied` |
| root in a root shell, socket of `sa` | `sa` | `sa` | `denied` | `denied` | `denied` |
| `sudo nobby run sa` | `sa` | `sa` | `sa` | `sa` | `sa` |
| `sudo nobby run sa -- python3 call.py` | `sa` | `sa` | `sa` | `sa` | `sa` |
| `sudo nobby exec sl -- python3 call.py` | `unavailable` | `unavailable` | `sl` | `sl` | `sl` |
| `nobby exec sl -- python3 call.py` as `nobby-agents` | `sl` | `sl` | `denied` | `denied` | `denied` |

- Columns 1 and 2 are the defect of 0.8.3: a process that reaches an agent's socket is that
  agent. The package upgrade restarted no service, and the installed agents were answered
  before and after it.
- From column 3 the service's journal had one line for each refusal, such as `service echo:
  agent-sx.service on the socket of sa: denied` and `service echo: a process in no unit on the
  socket of sa: denied`.
- `agent-su.service` failed in columns 1 to 3 with `bwrap: Can't find source path
  /run/nobby-agents-harness/services/echo/su: Permission denied`: the service's directory was
  mode 2750 for the group, and `--ro-try` binds nothing only for a path that does not exist.
  After `nobby services add echo` wrote the line `0755 nobby-svc-echo nobby-svc-echo`, the
  unit ran and was answered, with no restart of the service.
- In column 3 the directory of `sa` was mode 755 and its socket 666.
- `nobby check` reported one thing about shared services after column 3: the unit of `sx`
  grants the whole directory. It accepted the `tmpfiles.d` line of 0.8.3.
- In column 5, on Ubuntu 26.10 only, the two root-shell callers and `agent-sx.service` were
  answered `unavailable` in place of `denied` in one round. The service answers a refusal and
  closes without reading; a client that had not yet written its request then failed to write
  it, and `service.call()` reported that as `unavailable`. `service.call()` was changed to
  read the reply in that case.

### With the change to `service.call()`, on a machine with no group

A second test build with that change was installed in both virtual machines, which then had
no group `nobby-callers`, and the service and the agents were set up again with it. The
questions were asked three times.

- Every answer was that of column 5 above, with `denied` in every round, on both releases.
- 40 calls in a row by root in a root shell on the socket of `sa`: 40 `denied`, on both.
- `nobby services add echo` needed no group and wrote the line `0755 nobby-svc-echo
  nobby-svc-echo`. The directories were mode 755 and the sockets 666.

`tests/` passed on the host, 33 files, with the final tree.

### Not tested in this run

- A package upgrade from the released 0.8.3. The build upgraded from has the shared-service
  code and `postinst` of 0.8.3, and other code of 0.8.4.
- A fresh install of the package on a machine that never had the harness. The group was
  removed by hand.
- A reboot with the new `tmpfiles.d` line.
- A shared service that holds a real secret or performs an action, and a service written
  without `nobby_harness.service`.
- An agent of a kind the harness adopts (Hermes Agent, OpenClaw) calling a shared service.
- Many refused connections at once, and their cost to the service.

## Test run: a new agent with a Unix user of its own (2026-12-11)

The first part of implementation step 3 of `design/agent-identity.md`. Both virtual machines:
Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3). The results were the same on
both, except that the first has a model service, which the new agent called, and three
agents adopted earlier.

Before the test build was installed, each machine was put in the state release 0.8.3 leaves:
`/var/lib/nobby-agents` at mode 0750, and two agents, `old1` and `old2`, with `User=nobby-agents`,
no `StateDirectoryMode=` line, state directories of mode 0755 and settings directories
`root:root` 0755. The package was then upgraded with `apt-get install`.

### The state directory of an agent of release 0.8.3

A first build wrote `StateDirectoryMode=0700` into the unit of a new agent only. With it:

- `nobby new` set the state directories of `old1` and `old2` to 0750, then the state root to
  0751, as the note then specified.
- After the next start of `agent-old1.service`, and after `sudo nobby run old1`, its state
  directory was 0755 again: systemd sets the mode of a `StateDirectory=` at every start.
  The user of another agent, outside its sandbox, then listed that directory.
- With `StateDirectoryMode=0750` in a drop-in for every agent unit, systemd reported 0750 for
  a unit without the line and for a unit whose file had 0700, and both directories were 0750
  after a start and after `sudo nobby run`. The agent of 0.8.3 read and wrote its state.

The second build has that drop-in in the package and no such line in a unit
(`design/agent-identity.md`, decision 25). Everything below is from the second build.

### After the upgrade, before any new agent

- The state root was still `nobby-agents:nobby-agents` 0750.
- systemd reported `StateDirectoryMode=0750` for `agent-old1.service`. After `sudo nobby run
  old1`, which exited 0, its state directory was 0750. That of `old2`, not started since, was
  0755.

### `sudo nobby new s3a`

- It printed the user, `nobby-agent-s3a    created for it; no other agent runs as it`, and that
  `/var/lib/nobby-agents` is now mode 0751 after 2 entries in it lost all access for other
  users. It ran the agent once: exit status 0.
- `getent passwd`: `nobby-agent-s3a`, home `/var/lib/nobby-agents/s3a`, shell
  `/usr/sbin/nologin`. `/etc/sysusers.d/nobby-agent-s3a.conf`, mode 644, has the one line `u
  nobby-agent-s3a - "Agent s3a" /var/lib/nobby-agents/s3a /usr/sbin/nologin`.
- The unit has `User=nobby-agent-s3a` and `Group=nobby-agent-s3a`.

| Path | Owner, group, mode |
|---|---|
| `/var/lib/nobby-agents` | `nobby-agents`, `nobby-agents`, 751 |
| `/var/lib/nobby-agents/old1`, `old2`, `harness` | `nobby-agents`, `nobby-agents`, 750 |
| `/var/lib/nobby-agents/s3a` | `nobby-agent-s3a`, `nobby-agent-s3a`, 750 |
| `/etc/nobby-agents/s3a` | `root`, `nobby-agent-s3a`, 750 |
| `/etc/nobby-agents/old1` | `root`, `root`, 755, unchanged |

- `sudo nobby run s3a` and `systemctl start agent-s3a.service` exited 0. The telemetry proxy
  stored the run span, `invoke_agent s3a` with `nobby.source=harness`, and the agent's own
  spans with the agent `s3a`.
- `sudo nobby run old1` exited 0 after the state root changed, and its state directory was
  750.

### What each user reaches outside the sandbox

A second new agent, `s3b`, was kept running. `P` is the login with UID 1000.

| Who | What | Result |
|---|---|---|
| `nobby-agent-s3a` | Lists `/var/lib/nobby-agents` | Permission denied |
| `nobby-agent-s3a` | Its own state directory and its own settings directory | Reached |
| `nobby-agent-s3a` | Reads a file in the state directory of `s3b` | Permission denied |
| `nobby-agent-s3a` | Lists the settings directory of `s3b` | Permission denied |
| `nobby-agent-s3a` | Lists the state directory of `old1` | Permission denied |
| `P` | Lists the state directory of `old1` | Permission denied |
| `nobby-agent-s3a` | `kill -0` on the main process of `s3b` | Operation not permitted |
| `nobby-agents` | Reads a file in the state directory of `s3b` | Permission denied |
| `nobby-agents`, the user of `old1` | The state directory of `old2` | Reached: agents of one user are not separated |
| Inside the sandbox of `s3a` | The state directory of `s3b` | No such file or directory |
| `sudo nobby exec s3b -- id -un` | | `nobby-agent-s3b` |
| `nobby exec s3b -- id -un` as `nobby-agent-s3b`, without root | | `nobby-agent-s3b` |
| `nobby exec s3b -- id -un` as `nobby-agent-s3a` | | Refused: only root and the user the agent runs as |

### Harness services for an agent with a user of its own

| Service | Run | Result |
|---|---|---|
| Egress allowlist | `sudo nobby network limit s3a`, no host listed; a TCP connection to `1.1.1.1:443` from `sudo nobby run s3a` | Timed out. After `sudo nobby network open s3a`: reached |
| Shared service | The example echo service, set up with this build; `s3a` and `old1` listed, each unit granting its own socket directory | `answered as s3a`; `answered as old1` |
| Approvals | `sudo nobby approvals on s3a` | `requests/` is `nobby-agent-s3a:nobby-approvers` 2750; `decisions/` `root:nobby-approvers` 2775. `s3a` created a file in its `requests/` from its sandbox |
| Approvals | `sudo nobby approvals on old1` | `requests/` is `nobby-agents:nobby-approvers` 2750, which `nobby-agent-s3a` could not list |
| Model service, Ubuntu 26.04.1 only | The agent's own code, `model.ask()`, with the key from `LoadCredential=` | `the model answered: ready` |

### Names and `--user`

- `sudo nobby new` with a name of 20 characters: exit status 1, with the reason and `Nothing
  was changed.` No unit and no user were made.
- A name of 19 characters: exit status 0, and the user of 31 characters exists.
- `--user s3shared`, a system user made for the run, with a name of 38 characters: accepted.
  The command printed `s3shared    yours; the harness does not alter it`. No file was written
  in `/etc/sysusers.d` for it, and its `getent passwd` line was unchanged.
- A second agent with `--user s3shared`: before `Created the agent`, the command printed that
  the user also runs the first, and that the kernel does not separate them.
- `--user no-such-user`: exit status 1, `there is no user "no-such-user" on this machine.
  Nothing was changed.`

### `nobby user list` and `nobby check`

- `nobby user list` printed one line for each user with its UID, `the harness`, `the package`
  or `the owner`, and its agents, and one sentence below the table for each user with more
  than one agent.
- `nobby check`: exit status 0, no line `WRONG`. No unit was failed.

`tests/` passed on the host, 34 files, with the final tree.

### Not tested in this run

- A package upgrade from the released 0.8.3. The machines were put in its state by hand: the
  mode of the state root, and units without a `StateDirectoryMode=` line.
- A fresh install, where `postinst` creates the state root at 0751.
- The key proxy with an agent that has a user of its own.
- A user supplied by a directory service (authd, SSSD) with `--user`.
- A reboot: `systemd-sysusers` at boot with the harness's files, and the agents' timers.
- The Hermes Agent telemetry plugin and `nobby keys grant` for an agent with a user of its
  own.
- An agent whose owner relies on a state directory of mode 0755, which decision 25 changes
  at the next start.
- `nobby remove`: in this build it removed neither the user nor its file in
  `/etc/sysusers.d`. The runs removed both by hand. The next run covers it.

## Test run: `nobby adopt --copy` and `nobby remove --purge` (2026-12-11)

The second part of implementation step 3 of `design/agent-identity.md`. Both virtual
machines: Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), with the state root
at 0751 from the run above. The results were the same on both. The commands were run through
`sudo` by a login `P`; the adopted program printed its UID, wrote one file in its state
directory and one file in each directory given as an argument.

### Refused before anything is written

- A NAME of 20 characters with `--copy`: refused with the length and the limit, exit 1.
- `--copy --user` with a user that does not exist: refused, exit 1.
- `--in-place --user`: refused, exit 1.
- With Enter at every prompt, `Write it? [y/N]` took no: no user, no file in
  `/etc/sysusers.d`.
- After the three refusals: no unit, no copy, no file in `/etc/sysusers.d`.

### `sudo nobby adopt s3b --copy`

- It printed `runs as   nobby-agent-s3b    a user of its own, created for it`.
- `/etc/sysusers.d/nobby-agent-s3b.conf` has the user's one line; the unit has
  `User=nobby-agent-s3b` and `Group=nobby-agent-s3b`.
- `/etc/nobby-agents/s3b`: `root:nobby-agent-s3b` 750. The copy,
  `/usr/local/share/nobby-agents/s3b`: `P:nobby-agent-s3b` 750, its file 640.
- `sudo nobby run s3b`: exit 0. The program ran with the user's UID and GID, read its copy
  and wrote its state directory, which is `nobby-agent-s3b:nobby-agent-s3b` 750.
- Outside the sandbox, `nobby-agents` could not read the copy, list the settings directory
  or list the state directory. `P`, who owns the copy, read it.

### `--user` and a shared user

- `sudo nobby adopt s3c --copy --user U --rw DIR`, with `U` a system user made with `useradd`
  and `DIR` owned by `U`: `User=U`, `Group=U`, no file in `/etc/sysusers.d`, settings
  directory `root:U` 750. The run wrote its file in `DIR`.
- `sudo nobby new s3d --user nobby-agent-s3b` printed that the user also runs `s3b`. `nobby
  user list` showed `nobby-agent-s3b`, created by the harness, with both agents.

### A UID is given to the next user: the finding that changed decision 17

The first two test builds deleted the agent's user at `nobby remove --purge`, as decision 17
then said. In those runs `systemd-sysusers` gave every user the same UID: each was created
after the one before it was deleted. The file an agent wrote in its `--rw` directory kept that
UID as owner after the agent's user was deleted, and the users of the two agents created next
had that UID. Decision 17 was amended: the harness never deletes a user. The results below
are from the third build, which has no code that deletes one.

### `sudo nobby remove`, with `--purge`

| Case | Result |
|---|---|
| `s3b`, while the unit of `s3d` names its user | Unit, copy, settings and state removed. The user and its file kept; the command printed that it leaves the user and why |
| `s3d`, the last agent of `nobby-agent-s3b` | The same. The user kept |
| `s3c`, whose user the owner made | Nothing printed about the user. Its file in `DIR` is still its own |
| `s3f`, with approvals on and a file in a directory granted with `--rw` | The user kept, with its UID. The approval requests directory and the file kept their owner |
| `s3g`, long-running and active | Stopped and removed. The user kept. No process of it was left |

### After the removals

- `sudo nobby new s3x` got a UID no other user had. As that user, writing the file `s3f`
  left was refused.
- `sudo nobby new s3f` got the user `nobby-agent-s3f` again, with the UID it had before.
  `sudo nobby run s3f` exited 0, and systemd created its state directory,
  `nobby-agent-s3f:nobby-agent-s3f` 750.
- `nobby user list` showed `nobby-agent-s3b` and `nobby-agent-s3g` with `-` for their agents,
  and the sentence that no agent runs as them.

### Package purge

Not run: it deletes the secrets and the records of the machine's other agents. The lines
that `postrm` runs at purge for `/etc/sysusers.d` were run alone, from the installed
`postrm`: the file the harness wrote for `s3h` was removed, a file `nobby-agent-other.conf`
with another first line was kept, and no user was deleted. After `remove s3h`, `nobby user
list` did not show `nobby-agent-s3h`, since its record was gone; the user was still there.

### `nobby check`

- With the first build, `nobby check` exited 1 after `remove s3f --purge`: it compared the
  owner of the retained requests directory with the user of an agent that has no unit. The
  owner is now compared only for an agent that has a unit.
- In the third run `nobby check` exited 1 with two lines for `s3f`: the new agent of that name
  has the requests directory of the removed one and a unit without the two approval grants.
  `sudo nobby approvals on s3f` adds them. This is the behavior of release 0.8.3 for a name
  used again and was not changed.
- No agent unit was left failed. On Ubuntu 26.10 `upki-fetch.service`, a unit of the
  distribution, was listed as failed.

The users the runs created were deleted by hand afterwards, with `userdel`, and their files
in `/etc/sysusers.d` removed.

`tests/` passed on the host, 34 files, with the final tree.

### Not tested in this run

- Package purge as a whole, and a package upgrade from the released 0.8.3.
- `nobby adopt --copy` with a model service, with `--keys` or with `--kind hermes`, for an
  agent with a user of its own.
- A machine with many users of removed agents, and the system UID range used up.
- A user supplied by a directory service with `--user`.
- A reboot between `adopt` and `remove`.

## Test run: the user named `_nobby-agent-NAME` (2026-12-11)

The name of an agent's user got a leading underscore (`design/agent-identity.md`, decision 3).
The runs above this one used `nobby-agent-NAME`. Both virtual machines: Ubuntu 26.04.1
(systemd 259.9) and Ubuntu 26.10 (systemd 261.3). The results were the same on both.

- `sudo nobby new NAME` with a NAME of 19 characters: refused with the length, 32, and the
  limit, exit 1. `nobby adopt --copy` with a NAME of 20: refused, exit 1.
- With a NAME of 18 characters: `systemd-sysusers` created the user, 31 characters. The unit
  started with `User=` and `Group=` set to it, and `sudo nobby run` exited 0. The state
  directory was the user's, mode 750; the settings directory `root` and the user's group,
  mode 750.
- Every check of the run before this one was repeated with the new name and gave the same
  result: `adopt --copy`, `--user`, a shared user, the five removals, a new agent of the name
  of a removed one, `nobby user list`, and the `postrm` lines for
  `/etc/sysusers.d/_nobby-agent-*.conf`.
- `nobby check`: the two lines for `s3f` described above, and no other.

`tests/` passed on the host, 34 files, with the final tree.

### Not tested in this run

- An agent with the new name and a shared service, the key proxy or the Hermes Agent
  telemetry plugin.
- A reboot with a `sysusers.d` file whose name starts with an underscore.

## Test run: `nobby user set` and the users section of `nobby check` (2026-12-11)

The third part of implementation step 3 of `design/agent-identity.md`. Both virtual machines:
Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3). The results were the same on
both, except that the first has three agents adopted earlier, which `nobby check` and `nobby
user list` also printed.

Each machine was first put in the state release 0.8.3 leaves:

- `/var/lib/nobby-agents` at mode 0750.
- `old1` and `old3`, scheduled agents with `User=nobby-agents` and settings directories
  `root:root` 0755. The program of each wrote three files in its state directory, modes 0644,
  0600 and 0640, two of them in nested directories, and called the shared service.
- `old2`, a long-running agent from `adopt --copy`, running as `nobby-agents`, its copy in
  the group `nobby-agents`.
- The example shared service, running, with the `tmpfiles.d` line of 0.8.3 (socket directory
  `nobby-svc-echo:nobby-callers` 2750), serving `old1`. Approvals on for `old1`.

### `nobby check` before any change

The users section printed one `note` line for `nobby-agents` with its three agents and the
command `sudo nobby user set AGENT`, and `nothing wrong found`.

### Refused, with nothing changed

- An agent that does not exist: exit 1.
- An agent adopted in place: exit 1, with the user it runs as.
- While `sudo nobby run old1 -- sleep` was running: exit 1, with the name of the transient
  unit.
- `n` at the prompt: exit 1, the unit unchanged, no user created.

### `sudo nobby user set old1 --yes`, a scheduled agent that was not running

- The unit has `User=_nobby-agent-old1` and `Group=_nobby-agent-old1`.
- `/var/lib/nobby-agents` became 0751. `/etc/nobby-agents/old1`: `root:_nobby-agent-old1` 750.
  The approval requests directory: `_nobby-agent-old1:nobby-approvers` 2750.
- The `tmpfiles.d` line of the shared service was replaced and its socket directory became
  `nobby-svc-echo:nobby-svc-echo` 755. The service was not restarted: 0 restarts and the same
  start time afterwards.
- After the command the state directory and its files were still owned by `nobby-agents`.
- `sudo systemctl start agent-old1.service`: exit 0. The program ran with the new UID, the
  shared service answered `old1`, and the state directory, both nested directories and all
  three files were owned by `_nobby-agent-old1`, with their modes unchanged.
  `sudo nobby run old1`: exit 0.

### `sudo nobby user set old2 --yes`, a long-running agent that was running

- The unit was stopped and started: `active` afterwards, a new main process, running as
  `_nobby-agent-old2`.
- The state directory was the new user's at once, since the unit started. The copy and its
  file kept their owner and got the group `_nobby-agent-old2`.

### A failure before the unit is changed

`/etc/nobby-agents/old3` was made immutable with `chattr +i`. `sudo nobby user set old3
--yes` printed the path and `Operation not permitted`, and exited 1. The unit still had
`User=nobby-agents`, the settings directory was `root:root` 755, and the agent started as
before. The user `_nobby-agent-old3` had been created and stayed.

### A shared service with the line of 0.8.3 and an agent with a user of its own

- `old4`, made by `nobby new` with a user of its own and granted the service, with the 0.8.3
  line put back by hand: the unit failed to start, `bwrap: Can't find source path ...:
  Permission denied`. `nobby check` printed a `WRONG` line that names the file, the group and
  the agents, with the command `sudo nobby services add echo`.
- `sudo nobby user set old4 --yes`, for the user the agent already had: it replaced the line
  and left the unit as it was. The agent then started and the service answered `old4`.

### `sudo nobby user set old1 --user nobby-agents --yes`

The unit had `User=nobby-agents` again. At the next start the program ran with that UID, the
service answered `old1`, and the state directory and its files were owned by `nobby-agents`.
The settings directory was `root:nobby-agents` 750 and the requests directory
`nobby-agents:nobby-approvers`.

### `nobby check` at the end

Exit 0. The users section printed a `note` line for each user with more than one agent, and
no `WRONG` line. No agent unit was left failed.

`tests/` passed on the host, 35 files, with the final tree.

### Not tested in this run

- A unit that does not start as its new user: no such unit was built. The tests cover the
  messages with a `systemctl` that fails.
- A machine with the released 0.8.3 installed and then upgraded. The state was made by hand.
- An agent with a timer that is active, a key proxy token, an egress allowlist with hosts on
  it, or the Hermes Agent telemetry plugin, through `nobby user set`.
- `--user` with a user from a directory service.
- A state directory with many files: how long systemd takes to change their owner at the
  start, against the unit's `TimeoutStartSec=`.
- A filesystem for the state directory other than ext4.

## Test run: what a mount unit accepts, before `nobby adopt` in place was written (2026-12-11)

Mount units and transient units written by hand, as root, with a person `P` (UID 1000, home
directory of mode 0750 on ext4) and a system user made for the run.

On both virtual machines, Ubuntu 26.04.1 (systemd 259.9, util-linux 2.41.3) and Ubuntu 26.10
(systemd 261.3, util-linux 2.42.2), with the same results:

- `Options=bind,nosuid,nodev,X-mount.idmap=...` was accepted; `findmnt` showed
  `nosuid,nodev,idmapped`. A file the agent's user made mode 4755 through the mount ran with
  the agent's UID inside the unit. On disk it was `P`'s, mode 4755, and ran as `P` for `P`.
- A file as `What=`: systemd made the mount point a regular file. Bound over the file, the
  agent's user read it and appended to it; on disk it stayed `P`'s, mode 600.
- A file in the directory owned by root, mode 644, appeared with UID and GID 65534.
- `systemd-run -p RequiresMountsFor=MOUNT` started a mount unit that was stopped.
- Under a parent of mode 0700, neither the agent's user nor `P` opened the mount outside the
  unit.

On Ubuntu 26.04.1 only:

- A directory of mode 700 owned by `P` in the group root, under `/srv`, `/opt` and
  `/var/tmp`, mapped with `g:GID_P:GID_AGENT:1`: the agent's user read a file in it, and
  creating a file or a directory in it failed with `Permission denied`. The same directory in
  `P`'s own group: the file was created.
- With `TemporaryFileSystem=` over a directory below a home directory of mode 0750, and not
  over the home directory, the agent's user could not reach the bound path.

## Test run: `nobby adopt` in place with ID-mapped mounts (2026-12-11)

The first part of implementation step 4 of `design/agent-identity.md`. Both virtual machines:
Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3). The results were the same on
both. The commands were run through `sudo` by `P`, whose home directory is mode 0750.

`P` owned a code directory, a state directory and a file, of modes 700, 700 and 600. The code
directory held three more files: one of `P` in the group `adm`, mode 660, and two of root,
modes 644 and 600.

### Refused

- `--rw` for a directory root owns: exit 1, no unit, no mount unit, no user.
- `--rw` for a directory on ramfs: systemd started the mount unit, and the mount had neither
  the mapping nor `nosuid,nodev`. `adopt` read the mount back, removed both mount units,
  wrote no unit and exited 1, naming `--copy` and `--user P`. The user it had created stayed.
  With the first test build, which did not read the mount back, the agent was adopted with
  an unmapped mount.

### `sudo nobby adopt s4a --code CODE --rw STATE --ro FILE`

- Before it wrote: the three paths with their owner and group, and for the code directory
  `3 entries there have another owner or group`, with the three files.
- Three mount units, each `active`, each with `bind,nosuid,nodev,X-mount.idmap=u:1000:A:1
  g:1000:G:1`; the one for the file with `AssertPathExists=`. `findmnt` showed `idmapped`
  for each.
- The user `_nobby-agent-s4a`, with `P`'s home directory in its `sysusers.d` line. The
  settings directory `root:_nobby-agent-s4a` 750.

### The agent's runs

- `sudo nobby run s4a`: exit 0. The program ran with the agent's UID and `HOME` set to `P`'s
  home directory, saw its code as its own, wrote the state directory and read the file. `HOME`
  listed the three granted paths and nothing else.
- The file of `P` in the group `adm`: read, and appending refused. The file of root, mode 644:
  read, and appending refused. The file of root, mode 600: not read.
- On disk afterwards the file it wrote was `P:P` 644, and no file had changed owner.
- `sudo systemctl start agent-s4a.service`: exit 0.
- With all three mount units stopped, `sudo nobby run s4a -- stat ...` exited 0, showed the
  three paths as the agent's, and the three mounts were active again.
- Outside the unit, the agent's user could open neither the code directory nor a mount, and
  `P` could not open a mount.

### A long-running agent, and a reboot

- `sudo nobby adopt s4b --long-running`: `active` as `_nobby-agent-s4b`. `sudo nobby exec
  s4b -- stat` showed its code as its own.
- After `systemctl enable` and a reboot: `systemctl is-system-running` printed `running`, the
  agent was `active` as its user, its mount was `idmapped`, and
  `/run/nobby-agents-harness/idmap` was `root:root` 700. The scheduled agent started, exit 0.

### `--user P`

`sudo nobby adopt s4c --user P`: no mount unit, no `BindPaths=`, and the program ran with
`P`'s UID.

### `sudo nobby remove`

The mount units were listed and removed, no mount and no mount point was left, and every
path was owned by `P` as before. The two files of root were root's as before.

`nobby check` exited 0 and no unit was left failed. `tests/` passed on the host, 36 files,
with the final tree.

### Not tested in this run

- Hermes Agent and OpenClaw adopted this way, and the Hermes Agent telemetry plugin: its
  files are given to the owner of the directory, which the tests cover and no run has shown.
- `--keys`, a model service and an egress allowlist with hosts for an agent in place.
- A home directory on its own filesystem, on a network filesystem, or of a user from a
  directory service.
- A filesystem other than ext4 that supports the mount, and one other than ramfs that does
  not.
- A directory in the group root: the unit tests cover the choice of the owner's primary
  group, and no run has.
- An agent that updates its own code.

## Test run: `nobby user set` for agents adopted in place, with Hermes Agent and OpenClaw (2026-12-11)

The second part of implementation step 4 of `design/agent-identity.md`. Ubuntu 26.04.1
(systemd 259.9) has Hermes Agent and OpenClaw, each adopted in place by an earlier release as
the person `P`, each with a key proxy token and an egress allowlist. Ubuntu 26.10 (systemd
261.3) has neither. Their units have the option names of an earlier release, `--stays-up` and
`--groups`, which the command left as they are.

### A small agent, on both machines, with the same results

An agent adopted with `--user P`, the form release 0.8.3 wrote, with a code directory and a
state directory of mode 700.

- `sudo nobby user set s4s --yes`: two mount units, both `idmapped`; the unit gained
  `RequiresMountsFor=`, `TemporaryFileSystem=/home/P:mode=0755`, `BindPaths=`, `HOME` and
  the two comments, and `User=` and `Group=` changed. No other line changed.
- `sudo nobby run s4s`: the program ran with the agent's UID and wrote its state directory;
  the file was `P:P` on disk, and no file there had another owner.
- `sudo nobby user set s4s --user P --yes`: the unit was identical to the one before, and
  no mount unit and no mount was left. The program ran with `P`'s UID.

### Hermes Agent, Ubuntu 26.04.1

A turn here is one request to Hermes Agent's API that asks it to run a command with its
terminal tool: a model call through the key proxy, a tool call, and a second model call.

| State | Result |
|---|---|
| Before, as `P` | `active`, 0 restarts. The turn answered `done`; the file was `P:P` 644 |
| After `sudo nobby user set hermes --yes` | One mount unit, for `/home/P/.hermes`, `active`. The settings directory `root:_nobby-agent-hermes` 750 |
| Started | `active`, 0 restarts, the main process as `_nobby-agent-hermes`. The turn answered `done`; the file was `P:P` 644 on disk |
| `sudo nobby exec hermes` | The agent's user, `HOME=/home/P`, its own directory seen as its own. `curl` to a host not on its allowlist, without the proxy: no connection |
| Journal of the unit | No line matching `denied`, `EACCES`, `EPERM`, `traceback` or `not permitted` |
| `sudo nobby telemetry on hermes` | Exit 0; the agent restarted, `active`, 0 restarts. The plugin's directory and files were `P:P` on disk. A turn answered `done`, and `nobby telemetry show hermes` had its trace: `invoke_agent hermes`, two `chat` spans and `execute_tool terminal` |
| On disk afterwards | No entry under `/home/P/.hermes` with an owner or a group other than `P`'s |
| After `sudo nobby user set hermes --user P --yes` | The unit and Hermes Agent's settings file were identical to those before. No mount unit. `active` as `P`, 0 restarts; the turn answered `done` |

### OpenClaw, Ubuntu 26.04.1

A turn here is `openclaw agent -m ...`, run by `P` outside the unit against the gateway, that
asks it to run a command with its exec tool.

| State | Result |
|---|---|
| Before, as `P` | `active`, 0 restarts. The turn answered `done`; the file was `P:P` 644 |
| After `sudo nobby user set openclaw --yes` | Two mount units, for `/home/P/.npm-global` and `/home/P/.openclaw` |
| Started | `active`, 0 restarts, the main process as `_nobby-agent-openclaw`. The turn answered `done`; the file was `P:P` 644 on disk. `curl` from `nobby exec` to a host not on its allowlist, without the proxy: no connection. The journal had no line matching the words above. No entry under either directory had another owner |
| After `sudo nobby user set openclaw --user P --yes` | The unit was identical to the one before. No mount unit. `active` as `P`, 0 restarts; the turn answered `done` |

`nobby check` exited 0 on both machines and no unit was left failed. The users the runs
created were deleted by hand, and the two settings directories were set back to `root:root`
755. `tests/` passed on the host, 36 files, with the final tree.

### Not tested in this run

- The snap install of OpenClaw, whose code is under `/snap`.
- A failure of the command on one of these two agents. The tests cover it, and the run of
  step 3c covered it for an agent with a state directory.
- A reboot with one of the two converted and enabled. The run of the first part covered a
  reboot with a small agent.
- An agent that updates its own code, which the unit grants read-only.
- A user from a directory service, and a home directory on a network filesystem.
- `nobby keys grant` and `nobby network limit` run again for a converted agent. The token and
  the allowlist the agents had were used.

## Test run: the telemetry proxy's check of `gen_ai.agent.name` against the sender's unit (2026-12-11)

One virtual machine each, Ubuntu 26.04.1 (systemd 259.9, kernel 7.0.0-48) and Ubuntu 26.10
(systemd 261.3, kernel 7.3.0-11), a test build of the tree of implementation step 5,
installed over the earlier test build with `dpkg -i`. The results were the same on both
except where a line names one. The package upgrade restarted
`nobby-telemetry-proxy.service`, and systemd reported
`RestrictAddressFamilies=AF_INET AF_NETLINK AF_UNIX` and `RestartPreventExitStatus=3 4`.

Three agents were created with `sudo nobby new`, `s5a`, `s5b` and `s5c`, each with a user of
its own. The program of `s5a` and `s5c` posts OTLP to `127.0.0.1:4318` and prints each
status. "Stored" means a journald entry with the span's name.

### Requests from an agent's unit

| Sender | Request | Status | Journald entry |
|---|---|---|---|
| `agent-s5a.service` | Traces, `gen_ai.agent.name=s5a` on the span | 200 | `NOBBY_AGENT=s5a`, `NOBBY_UNIT=agent-s5a.service` |
| `agent-s5a.service` | Traces, no name | 200 | The same two fields |
| `agent-s5a.service` | Traces, `s5b` on the span, on the resource, and under the key `GEN_AI_AGENT_NAME` | 400 each | None |
| `agent-s5a.service` | Traces, `nobody-s5`, which is no agent | 400 | None |
| `agent-s5a.service` | `nobby_harness.otel.note()` | Not reported to the caller | `NOBBY_AGENT=s5a`, `NOBBY_UNIT=agent-s5a.service` |
| `agent-s5a.service` | Traces as OTLP/protobuf; logs as OTLP/JSON with `s5b` on the resource | 200 each | None: not parsed |
| `sudo nobby run s5a` | The same requests | The same statuses | `NOBBY_UNIT=agent-s5a.run-ID.service` |
| `sudo nobby run s5a -- COMMAND` | `s5a`; no name; `s5b` | 200, 200, 400 | `NOBBY_UNIT=agent-s5a.cmd-ID.service` for the two stored |

The run span of each run of `agent-s5a.service`, sent by `libexec/run-span` over
`harness.sock`, was stored with `NOBBY_SOURCE=harness` and no `NOBBY_UNIT`.

### Requests from other senders

| Sender | `gen_ai.agent.name` | Status | Journald entry |
|---|---|---|---|
| A root shell, `sudo` over `ssh`, cgroup `/user.slice/user-1000.slice/session-N.scope` | `s5a`; `s5b` | 400 each | None |
| The same | `nobody-s5` | 200 | `NOBBY_AGENT=nobody-s5`, no `NOBBY_UNIT` |
| The same | None | 200 | Neither field |
| `systemd-run -p User=nobody`, a system unit `run-pN-iN.service` | `s5a` | 400 | None |
| The same | `nobody-s5`; none | 200 each | No `NOBBY_UNIT` |
| A root shell | `s5d` before `sudo nobby new s5d` | 200 | |
| The same | `s5d` while the agent was installed | 400 | |
| The same | `s5d` after `sudo nobby remove s5d --purge --yes` | 200 | |

20 clients that sent a traces request and closed the connection without reading the answer:
all 20 spans were stored, and no request was counted as `unidentified`.

### A unit whose `Environment=NOBBY_AGENT=` is not its NAME

`Environment=NOBBY_AGENT=sea` in `agent-s5c.service`: the request with the name from the
variable was answered 400, the request with no name 200, and the span of
`nobby_harness.otel.note()` was not stored. `sudo nobby check` exited 1 and named the unit,
the value and the line to set.

### Reports

- After the 60 s interval the journal had one `NOBBY_TELEMETRY=rejected` entry for each pair
  of unit and name, 12 entries for 19 requests, with `NOBBY_REJECTED_COUNT` 1 to 3. An entry
  for the root shell had no `NOBBY_REJECTED_UNIT`. Each manual run was a unit of its own in
  these entries.
- `nobby telemetry list` printed the sum of `NOBBY_REJECTED_COUNT` over the day's entries
  after the table: 44, these 19 and 25 of an earlier run of the same commands that day.
  `sudo nobby check` printed the same number on a line of its own and exited 0.
- Two requests rejected one second before `systemctl restart
  nobby-telemetry-proxy.service`: the entry with count 2 was in the journal after the
  restart. In the first run of this step that entry was lost, because `nobby telemetry
  export` restarts the service; the service now writes its counts when it is stopped.

### Export to a mock OTLP receiver on the same machine

`sudo nobby telemetry export s5mine --address http://127.0.0.1:4320`, then one run of
`agent-s5a.service`. The mock recorded the SHA-256 of each body it received. It received
six requests: the two accepted traces requests, each with the digest the agent computed of
what it sent; the span of `nobby_harness.otel.note()`; the OTLP/protobuf request; the logs
request; and the run span. It received none of the four rejected requests.
`sudo nobby telemetry export off` exited 0.

### The unit without `AF_NETLINK`

A drop-in set `RestrictAddressFamilies=AF_INET AF_UNIX`. After `systemctl restart`, the unit
was `failed`, result `exit-code`, exit status 4, 0 restarts, and the same 35 s later. The
journal had the reason: `NETLINK_SOCK_DIAG: Address family not supported by protocol`. A run
of `agent-s5a.service` then exited 0 and its requests failed to connect.
`sudo nobby check` exited 1 with "the telemetry proxy is not running". With the drop-in
removed the unit was `active` and a request was answered 200.

### Hermes Agent, Ubuntu 26.04.1

Hermes Agent as release 0.8.3 adopted it, `User=P`, `Environment=NOBBY_AGENT=hermes`, with
no change to its unit. `sudo nobby telemetry on hermes`, then one turn through its API
server that asked for a tool call, and it answered `done`.
The journal had four spans, `invoke_agent`, two `chat` and `execute_tool`, each with
`NOBBY_AGENT=hermes` and `NOBBY_UNIT=agent-hermes.service`. No request was rejected or
refused. After `sudo nobby telemetry off hermes` the unit and Hermes Agent's settings file
were identical to those before.

`tests/` passed on the host, 36 files, with the final tree. At the end of each run the
agents, their users and the drop-in were removed, the unit was `active`, and no unit was
failed.

### Not tested in this run

- The upgrade from the released 0.8.3 package: the machines had the test build of step 4.
- OpenClaw, and an agent that runs `claude -p`.
- A sender whose unit cannot be determined while the service runs, answered 503. The tests
  cover it with a lookup that fails; no run produced one.
- More than 16 pairs of unit and name in one interval, covered by the tests.
- A kernel or a container in which `NETLINK_SOCK_DIAG` reports no cgroup.
- The export to Honeycomb with this build.

## Measurement: `python3-opentelemetry-proto` of Ubuntu as the decoder of OTLP/protobuf (2026-12-12)

Made before implementation step 6, to choose between Ubuntu's library and a decoder in the
harness (`design/agent-identity.md`, decision 10). The same two virtual machines, 4 CPUs and
8 GB each.

| | Ubuntu 26.04.1 | Ubuntu 26.10 |
|---|---|---|
| `python3-opentelemetry-proto` | 1.39.1-2 | 1.44.0-2 |
| `python3-protobuf` | 3.21.12-15ubuntu1.1 | 3.21.12-17 |
| Section | universe | universe |
| Implementation that `google.protobuf` reports | `python` | `python` |

The package has no compiled parser: `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION` selects nothing
else. Each case below is one traces request of 4 MiB, the proxy's limit, parsed with
`ExportTraceServiceRequest.ParseFromString()` in a process of its own, with every attribute
key then read. "Keys only" is a 40-line reader written for this measurement, which follows
the schema to attribute keys and builds no object. The memory is the increase of the
process's peak resident set size. The figures are those of Ubuntu 26.04.1; on Ubuntu 26.10
the memory was the same and the library took up to 7.6 s.

| Request | Library: memory | Library: time | Keys only: memory | Keys only: time |
|---|---|---|---|---|
| 3,196 spans with 20 attributes each | 92 MB | 0.35 s | 0 MB | 0.04 s |
| One span with 419,424 attributes of 10 bytes | 540 MB | 2.3 s | 0 MB | 0.21 s |
| 2,097,120 empty spans | 1,463 MB | 4.9 s | 0 MB | 0.36 s |

Eight requests of the third form at once, in a transient unit with `MemoryMax=256M`, the
limit of `nobby-telemetry-proxy.service`, and `MemorySwapMax=0`: with the library the unit
ended with result `oom-kill` on both machines. With the keys-only reader it finished in 3 s
with a peak of 25 MB.

Not measured: `python3-betterproto`, and the compiled parsers `libprotobuf` and
`libprotobuf-c`. The OpenTelemetry Collector is not in the archive of either release;
Canonical publishes it as a snap.

## Test run: the checks on OTLP/protobuf, and on logs and metrics (2026-12-12)

The same two virtual machines, a test build of the tree of implementation step 6, installed
over the test build of step 5. From Ubuntu's archive: `python3-opentelemetry-sdk` and
`python3-opentelemetry-exporter-otlp-proto-http`, 1.39.1 on Ubuntu 26.04.1 and 1.44.0 on
Ubuntu 26.10. The results were the same on both except where a line names one. Two agents,
`s6a` and `s6b`, were created with `sudo nobby new`.

### Requests encoded by the test program, from `agent-s6a.service`

| Request | Status |
|---|---|
| Protobuf traces with `gen_ai.agent.name=s6a` on the resource and the span; with no name | 200 each |
| Protobuf traces with `s6b` on the resource; with `s6a` on the resource and `s6b` on the span | 400 each |
| Protobuf logs and protobuf metrics with `s6a` | 200 each |
| Protobuf logs and protobuf metrics with `s6b` | 400 each |
| Protobuf traces with `nobby.source` on a span | 400 |
| Protobuf traces with the last 3 bytes removed | 400, "cannot be parsed as OTLP in protobuf" |
| Protobuf traces as gzip with `s6a`; with `s6b` | 200; 400 |
| JSON logs with `s6a`; JSON logs and JSON metrics with `s6b` | 200; 400 each |
| A logs body that is not JSON | 400 |

From a root shell, in no agent's unit: protobuf traces and JSON logs with `s6a` or `s6b`
were answered 400; with a name that is no agent, and with no name, 200.

### Requests from the OpenTelemetry SDK that Ubuntu packages

One span with an event, one log record, and a counter and a histogram, each sent by the
OTLP/HTTP protobuf exporter of its signal, with `gen_ai.agent.name` on the resource. The
metrics exporter was called twice in each run.

| Sender | `gen_ai.agent.name` | Result of each exporter |
|---|---|---|
| `sudo nobby run s6a -- COMMAND` | `s6a` | `SUCCESS` for traces, logs and metrics |
| The same | `s6b` | `FAILURE` for each |
| A root shell | `s6a` | `FAILURE` for each |
| A root shell | A name that is no agent | `SUCCESS` for each |

### Reports, and what was forwarded

- At a restart of the service the journal had one `NOBBY_TELEMETRY=rejected` entry for each
  pair of unit and name, with counts 6, 1, 4 and 7 that equal the requests above, and one
  `not-stored` entry that counted the accepted requests by signal and encoding and the 2
  requests refused for `nobby.source`. No span of this run was stored: none of its requests
  was OTLP/JSON traces.
- With `sudo nobby telemetry export` to a mock receiver on the same machine, the mock
  received each of the six requests of the first table that were answered 200, with the
  SHA-256 the program computed of what it sent, the gzip body among them. It received none
  that was answered 400. From one run of the SDK with `s6a` it received one traces, one logs
  and two metrics requests as `application/x-protobuf`.

### Cost in the service

`otlp_protobuf.attributes()` on one 4 MiB traces request, on Ubuntu 26.10: 3,200 spans with
20 attributes each 0.03 s; one span with 419,000 attributes 0.18 s; 2.1 million empty spans
0.24 s; 1 million spans of one field 0.28 s; 161,000 attributes named `gen_ai.agent.name`
0.12 s; no measurable memory beyond the body in any. Eight requests of 2.1 million empty
spans sent to the service at once were each answered 200, in 1.9 s together, and the unit's
`MemoryPeak` afterwards was 47 MB, and 48 MB on Ubuntu 26.04.1. It was 12 MB before.

`tests/test_otlp_protobuf.py` run in each machine, where `python3-opentelemetry-proto` is
installed: 16 tests passed and none was skipped, so the fields the decoder follows equal the
descriptors of versions 1.39.1 and 1.44.0. On the host, where the package is not installed,
the two tests that need it were skipped.

### Hermes Agent, Ubuntu 26.04.1

As in the run of step 5: one turn with the plugin on answered `done`; four spans stored with
`NOBBY_UNIT=agent-hermes.service`; no request rejected or refused; the unit and the settings
file identical afterwards.

`tests/` passed on the host, 37 files, with the final tree. At the end of each run the
agents and their users were removed and no unit was failed. The packages
`python3-opentelemetry-proto`, `python3-opentelemetry-sdk`,
`python3-opentelemetry-exporter-otlp-proto-http` and their dependencies stay installed in
both machines.

### Not tested in this run

- An OpenTelemetry SDK of another language, and the OpenTelemetry Collector as a sender.
- Claude Code's logs and metrics, and OpenClaw.
- A request with a field that a version of OTLP later than 1.44.0 adds.
- The upgrade from the released 0.8.3 package.

## Test run: the key proxy serves the unit of an agent only (2026-12-12)

The same two virtual machines, a test build of the tree of implementation step 7. On Ubuntu
26.10 the key proxy was not set up; on Ubuntu 26.04.1 it served `anthropic` and `deepseek`
for Hermes Agent and OpenClaw, as release 0.8.3 set it up. In each machine a mock model
service on `127.0.0.1`, `s7mock`, was added with `sudo nobby keys add`, and four agents were
created with `sudo nobby new`, `s7a` to `s7d`. Tokens were made with
`sudo nobby keys grant AGENT s7mock --show`. The results were the same on both machines
except where a line names one. The package upgrade did not restart the key proxy, as the
package intends; it was restarted by hand.

### Who is served

| Sender | Token | Status |
|---|---|---|
| `agent-s7a.service` | Of `s7a` | 200 |
| `agent-s7a.service` | Of `s7b` | 403, "issued to another agent" |
| `agent-s7a.service` | None | 401 |
| `sudo nobby run s7a -- COMMAND` | Of `s7a` | 200 |
| A root shell, `sudo` over `ssh` | Of `s7a`; none | 403 each, with `sudo nobby exec AGENT -- COMMAND` in the message |
| `systemd-run`, a system unit that is no agent's | Of `s7a` | 403 |
| `agent-s7c.service`, an agent with no token | Of `s7a` | 403, with `sudo nobby keys grant s7c SERVICE` in the message |

The mock model service received every forwarded request with the real key and, in the 50
requests it inspected, no agent's token.

### Connections

40 connections opened from `s7a` that sent nothing: after 5 s, 32 were held with nothing
answered and 8 had been answered 429. A request of `s7b` during that time was answered 200.

### Rate

The clients ran in agents' units with `sudo nobby run`, the key proxy in its own unit, and
the mock answered at once. Each client made one call after another on a new connection.

| Clients | Calls per second answered 200, Ubuntu 26.04.1 | Ubuntu 26.10 | Other answers |
|---|---|---|---|
| 1 agent, 1 client | 1,132 | 1,124 | None |
| 1 agent, 16 clients | 1,204 | 1,132 | None |
| 4 agents, 16 clients each | 1,150 in total | 1,099 in total | None |

The unit's `MemoryPeak` after it was 32 MB and 30 MB. Before this step, with the key proxy,
the mock and the clients in one process, 64 clients had connections reset and 192 clients
were answered 503 below the limit of 256
([#70](https://github.com/dendrobates/nobby-agents-harness/issues/70)). A run with the
listen backlog at 128 in place of 5 had no reset. 192 clients in other processes than the
proxy's were not run.

### Reports

- The journal had one line for each request refused after it was read, with the agent of the
  unit: `agent=s7a refused=token-of-another-agent ... 403 token-of=s7b` and
  `agent=s7a refused=missing-token`. Connections turned away before a request had one line
  for each agent, reason and unit, with a count: `no-agent-unit` with `unit=-` for the shell
  and the transient unit's name for `systemd-run`, `no-token` for `s7c`, and
  `connection-limit-exceeded` for `s7a`. The counts summed to 14. No line held a token.
- `nobby keys list` had the refusals under each agent and one line for those from no agent's
  unit. `sudo nobby check` had a key proxy section with the same counts and exited 0.

### The unit without `AF_NETLINK`

With a drop-in that set `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, the unit was
`failed` with exit status 4 and 0 restarts, and the same 33 s later. A request from `s7a`
then failed to connect, and `sudo nobby check` exited 1 with a `WRONG` line. With the drop-in
removed the unit was `active` and the request was answered 200.

### Hermes Agent and OpenClaw, Ubuntu 26.04.1

Both as release 0.8.3 adopted them, with no change to a unit, a token or a setting, after the
key proxy's settings and drop-in were put back as they were.

- Hermes Agent: one turn through its API server answered `done`. The key proxy's lines for it
  had `agent=hermes service=deepseek`.
- OpenClaw: one turn asked with `openclaw agent -m` by its owner from a shell, which sends
  the turn to the gateway in `agent-openclaw.service`, answered `done`. The key proxy had two
  lines `agent=openclaw service=anthropic POST /v1/messages 200`.

`tests/` passed on the host, 37 files, with the final tree. At the end of each run the mock,
the four agents, their users and their tokens were removed, and the key proxy was as before
the run on both machines.

### Not tested in this run

- An agent's own program started by its owner from a shell that calls the model service
  itself, such as Hermes Agent's command line. The refusal of a shell was shown with the
  test program.
- Two agents with one token.
- A request answered 503 because the unit of its sender could not be determined.
- More than 64 clients against the key proxy in its unit.
- The upgrade from the released 0.8.3 package.

## Test run: the egress proxy serves the unit of an agent only (2026-12-12)

The same two virtual machines, a test build of the tree of implementation step 8. Ubuntu
26.10 has 2 CPUs and the egress proxy was not in use; Ubuntu 26.04.1 has 4 CPUs and the
egress proxy served Hermes Agent and OpenClaw, as release 0.8.3 set it up. In each machine
five agents were created with `sudo nobby new`, `s8a` to `s8e`, and four of them, all but
`s8c`, were given an egress allowlist with `sudo nobby network limit AGENT ADDRESS:PORT`. The
one host listed was a mock HTTP server on the machine's own address that is not a loopback
address. The results were the same on both machines except where a line names one. The
package upgrade did not restart the egress proxy, as the package intends; it was restarted
by hand.

### Who is served at the address of `s8a`

| Sender | Request | Result |
|---|---|---|
| `agent-s8a.service` | `CONNECT` to the listed host, and a request through the tunnel | 200, 200 |
| `agent-s8a.service` | `GET http://HOST/` | 200 |
| `agent-s8a.service` | `CONNECT` to a port that is not listed | 403, `host-not-allowed` |
| `agent-s8a.service` | A connection to the listed host without the proxy | Timeout: `IPAddressDeny=` of the unit |
| `sudo nobby run s8a -- COMMAND` | `CONNECT` to the listed host | 200, 200 |
| `sudo nobby run s8c -- COMMAND`, an agent with no egress allowlist | `CONNECT`, `GET` | 403 each, "the unit of another agent" |
| `sudo nobby run s8b -- COMMAND`, an agent with an egress allowlist | `CONNECT` | Timeout: `IPAddressAllow=` of its unit holds its own address only |
| A root shell, `sudo` over `ssh` | `CONNECT`, `GET` | 403 each, with `sudo nobby exec AGENT -- COMMAND` in the message |
| `systemd-run`, a system unit that is no agent's | `CONNECT` | 403 |

The journal had one line for each agent, reason and unit of the connections turned away
before a request was read, with a count: `refused=no-agent-unit n=2 unit=-` for the shell,
`n=1` with the transient unit's name for `systemd-run`, and
`refused=unit-of-another-agent n=2 unit=agent-s8c.cmd-ID.service`. `nobby network list`
had 3 allowed and 6 refused for `s8a`.

### Connections held open

Each client opened tunnels to the mock host one after another, held them for 10 s, and then
sent one request through each.

| Settings | Tunnels opened | Established | Carried a request after 10 s | Egress proxy: threads, memory, open files |
|---|---|---|---|---|
| As shipped: 128 for each agent, 1,024 in total | 128 from each of four agents | 512 | 512 | 517 to 519, 48 to 49 MB, 1,031 to 1,033 |
| As shipped | 140 from one agent | 128; 12 answered 503 | 128 | |
| `connections = 400`, `total = 1258` | 314 from each of four agents | 1,256 | 1,256 | 1,261 to 1,263, 105 MB, 2,519 to 2,521 |

1,258 is the most the service accepts as `total` with `LimitNOFILE=4096` of its unit. Memory
was about 80 KB for each tunnel, against `MemoryMax=256M`.

### Rate and bytes

The clients ran in agents' units with `sudo nobby run`. The mock host and the clients were
on the machine the egress proxy ran on, so they used the same CPUs.

| Measure | Ubuntu 26.04.1, 4 CPUs | Ubuntu 26.10, 2 CPUs |
|---|---|---|
| A tunnel, one request through it and a close; 1 client | 1,640 per second | 1,759 per second |
| The same; 16 clients in each of four agents | 1,608 per second in total | 1,995 per second in total |
| 4,000 MiB from the mock host without the proxy | 13,101 MiB per second | 10,762 MiB per second |
| 4,000 MiB through one tunnel | 2,376 MiB per second | 4,254 MiB per second |
| 4,000 MiB through one tunnel of each of four agents, at once | 4,521 MiB per second in total | 6,291 MiB per second in total |

No request had another result than 200. The unit's `MemoryPeak` was 18 to 24 MB in these
runs.

### The unit without `AF_NETLINK`

With a drop-in that set `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, the unit was
`failed` with exit status 4 and 0 restarts, and the same 33 s later. A connection from `s8a`
was then refused by the kernel. With the drop-in removed the unit was `active` and the
tunnel was established.

### `nobby telemetry export`

The first run of this step found that `sudo nobby telemetry export BACKEND` reported "The
backend did not respond" on Ubuntu 26.04.1 with a backend that accepted the telemetry
proxy's own requests: the command sent its test request from the shell through the egress
proxy at the telemetry proxy's address, and was refused as `no-agent-unit`. The unit tests
replaced that request. The step then moved the test request into
`nobby-telemetry-proxy.service`, and the runs above and below are of that build.

A mock backend on the machine's own address that is not a loopback address, defined with
`--address http://ADDRESS:PORT --header x-s8-key`:

- The command printed "The backend accepted a request with no span (status 200)" and exited
  0 within 2 s. The mock received one `POST /v1/traces` of 20 bytes with the key. The journal
  had the telemetry proxy's entry and the egress proxy's line
  `agent=nobby-telemetry host=ADDRESS:PORT allowed`.
- A root shell at the telemetry proxy's address at the egress proxy was answered 403.
- After `sudo nobby new s8t`, which runs the agent once, the mock received the agent's
  requests with the key, 2 on Ubuntu 26.10 and 4 on Ubuntu 26.04.1.
- With the mock answering 401, the command printed "The backend refused the key, with
  status 401" and exited 1.
- With the mock stopped, the command printed "The backend refused the key, with status 403"
  and exited 1. The 403 is the egress proxy's answer for a listed host that does not accept
  the connection
  ([#72](https://github.com/dendrobates/nobby-agents-harness/issues/72)).

On Ubuntu 26.04.1, `sudo nobby telemetry export honeycomb` with the key that machine held
from an earlier run printed "The backend accepted the key (status 200)" and exited 0, with
the line `agent=nobby-telemetry host=api.honeycomb.io:443 allowed`.

### Hermes Agent, Ubuntu 26.04.1

As release 0.8.3 adopted it, with no change to a unit or its egress allowlist: one turn
through its API server answered `done`. The egress proxy's lines for it were two
`refused=host-not-allowed`, for hosts that are not on its list, so its unit was served as
the agent `hermes`. Its model calls go to the key proxy on a loopback address and not
through the egress proxy.

`tests/` passed on the host, 37 files, with the final tree. At the end of each run the mock
servers, the six agents, their users, their egress allowlists and the export were removed,
and the egress proxy was as before the run on both machines.

### Not tested in this run

- A connection through the egress proxy that an adopted agent's list allows: Hermes Agent's
  turn made none.
- OpenClaw.
- A remote host: the listed host was on the same machine, so the rates and bytes do not
  include a network.
- A tunnel held for minutes, and a streamed response.
- A connection answered 503 because the unit of its sender could not be determined.
- More than 64 clients, and more than four agents at once.
- An entry of the telemetry proxy for a test request when `LoadCredential=` gives no key.
- The upgrade from the released 0.8.3 package.

## Test run: the upgrade from the released 0.8.3 package (2026-12-12)

Two new virtual machines, made for this run from the distributions' cloud images: Ubuntu
26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), 2 CPUs and 4 GB each. The results
were the same on both. Release 0.8.3 was installed with `apt-get install` of the two package
files of the release, `nobby-agents-harness_0.8.3-0ppa1_all.deb` and
`python3-nobby-harness_0.8.3-0ppa1_all.deb`. Each has the SHA-256 of the file of that name
that the PPA of `README.md` serves. They were installed as files and not from the PPA's
index: the PPA has a series for Ubuntu 26.04 and none for Ubuntu 26.10.

### The machine before the upgrade

Set up with the commands of release 0.8.3:

| Item | Made with |
|---|---|
| Agents `ua` and `ub` | `sudo nobby new`. The timer of `ua` enabled |
| Agent `uh` | A unit written by hand, in the form the harness writes, with `User=nobby-agents` |
| Key proxy | A mock model service on `127.0.0.1`, `sudo nobby keys add`, and a token for `ua` and for `ub` from `sudo nobby keys grant --show` |
| Egress allowlist of `ua` | `sudo nobby network limit ua ADDRESS:PORT`, a mock host on the machine's own address that is not a loopback address |
| Shared service | The example `echo`, `sudo nobby services add echo`, `agents = ua uh` in `services.conf`, and the `--ro-try` line in the units of `ua` and `uh` |
| Telemetry export | `sudo nobby telemetry export NAME --address http://ADDRESS:PORT --header HEADER`, to a mock backend through the egress proxy |

One run of each agent made, where the agent has the item: a model call through the key
proxy, a tunnel through the egress proxy to the listed host, a tunnel to a port that is not
listed, a connection to the listed host without the proxy, a call of `echo`, and two steps
with `nobby_harness.otel`. The SHA-256 of 28 files was recorded: every unit, timer and
drop-in of an agent or of the harness in `/etc/systemd/system`, every file in
`/etc/nobby-agents`, the `tmpfiles.d` file of `echo`, and the agents' code.

### The upgrade, and the same runs after it

The upgrade was `apt-get install` of a test build of the tree at commit 622d485. Nothing
else was done. The runs were made at four times: on release 0.8.3; after the upgrade; after
`systemctl restart` of the key proxy, the egress proxy and `nobby-service@echo.service`; and
after a reboot. The package upgrade restarted `nobby-telemetry-proxy.service` and no other
service, so at the second time the key proxy, the egress proxy and `echo` ran the code of
release 0.8.3.

| Check | Result at each of the four times |
|---|---|
| The three agent units | Result `success`, `User=nobby-agents` |
| Model call of `ua` and of `ub` | 200; the mock model service received the real key on both |
| `ua` to the listed host through the egress proxy | Tunnel established, 200 through it |
| `ua` to a port that is not listed | 403 |
| `ua` to the listed host without the proxy | Timeout |
| `echo` called by `ua` and by `uh` | Answered with the caller's name |
| Spans in the journal | 3 from each agent and 1 run span for each |
| The mock backend | 12 requests, each with the key |
| Refusals logged by the key proxy and the egress proxy | None, apart from the port that is not listed |
| The 28 files | All unchanged |
| The five services, and the timer of `ua` | `active`, 0 restarts; the timer enabled |
| `sudo nobby check` | Exit 0, no `WRONG`. On 0.8.3 no note; after the upgrade one note: `nobby-agents` runs 3 agents, with `sudo nobby user set AGENT` |

After the upgrade the socket directory of `echo` still had mode 2750 and the group
`nobby-callers`, from the `tmpfiles.d` line of release 0.8.3, and the agents of
`nobby-agents` were answered.

### `nobby user set` after the upgrade

- `sudo nobby user set ua --yes`: exit 0. `agent-ua.service` changed in `User=` and
  `Group=` and in no other line. The command replaced the `tmpfiles.d` line of `echo`, and
  the socket directory was then mode 0755; `/var/lib/nobby-agents` was mode 0751.
- `sudo nobby user set uh --yes`: exit 0, the same two lines.
- The same runs after it: `ua` as `_nobby-agent-ua` and `uh` as `_nobby-agent-uh`, `ub` as
  `nobby-agents`, and every result as in the table. `sudo nobby check`: exit 0, no `WRONG`, no note.
  `nobby user list` had one agent for each of the three users.

### lintian, remove and purge

- lintian 2.129 on the test build, with `--pedantic`: no error. One warning for each binary
  package, `debian-changelog-line-too-long` at one line of the entry for 0.8.4, which this
  change wraps. Tags of severity `I` and `P`: `out-of-date-standards-version`,
  `debian-watch-file-is-missing`, `package-contains-empty-directory`,
  `systemd-service-file-missing-documentation-key` and `maintainer-manual-page`.
- `apt-get remove`: exit 0. The agents' units, code, state and settings stayed. A start of
  `agent-ub.service` then failed, as its sandbox program was removed.
- `apt-get purge`: exit 0. It removed `/etc/sysusers.d/_nobby-agent-ua.conf` and
  `_nobby-agent-uh.conf`, the secrets, `telemetry.conf` and the harness's own state. It
  deleted no user and no group. The agents' units, code and state stayed.
- Left after the purge and not intended ([#74](https://github.com/dendrobates/nobby-agents-harness/issues/74)):
  `nobby-service@echo.service` still running and enabled; the drop-ins of
  `nobby-key-proxy.service` and `nobby-service@echo.service`; the `tmpfiles.d` file of
  `echo`; `key-proxy.conf`; and `hosts/nobby-telemetry.conf`.

### Not tested in this run

- `add-apt-repository` and an install of release 0.8.3 from the PPA's index. The package
  files are the ones the PPA serves; `trials/install.md` has a run of those commands for an
  earlier release.
- Hermes Agent and OpenClaw adopted under the released 0.8.3 package and then upgraded.
  They were adopted under release 0.8.3 on the machine of the earlier runs, whose package
  was upgraded through test builds.
- An agent adopted in place by release 0.8.3, with `nobby user set` after this upgrade. The
  run of step 4 covers that command.
- An approval request across the upgrade.
- A run of an agent in progress during the upgrade.
- `apt-get purge` of release 0.8.3 with no upgrade before it.

## Test run: the fixes of release 0.8.4 on an upgraded machine (2026-12-12)

Two new virtual machines, made for this run from the distributions' cloud images: Ubuntu
26.04.1 (systemd 259.9) and Ubuntu 26.10 (systemd 261.3), 2 CPUs and 4 GB each. The results
were the same on both. Each was set up as in the test run of the upgrade from the released
0.8.3 package: release 0.8.3 from its two package files, the same three agents, key proxy,
egress allowlist, shared service `echo` and telemetry export, made with the commands of
release 0.8.3. The upgrade was `apt-get install` of a test build of the tree at commit
0577b22.

### The upgrade, repeated

The runs of that test run were made again at the same four times: on release 0.8.3, after
the upgrade with no other action, after `systemctl restart` of
`nobby-key-proxy.service`, `nobby-host-proxy.service` and `nobby-service@echo.service`, and
after a reboot.

| Observed at each of the three times after the upgrade | Result |
|---|---|
| `agent-ua.service`, `agent-ub.service`, `agent-uh.service` | Start exit 0, result `success`, `User=nobby-agents` |
| Mock model service | 2 requests, each with the real key |
| Mock telemetry backend | 12 `POST /v1/traces` with the key given |
| Spans stored in the journal | 3 from the process and 1 from the harness, for each agent |
| The 28 recorded files | 28 unchanged |
| `nobby check` | Exit 0: 6 `ok`, 0 `WRONG`, 1 `note` |
| Failed units | None |
| Refusals in the journal of the key proxy and of the egress proxy | 0 and 0 |

`sudo nobby user set ua --yes` and `sudo nobby user set uh --yes` then had the results of
the earlier test run.

### The fixes

Made after `nobby user set`, as root.

| Issue | What was done | Observed |
|---|---|---|
| [#65](https://github.com/dendrobates/nobby-agents-harness/issues/65) | Every comment line of `/etc/tmpfiles.d/nobby-service-echo.conf` and of `nobby-service@echo.service.d/10-private-item.conf` replaced with a line no release writes | `nobby check` exit 0, `echo` reported `ok` |
| [#65](https://github.com/dendrobates/nobby-agents-harness/issues/65) | Then the mode in the `d` line changed from 0755 to 0700 | `nobby check` exit 1, one `WRONG` for that file. After `sudo nobby services add echo`: exit 0 |
| [#72](https://github.com/dendrobates/nobby-agents-harness/issues/72) | The mock host and the mock backend stopped; one run of `agent-ua.service` | The tunnel to the host on its list: `HTTP/1.1 502 Bad Gateway`. The tunnel to a port that is not on its list: `HTTP/1.1 403 Forbidden`. Journal of `nobby-host-proxy.service`: `refused=no-answer` and `refused=host-not-allowed` |
| [#72](https://github.com/dendrobates/nobby-agents-harness/issues/72) | `sudo nobby telemetry export` with the backend stopped | Exit 1. It printed `The backend did not respond (status 502). Requests are queued, and are sent when it responds.` With the backend restarted: exit 0, `The backend accepted a request with no span (status 200).` |
| [#68](https://github.com/dendrobates/nobby-agents-harness/issues/68) | `sudo nobby new uf`, its program replaced with one that exits with status 3, `systemctl start agent-uf.service`, then `sudo nobby remove uf --purge --yes` | Before: `agent-uf.service` in `systemctl --failed`. After: `systemctl --failed` empty, and no unit `agent-uf*` loaded |
| [#75](https://github.com/dendrobates/nobby-agents-harness/issues/75) | `sudo nobby approvals on ub`; then `nobby-agents`, the `User=` of `agent-ub.service`, added to the group `nobby-approvers` | `nobby check` exit 0 before. With the user in the group: exit 1, one `WRONG` that names `ub`, the user and the group. With the user removed from the group: exit 0 |

One run of each agent after these: the results of the earlier test run, and `nobby check`
exit 0.

### lintian, remove and purge

lintian 2.129 with `--pedantic` on the test build of 0577b22 reported one warning,
`maintainer-script-calls-systemctl [prerm:10]`, for the line that stops the instances of
`nobby-service@.service`. The `prerm` was changed to call `deb-systemd-invoke stop
'nobby-service@*.service'`, as the lines `dh_installsystemd` adds to the same script do. On
the build with that change lintian reported no error and no warning. Tags of severity `I`:
`package-contains-empty-directory` and `systemd-service-file-missing-documentation-key`.

With the build of 0577b22, on the machine of the runs above, `apt-get remove` and `apt-get
purge` exited 0. With the changed `prerm`, the build was installed again on both machines,
`echo` was set up, enabled and started, and both commands were run again:

| After | Observed |
|---|---|
| `apt-get remove` | `nobby-service@echo.service` inactive; no process of `nobby-svc-echo`. Before it: active, enabled, one process |
| `apt-get purge` | Gone: the link `multi-user.target.wants/nobby-service@echo.service`, `nobby-service@echo.service.d`, `nobby-key-proxy.service.d`, `/etc/tmpfiles.d/nobby-service-echo.conf`, `/etc/nobby-agents/key-proxy.conf`, `/etc/nobby-agents/hosts/nobby-telemetry.conf`. No harness unit loaded |
| `apt-get purge` | Left: `services.conf`, `approvals.conf`, `hosts/ua.conf`, `models/upmock.conf`, `telemetry-backends/upmock.conf`, the agents' units with the drop-in directory of `agent-ua.service`, the agents' code and state, and every user and group |

### Not tested in this run

- [#16](https://github.com/dendrobates/nobby-agents-harness/issues/16): `sudo nobby network limit` on a machine whose kernel has no IPv6. The change was
  tested with `tests/test_hosts_cli.py` on such a kernel.
- [#65](https://github.com/dendrobates/nobby-agents-harness/issues/65) on a machine upgraded from release 0.8.2, where the two files have the comment lines
  of that release.
- `apt-get remove` while a run of an agent is in progress, and with more than one shared
  service running.
- Hermes Agent or OpenClaw adopted under the released 0.8.3 package and then upgraded.

## Test run: Hermes Agent and OpenClaw adopted under release 0.8.3, then upgraded (2026-12-12)

One virtual machine, Ubuntu 26.04.1 (systemd 259), 4 CPUs and 8 GB, with Hermes Agent and
OpenClaw installed in the home directory of one person. Hermes Agent calls DeepSeek and
OpenClaw calls Anthropic, each a hosted model service whose key
`nobby-key-proxy.service` holds. The machine's units for both agents had been written by a
a release earlier than 0.8.3 and changed by test builds since. Both agents were removed with `sudo nobby
remove`, the package was replaced with the two package files of release 0.8.3, and
`nobby-key-proxy.service` and `nobby-host-proxy.service` were restarted, so that the units
and tokens of this run are the ones release 0.8.3 writes.

### Adopted with release 0.8.3

| Agent | Command |
|---|---|
| `hermes` | `sudo nobby adopt hermes --long-running --in-place --code ~/.hermes/hermes-agent --rw ~/.hermes --no-model --kind hermes --keys deepseek --network limited --yes -- ~/.hermes/hermes-agent/.hermes/bin/hermes gateway run` |
| `openclaw` | `sudo nobby adopt openclaw --long-running --memory 4G --cgroup gateway --in-place --code ~/.npm-global --rw ~/.openclaw --no-model --kind openclaw --keys anthropic --network limited --yes -- /usr/bin/node --max-old-space-size=3967 ~/.npm-global/lib/node_modules/openclaw/dist/index.js gateway --port 18789` |

Then `sudo nobby network limit hermes example.com` and `sudo nobby network limit openclaw
example.com --dns`. Each unit has `User=` and `Group=` of the person, each agent has one
token of the key proxy, and each has an egress allowlist with one host. The SHA-256 of 13
files was recorded: the two units, their drop-ins, and every file in `/etc/nobby-agents`.

### One turn of each agent, at five times

A turn asks the agent to run one shell command with its own tool, which writes a file in the
agent's directory. It needs a model call through the key proxy, a tool call inside the
sandbox, and a write to the agent's directory.

| When | `hermes` | `openclaw` | Key proxy |
|---|---|---|---|
| On release 0.8.3 | Answered, file written | Answered, file written | Requests of both agents answered 200, none refused |
| After `apt-get install` of a test build of the tree at commit bce6139, with both agents running and no other action | The same; the process is the one started on 0.8.3 | The same | The same; `nobby-key-proxy.service` not restarted |
| After `systemctl restart nobby-key-proxy.service nobby-host-proxy.service` | The same | The same | The same, with the tokens release 0.8.3 gave, now accepted from the agent's unit only |
| After `systemctl restart` of both agents | The same | The same | The same |
| After `sudo nobby user set hermes --yes` and `sudo nobby user set openclaw --yes` | The same, as `_nobby-agent-hermes` | The same, as `_nobby-agent-openclaw` | The same |

At each time after the upgrade: no failed unit, and `nobby check` exit 0 with 0 `WRONG`.
Before `nobby user set` it printed one `note`, that the person runs two agents. The 13
recorded files were unchanged after the upgrade and after the restarts.

### `nobby user set`

`sudo nobby user set` changed `User=` and `Group=` of each unit, and added
`RequiresMountsFor=`, `TemporaryFileSystem=`, `BindPaths=` and `Environment=HOME=`. It wrote
one mount unit for `hermes` and two for `openclaw`. After the turns as the agents' own
users: the files the agents wrote are owned by the person on disk, no file under `~/.hermes`
or `~/.openclaw` has another owner, and the journal of the two units has no line that reports
a refused access. `nobby user list` shows `_nobby-agent-hermes` and `_nobby-agent-openclaw`,
each created by the harness, with one agent each.

### Not tested in this run

- Ubuntu 26.10.
- The spans of the Hermes Agent plugin after the upgrade, and approvals for either agent.
- A request to a host on the egress allowlist by either agent. The model calls go to the key
  proxy on a loopback address.
- An upgrade while a turn is in progress.
- `sudo nobby user set AGENT --user OWNER`, back to the person, for these two units.

## Measurement: model calls held in progress through the key proxy (2026-12-12)

One virtual machine, Ubuntu 26.10, systemd 261.3, 2 CPUs, 3.9 GB, the build of implementation
step 7. The key proxy ran in its unit. A mock model service answered each request after
10 s. Four agents each opened a quarter of the calls from `sudo nobby run`, every connection
first and then every answer awaited, with `requests`, `agent_connections` and `connections`
set to allow them ([#71](https://github.com/dendrobates/nobby-agents-harness/issues/71)).

The unit as release 0.8.3 and step 7 had it, with `LimitNOFILE` at the systemd default of
1,024 and `MemoryMax=256M`:

| Calls sent | Answered 200 | At once at the model service | Key proxy: threads, memory, open files |
|---|---|---|---|
| 256 | 256 | 256 | 258, 34 MB, 516 |
| 400 | 400 | 400 | 402, 46 MB, 804 |
| 600 | 150 | 510 | 512, 57 MB, 1,024 |
| 1,000 | 866 | 509 | 513, 56 MB, 1,024 |

At 600 and 1,000 the other calls were refused when they connected, closed with no answer,
or answered 502 and 503. The journal had `unsaved=OSError` for the day's counts and
`refused=unidentified` for callers.

With a drop-in that set `LimitNOFILE=65536`:

| Calls sent | `MemoryMax=` | Answered 200 | At once at the model service | Key proxy: memory peak |
|---|---|---|---|---|
| 1,000 | 256M | 1,000 | 1,000 | 96 MB |
| 2,000 | 256M | 2,000 | 2,000 | 181 MB |
| 4,000 | 256M | 4,000 | 2,270 | 203 MB |
| 4,000 | 2G | 4,000 | 2,628 | 240 MB |
| 8,000 | 2G | 8,000 | 4,015 | 358 MB |

In the last three rows the clients did not open connections fast enough to have every call
in progress together; the count at the model service is the number held at once. Memory was
about 90 KB for each call in progress.

Then with a build whose unit has `LimitNOFILE=65536`, and no drop-in: 256, 1,000 and 2,000
calls sent were all answered 200 and all in progress at once, with memory peaks of 34 MB,
96 MB and 181 MB. With `connections = 30000` the service did not start: exit status 2, the
unit `failed` and not restarted, and the line "needs 90032 open files, and this service may
have 65536 ... The most connections it can serve is 21834". With `connections = 21834` it
was `active`. On Ubuntu 26.04.1 the key proxy as release 0.8.3 set it up had 1,024 open
files after the package upgrade and 65,536 after `systemctl restart`.

Not measured: a streamed response, a call held for minutes, calls held in progress on
Ubuntu 26.04.1, and a call that also passes through `nobby-host-proxy.service`, as a call to a
remote model service does for an agent with an egress allowlist. The egress proxy alone is
measured in the test run of implementation step 8.

## Test run: `nobby user set` with a unit in `reloading`, and with a `--rw` path that does not exist (2026-12-12)

One virtual machine, Ubuntu 26.04.1 (systemd 259.9), as root, with a test build of bce6139
installed. Its `nobby_harness/user_set.py` is byte-identical to that of the tag `v0.8.4`. The
code under test, commit cb8f578, was copied to `/tmp/fix76` and run with `PYTHONPATH` set to
that directory; the installed package was not changed. Each case was run with the installed
code and then with the code under test. The units, the users and the directories the run
made were removed at its end. Issues:
[#76](https://github.com/dendrobates/nobby-agents-harness/issues/76),
[#77](https://github.com/dendrobates/nobby-agents-harness/issues/77).

### A unit whose `ActiveState` is `reloading`

`agent-rl.service` was written by `agent_cli.unit_text()` in the form of release 0.8.3
(`User=nobby-agents`, `--long-running`), with a drop-in `ExecReload=/usr/bin/sleep 25`. For
each run: `systemctl start agent-rl.service`, `systemctl reload --no-block
agent-rl.service`, then `nobby user set rl --yes` 2 s later.

| Code | Exit status | Last line about the service | `ActiveState` 2 s later | The main process runs as |
|---|---|---|---|---|
| Release 0.8.4 | 0 | `agent-rl.service was not running. systemd gives /var/lib/nobby-agents/rl to _nobby-agent-rl when it next starts.` | `failed` | no main process |
| cb8f578 | 0 | `agent-rl.service was restarted.` | `active` | `_nobby-agent-rl` |
| cb8f578, with the first `systemctl daemon-reload` of the command made to exit 1 | 1 | `The unit, its settings, its copy and its approval requests are as they were. What was running was restarted.` | `active` | `User=nobby-agents` in the unit |

Both runs printed `agent-rl.service    stopped, then started` before the change.

### An agent adopted in place, with a last `--rw` path that does not exist

`agent-hm.service` was written by `agent_cli.unit_text()` in the form release 0.8.3 writes for
an agent adopted in place: `User=pers`, no `StateDirectory=`, `WorkingDirectory=/home/pers/proj`,
`--ro /home/pers/proj`, `--rw /home/pers/data`, `--rw /home/pers/gone`. `/home/pers/gone` did
not exist. Both runs of `nobby user set hm --yes` exited 0, wrote two mount units and printed
`/home/pers/gone    not there`.

| Code | `Environment=HOME=` in the unit afterwards |
|---|---|
| Release 0.8.4 | none |
| cb8f578 | `Environment=HOME=/home/pers` |

`/home/pers/gone` was then created, owned by `pers`, mode 0700, and `systemctl start
agent-hm.service` failed after both runs: `bwrap: Can't find source path /home/pers/gone: No
such file or directory`. The cause was not investigated in this run.

### Not tested in this run

- Ubuntu 26.10.
- An agent whose code directory the new user owns, with a `--rw` path that exists and gets
  no mount. `tests/test_user_set.py` covers it against mocks.
- A run of an agent with the corrected `Environment=HOME=`.
- A unit that reaches `reloading` through `Type=notify-reload`.

## Test run: the two `nobby user set` fixes on Ubuntu 26.10, with a built package (2026-12-13)

One virtual machine made for this run from the distribution's cloud image: Ubuntu 26.10,
systemd 261 (261.3-0ubuntu3), as root. Issues:
[#76](https://github.com/dendrobates/nobby-agents-harness/issues/76),
[#77](https://github.com/dendrobates/nobby-agents-harness/issues/77).

1. The released packages `nobby-agents-harness` and `python3-nobby-harness`, 0.8.4-0ppa1, were
   installed from their `.deb` files. Both cases of the run of 2026-12-12 were made, with the
   agents `rla` and `hma`.
2. A test build of commit 2241583, `0.8.4.1-0ppa1~test202612131850`, made with
   `packaging/build-deb.sh` from a clone of that commit, was installed over them with
   `apt-get install`: exit status 0. Both cases were made again, with the agents `rlb` and
   `hmb`.

lintian, run by `packaging/build-deb.sh` on the test build, printed no line that begins with
`W:` or `E:`.

### A unit whose `ActiveState` is `reloading`

The unit was written by `agent_cli.unit_text()` with `User=nobby-agents` and `--long-running`,
with a drop-in `ExecReload=/usr/bin/sleep 25`. `systemctl start`, `systemctl reload
--no-block`, then `nobby user set AGENT --yes` 2 s later, when `ActiveState` was `reloading`.

| Installed | Exit status | Last line about the service | `ActiveState` 2 s later | The main process runs as |
|---|---|---|---|---|
| 0.8.4-0ppa1 | 0 | `agent-rla.service was not running. systemd gives /var/lib/nobby-agents/rla to _nobby-agent-rla when it next starts.` | `failed` | no main process |
| 0.8.4.1-0ppa1~test202612131850 | 0 | `agent-rlb.service was restarted.` | `active` | `_nobby-agent-rlb` |

Both runs printed `agent-AGENT.service    stopped, then started` before the change.

### An agent adopted in place, with a last `--rw` path that does not exist

The unit was written by `agent_cli.unit_text()` with `User=persX`, no `StateDirectory=`,
`WorkingDirectory=/home/persX/proj`, `--ro /home/persX/proj`, `--rw /home/persX/data`,
`--rw /home/persX/gone`; `/home/persX/gone` did not exist. Both runs of
`nobby user set AGENT --yes` exited 0, wrote two mount units and printed
`/home/persX/gone    not there`.

| Installed | `Environment=HOME=` in the unit afterwards |
|---|---|
| 0.8.4-0ppa1 | none |
| 0.8.4.1-0ppa1~test202612131850 | `Environment=HOME=/home/persb` |

`systemctl start` of each unit then exited 1, `Failed with result 'exit-code'`:
`/home/persX/gone` did not exist.

### Not tested in this run

- The case in which the first `systemctl daemon-reload` of the command exits 1.
- A `--rw` path created after the command.
- A run of an agent with the corrected `Environment=HOME=`.
- `apt-get remove` and `purge` of the test build.
