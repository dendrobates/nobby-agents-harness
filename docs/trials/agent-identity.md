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
