# Agent identity: a Unix user for each agent, and the calling agent identified by its systemd unit

Status: design for [#46](https://github.com/dendrobates/nobby-agents-harness/issues/46),
written 2026-12-11. Implementation steps 1 to 8 are built. Step 9 is built with
[#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) (decision 18). Of step 10,
`nobby upgrade` and the removals of decision 24 are
[#73](https://github.com/dendrobates/nobby-agents-harness/issues/73); the upgrade
from the released 0.8.3 package is run, and the guides and the five amended design notes
are revised. Nothing of this note remains to be built. Released in 0.8.4.
Decisions 1 to 33 are final; none is unresolved. Test record: `trials/agent-identity.md`. This note amends
`design/services.md`, `design/key-proxy.md`, `design/private-network.md`,
`design/telemetry-delivery.md` and `design/run-span.md`; each is rewritten when the step that
changes it is built.

Terms: the owner is the person who administers the host. An agent unit is the system unit
`agent-NAME.service`. The sandbox is the bubblewrap sandbox that `libexec/sandbox` starts an
agent in.

## Defect in 0.8.3: one UID for every agent, and a different caller identification in each service

`nobby new` and `nobby adopt --copy` run every agent as `nobby-agents`. Between two agents the
kernel's discretionary access control separates nothing, and each service identifies its
caller by a mechanism of its own.

| Service | Identifies the agent by | Code | Not enforced |
|---|---|---|---|
| Shared service, `nobby-service@.service` | The listening socket the connection arrived on | `service.py`, `serve()`, `_listen()` | A process of `nobby-agents` outside the sandbox connects to any agent's socket |
| `nobby-key-proxy.service` | The SHA-256 of a token in the request | `key_proxy.py`, `Proxy.agent()` | The token is in the agent's files; any local process that reads it can present it. The key proxy cannot identify an agent before the request line and headers arrive ([#4](https://github.com/dendrobates/nobby-agents-harness/issues/4)) |
| `nobby-host-proxy.service` | The loopback address the connection arrived at | `host_proxy.py`, `Out.scan()` | A process whose unit has no `IPAddressDeny=` connects to any agent's address |
| Approvals | The directory a request file is in | `approval.py`, `directory()`, `_reads()` | Every `requests/` directory has one owner |
| `nobby-telemetry-proxy.service`, TCP 4318 | Nothing | `telemetry_proxy.py`, `do_POST()` | Any local process sends any `gen_ai.agent.name` |
| `nobby exec` | The caller's UID equals the agent's | `agent_cli.py`, `enter_argv()` | A process of `nobby-agents` enters any agent's sandbox |

## Two mechanisms, with separate functions

| Mechanism | Function | Enforced by |
|---|---|---|
| A Unix user for each agent | Separates agents: file ownership and mode, signals, `ptrace`, `nobby exec` | The kernel |
| The peer's systemd unit, read from its cgroup | Identifies the calling agent to a harness service | The kernel, which reports the cgroup; systemd, which places a unit's processes in it |

An agent's identity is its unit. The UID is not the identity and no code derives an agent's
name from a user name. A UID may hold more than one agent, and the user may come from any NSS
source.

## The Unix user of an agent

| Case | User | Created by |
|---|---|---|
| Default, `nobby new NAME` and `nobby adopt NAME` | `_nobby-agent-NAME` | `/etc/sysusers.d/_nobby-agent-NAME.conf` and `systemd-sysusers` |
| `--user USER` | Any user `getpwnam()` resolves | Nothing. The harness never alters or removes it |
| Agent of release 0.8.3 or earlier | `nobby-agents`, shared | `postinst`, as before |

- The user an agent runs as is the one systemd reports for its loaded unit
  (`systemctl show -p User -p Group`, `users.identities()`): the unit file, every drop-in
  systemd applies, and the state it last loaded ([#95](https://github.com/dendrobates/nobby-agents-harness/issues/95), decision 35).
  - `nobby show AGENT`, `nobby show AGENT --json`, `nobby user list`, `nobby check`,
    `nobby paths`, `nobby remove` and `nobby user set` use that answer. One `systemctl show`
    is run for all agents. The other agents of a user (`shared_with`) are decided by it too.
  - When systemd is not asked or gives no answer, or has not loaded the unit, the user is the
    one the files state (`users.stated()`): the unit file, then the drop-ins of
    `agent-NAME.service.d`. The JSON document has `identity.source`, `systemd` or
    `unit_files`, and `nobby user list` prints that systemd gave no answer.
  - Where the unit file names another user than the agent runs as, `nobby show`,
    `nobby user list` and `nobby check` print both, with the drop-ins that assign `User=` or
    `Group=` (from `DropInPaths`), or that systemd has not read the changed file
    (`NeedDaemonReload`). The JSON document has `unit_file_user`, `set_in` and
    `needs_reload`.
  - `nobby user set` refuses an agent for which a drop-in assigns `User=` or `Group=`: it
    writes the unit file, which the drop-in overrides.
  - Through release 0.8.5, `nobby show --json` read the unit file alone, and the other
    commands read the unit file and the drop-ins of `agent-NAME.service.d`. A drop-in of
    `agent-.service.d` or `service.d` was read by none, and `nobby user set` changed the
    unit file under a drop-in that still decided.
- NAME is at most 18 characters when the default user is created: `systemd-sysusers` accepts a
  31-character name and rejects 32 (systemd 259). A longer NAME requires `--user`.
- The `sysusers.d` file:

      u _nobby-agent-NAME - "Agent NAME" HOME /usr/sbin/nologin

  HOME is `/var/lib/nobby-agents/NAME`, or the adopting person's home directory for an agent
  adopted in place. The GECOS field has no colon; `systemd-sysusers` rejects one.
- The harness creates `/etc/sysusers.d`. It is absent on an Ubuntu 26.04 cloud image.
- A user is resolved through NSS. `/etc/passwd` is never read.
- A `sysusers.d` file is the record that the harness created a user. A user without one is
  the owner's.
- A user that holds more than one agent is valid. `nobby new`, `nobby adopt` and
  `nobby user set` print the other agents of that user, and that the kernel does not separate
  them from each other, before they write. `nobby check` and `nobby user list` report it.

Lines `nobby new`, `nobby adopt` and `nobby user set` write in the agent unit:

    User=_nobby-agent-NAME
    Group=_nobby-agent-NAME

The package's drop-in for every agent unit,
`agent-.service.d/20-nobby-state-directory.conf`, sets `StateDirectoryMode=0750` (decision 25).

## Ownership of state, settings and approval requests

| Path | Owner, group, mode |
|---|---|
| `/var/lib/nobby-agents` | `nobby-agents`, `nobby-agents`, 0751 |
| `/var/lib/nobby-agents/NAME` | The unit's `User=` and `Group=`, 0750, set by systemd at every start of the unit |
| `/etc/nobby-agents/NAME` | `root`, the unit's `Group=`, 0750 |
| `/var/lib/nobby-agents-harness/approvals/NAME/requests` | The unit's `User=`, `nobby-approvers`, 02750 |

- `postinst` creates `/var/lib/nobby-agents` at 0751 on a fresh install. It does not change an
  existing directory.
- On a host upgraded from 0.8.3 the directory is 0750 and existing state directories are
  0755. The first `nobby new` or `nobby user set` on that host that gives an
  agent a user other than `nobby-agents` removes all access for
  other users from every entry directly under `/var/lib/nobby-agents`, and then sets the
  directory to 0751, in that order.
- systemd changes the ownership of an existing `StateDirectory=` recursively at the unit's
  next start (`systemd.exec(5)`).
- `nobby approvals on AGENT` takes the owner of `requests/` from the unit's `User=`. The
  approval system is not redesigned in this note, and its design is not written.

## An agent adopted in place: ID-mapped mount

`nobby adopt` asks no question about mode. It leaves the agent's code and state where they
are and runs the agent as a user of its own.

- Where that user cannot read the code or write the state paths, each such directory is bound
  into the unit's mount namespace through an ID-mapped mount: the adopting person's UID and GID
  are mapped to the agent's. On disk every file stays owned by the person. No ACL is set and no
  ownership is changed.
- Unit lines, for a person `P` with home `/home/P` and directories `D1`, `D2`:

      [Unit]
      RequiresMountsFor=MOUNT1 MOUNT2

      [Service]
      User=_nobby-agent-NAME
      Group=_nobby-agent-NAME
      TemporaryFileSystem=/home/P:mode=0755
      BindPaths=MOUNT1:D1 MOUNT2:D2

  `MOUNTn` is `/run/nobby-agents-harness/idmap/NAME/n`, the ID-mapped mount of `Dn`. Each
  agent has a directory of its own there, so that the mount units of an agent are found by
  the escaped prefix of that directory and no other agent's name begins it.
  `TemporaryFileSystem=` is put over the first directory above a `Dn` that the agent's user
  cannot enter. `Environment=HOME=` is the home directory of the owner of the code.
- `nobby adopt` writes one systemd mount unit for each `MOUNTn`:

      [Unit]
      AssertPathIsDirectory=Dn
      AssertPathIsSymbolicLink=!Dn

      [Mount]
      What=Dn
      Where=MOUNTn
      Type=none
      Options=bind,nosuid,nodev,X-mount.idmap=u:UID_P:UID_AGENT:1 g:GID_P:GID_AGENT:1

  The mount unit has systemd's default dependencies and no ordering after
  `systemd-tmpfiles-setup.service`: that ordering is a cycle with `local-fs.target`, and
  systemd then deletes the mount job at boot.
- `/run/nobby-agents-harness/idmap` is mode 0700, owned by root, set by a `tmpfiles.d` entry
  of the package. Outside the agent's unit, only root reaches a mount.
- A `Dn` that is, or lies below, a symbolic link root does not own is refused, and nothing
  is written (decision 37). `AssertPathIsSymbolicLink=!Dn` fails the mount, and with it the
  agent's start, when `Dn` is replaced by a symbolic link after the unit was written. A
  mount unit written before release 0.8.6 does not have that line until `nobby paths add`,
  `nobby paths remove` or `nobby user set` writes the agent's mounts again.
- Without `AssertPathIsDirectory=`, systemd creates a missing `Dn`, empty and owned by root,
  and the agent starts with empty state. With it, the agent's start fails with the result
  `dependency`.
- Stopping a mount unit stops the agent's unit. `nobby remove` removes the agent's mount
  units after it stops the agent.
- Where the agent's user can already read the code and write the state paths, no mount is
  made.
- `adopt` starts the mount units and reads each mount back from `/proc/self/mountinfo`. On a
  filesystem that does not support an ID-mapped mount, `mount` either fails or makes the
  bind mount without the mapping and reports success (decision 31). In both cases `adopt`
  removes the mount units, writes no unit for the agent, and names two options: `--copy`,
  and `--user P`. The user it created stays.
- Stopping and restoring mounts ([#91](https://github.com/dendrobates/nobby-agents-harness/issues/91), decision 34). Through commit `324f09f` the
  result of stopping a mount, and of each step that put earlier mounts back, was not read.
  - A mount unit is deleted only when, after `systemctl stop`, its mount is confirmed gone:
    its mount point is read from the unit (`Where=`) and `/proc/self/mountinfo` has no mount
    there. A unit whose mount is still there is kept, so that systemd has a unit of every
    mount it has. A process with a file open under the mount point keeps the mount. A unit
    that states no mount point, and mount information that cannot be read, keep the unit
    too: what was not read is not taken as a stopped mount. The message says which of the
    three it was.
  - A mount that systemd reports as started is compared with its unit (`idmap.check()`): it
    is ID-mapped, it is of the source (same device and inode), and the owner and group the
    unit maps appear through it as the agent's UID and GID. A difference is a failed start.
    This detects a mount point that still had an earlier mount.
  - A mount unit that is deleted gets `systemctl reset-failed`: one whose start failed stays
    loaded in the failed state after its file is gone, and `systemctl --failed` lists it
    until a reboot.
  - `nobby paths` and `nobby user set` replace an agent's mounts. When an earlier mount does
    not stop, they write and start no new mount, start the others again and change nothing.
  - When a later step fails, the earlier mount units are written again, systemd reloads, and
    each is started and compared (`idmap.restore()`). An earlier unit that does not have the
    form `nobby` writes cannot be compared, and counts as not restored. Every step is tried
    and each failure is printed under "Not restored:". "The unit and its mount units are as they were" is printed
    only when none failed, and only then is the agent restarted. Otherwise the agent and
    its timer are left stopped. The result document has `not_restored`, an array of
    sentences.
  - The write of the agent's unit is inside the part that is put back: any exception after
    the earlier mounts are removed runs the restore.
  - `nobby remove` with a mount that does not stop removes the agent's unit, timer, drop-ins,
    tokens and the other mount units, keeps that mount unit, names it, and exits with status
    1. The result document has `mounts_left` and the failed step `stop_mounts`.
    `sudo nobby remove NAME` again removes the unit once its mount stops.
  - `nobby adopt` names a mount unit it could not stop after a mount failed.
- `UID_P` and `GID_P` are the owner and the group of `Dn` itself, not of whoever ran the
  command (decision 29). A `Dn` may be a file; its mount unit has `AssertPathExists=`.
- A mount maps one UID and one GID. The kernel refuses, through the mount, a write to an
  entry whose owner or group is not mapped. `adopt` counts those entries and prints the
  first of them before the confirmation (decision 30).
- `--copy` copies the code under `/usr/local/share/nobby-agents`, as before, and runs it as
  the agent's own user. `--in-place` is accepted and selects the default.
- Amended 2026-12-23 (`agent-removal.md`, decision 8): `nobby new` creates
  `/usr/local/share/nobby-agents/AGENT` and the program in it with mode 0750, the owner as
  before (the person who ran `sudo`, else root) and the group of the agent's user. Through
  release 0.8.6.1 both had mode 0755, and with a Unix user for each agent every agent read
  the code of every agent `nobby new` created. A directory an earlier release created is
  not changed, and `nobby check` prints a note for it with the two commands that set it.
- POSIX ACLs on the person's directories were tried and rejected: both tested agents perform
  operations that require file ownership (`trials/agent-identity.md`).

## Identification of the calling agent by its unit

A harness service identifies its peer when it accepts a connection, before it reads a
request.

| Transport | Lookup |
|---|---|
| Unix domain socket | `SO_PEERPIDFD`; the cgroup from `/proc/PID/cgroup` of that process, read while the pidfd is held |
| Loopback TCP | `NETLINK_SOCK_DIAG`: one exact `SOCK_DIAG_BY_FAMILY` request for the peer's socket, by the connection's two addresses and ports. Its attribute `INET_DIAG_CGROUP_ID` is the inode number of the cgroup's directory under `/sys/fs/cgroup` |

- The peer's unit is the first component of the cgroup path that ends in `.service`.
- The peer is the agent NAME when that component is `agent-NAME.service`. A unit under
  `user@UID.service` is never an agent: its first such component is `user@UID.service`.
- A descendant cgroup of the unit is the unit. An agent with `Delegate=yes` stays identified.
- The peer is also the agent NAME in the two transient units of `sudo nobby run NAME`:
  `agent-NAME.run-ID.service`, which runs the unit's own command, and
  `agent-NAME.cmd-ID.service`, which runs `-- COMMAND`. ID is 16 hex digits, new for each
  run. `peer.manual()` separates the two from a unit file named that way. Only root
  creates a system unit, so the name is not forgeable by an agent.
- A command of `sudo nobby exec NAME` is a process of `agent-NAME.service`: `nobby exec`
  writes the command's PID into `cgroup.procs` of the cgroup of the agent's process before
  it starts `nsenter`. When the write fails, nothing is run.
- A lookup that fails, or finds no socket, is a refusal.
- A connection is attributed to the unit that created its socket. See "Not enforced".
- The invocation ID of the peer's unit is the extended attribute `user.invocation_id` of the
  unit's cgroup directory.
- Each service that looks up a TCP peer adds `AF_NETLINK` to `RestrictAddressFamilies=`.
- The lookup is one module, `nobby_harness/peer.py`. A shared service written in another
  language makes the same lookup; it is part of the socket interface in `design/services.md`.

## Changes to each service

Each change is made in two steps. In the step for the service, the unit lookup is added and
becomes the only thing the service trusts: the socket's path, the token or the loopback
address then identifies nobody, and stays as the form an installed agent's unit names.
That form is removed, with `nobby upgrade`, which rewrites the units, in
[#73](https://github.com/dendrobates/nobby-agents-harness/issues/73) and not in a step of
this note (decision 24). The table is the form decided for it.
A service for which a run fails keeps its mechanism, and this note is amended with the
reason.

| Service | Removed | After removal |
|---|---|---|
| Shared service | One socket and directory per agent; the group `nobby-callers` | One socket, `/run/nobby-agents-harness/services/<name>/socket`, mode 0666. A peer whose agent is not listed for the service in `/etc/nobby-agents/services.conf` receives `denied`. The unit grant is `--ro-try /run/nobby-agents-harness/services/<name>` |
| `nobby-key-proxy.service` | The token, the file `tokens`, `nobby keys grant --show`, `nobby keys revoke` of tokens | A grant is a line of the section `[grants]` in `/etc/nobby-agents/key-proxy.conf`: `AGENT = SERVICE...`. The agent's client is given the key prefix of that model service followed by `nobby`, which is not a secret. A request from a unit with no grant for the model service is answered 403. A connection from a peer that is not an agent unit with a grant is closed when it is accepted. The limit on open connections is for each agent, counted from accept, under a total for all agents ([#4](https://github.com/dendrobates/nobby-agents-harness/issues/4)) |
| `nobby-host-proxy.service` | One listener and one `127.0.1.N` address per agent | One listener, `127.0.0.1:PORT`. The egress allowlist of `agent-NAME.service` is `/etc/nobby-agents/hosts/NAME.conf`; that of `nobby-telemetry-proxy.service` is `nobby-telemetry.conf`. The key `address` is ignored. The drop-in of every agent with an egress allowlist has the same `IPAddressAllow=` |
| `nobby-telemetry-proxy.service`, `harness.sock` | Nothing in this note's steps | Unchanged: directory 0700, a peer with UID 0. With [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13): directory 0755, socket 0666; accepted: a peer with UID 0, or a peer whose unit is `nobby-key-proxy.service` or `nobby-host-proxy.service` |

Spans from `nobby-key-proxy.service` and `nobby-host-proxy.service`
([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)) take the agent's name
and the run's trace id from the same lookup that authorizes the request.

## Verification of `gen_ai.agent.name` on TCP port 4318

"Installed agent" means that a unit file `agent-NAME.service` exists in
`/etc/systemd/system`, `/run/systemd/system` or `/usr/lib/systemd/system`.

| Peer | `gen_ai.agent.name` in the request | Result |
|---|---|---|
| `agent-NAME.service` | NAME on every attribute list that has the key | 200 |
| `agent-NAME.service` | Absent | 200. The journald entry has `NOBBY_AGENT=NAME` |
| `agent-NAME.service` | Any other value | 400 |
| Not an agent unit | The name of an installed agent | 400 |
| Not an agent unit | Absent, or a name that is not an installed agent | 200. The journald entry has no `NOBBY_UNIT` |

- A journald entry for a span from an agent unit has `NOBBY_UNIT=agent-NAME.service`. For a
  manual run it has the transient unit's name.
- The forwarded request body is unchanged (decision 32, reversed in release 0.8.6 by
  `span-context.md`).
- The check reads every attribute whose key is written to the journald field of
  `gen_ai.agent.name`: the proxy converts a key to upper case and each character other than
  an ASCII letter or digit to `_`, so `GEN_AI_AGENT_NAME` and `gen_ai-agent.name` are read
  as well. A value that is not a string is another value.
- When the lookup of a connection's peer fails, every request on that connection is answered
  503 and counted in a journald entry with `NOBBY_TELEMETRY=unidentified` and
  `NOBBY_UNIDENTIFIED_COUNT`, at most every 60 s.
- At start the service looks up one connection of its own. When that fails it exits with
  status 4, and the unit is `failed` and is not restarted. A unit that could identify no
  sender would answer every request 503 and report it only in journald.
- `nobby telemetry list` and `nobby check` print the number of requests rejected and
  refused. `nobby check` exits with status 1 for an agent unit whose
  `Environment=NOBBY_AGENT=` differs from its NAME.
- The name on an agent's spans must be the NAME of its unit. A unit whose
  `Environment=NOBBY_AGENT=` differs has its spans rejected.
- Rejections are reported in journald entries with `NOBBY_TELEMETRY=rejected`,
  `NOBBY_REJECTED_UNIT`, `NOBBY_REJECTED_NAME` and `NOBBY_REJECTED_COUNT`: one entry for each
  distinct unit and name pair, at most every 60 s, at most 16 pairs per interval, and one
  entry with the count of the rest.
- The check applies to traces, logs and metrics, in OTLP/JSON and OTLP/protobuf. The check
  for `nobby.source` (`design/run-span.md`) applies to the same requests.
- OTLP/protobuf is read by `nobby_harness/otlp_protobuf.py`, standard library only. It reads
  the key of every attribute in every attribute list of an export request, and the string
  value of the two keys that are checked. It builds no message and has no encoder. It follows
  the fixed depth of the OTLP schema, is bounded by the 4 MiB request limit, and a body it
  cannot read is answered 400. This amends decision 6 of `design/telemetry-delivery.md`.
- In OTLP/protobuf the key is compared without case and surrounding whitespace. An attribute
  with a checked key that has more than one key field or more than one value is answered
  400: a parser that keeps the last one would read another value.
- A JSON body of logs or metrics that does not parse is answered 400. Release 0.8.3 answered
  it 200 and forwarded it.
- Not read: a key inside a map value, and an attribute list in a field that a version of
  OTLP later than 1.44.0 adds. `tests/test_otlp_protobuf.py` compares the fields read with
  the descriptors of `python3-opentelemetry-proto` where that package is installed.

## Commands

| Command | Effect |
|---|---|
| `sudo nobby new NAME [--user USER]` | Creates the agent with a user of its own, or as USER |
| `sudo nobby adopt NAME [--user USER] [--copy] -- COMMAND` | Adopts in place as the agent's own user. `--copy`: from a copy |
| `sudo nobby user set AGENT [--user USER] [--yes]` | For an agent adopted in place: also removes its mount units and writes, starts and reads back those for the new user, and sets the unit's lines for them; with the owner of its directories as USER, none is needed and the unit is as release 0.8.3 wrote it. Changes the user of one agent, after a confirmation: creates `_nobby-agent-AGENT` or takes USER; stops the unit and its timer; changes the group of `/etc/nobby-agents/AGENT`, the group of a copy made by `adopt --copy` and the owner of `requests/`; replaces the 0.8.3 `tmpfiles.d` line of a shared service the unit grants (decision 26); rewrites `User=` and `Group=`; starts what it stopped. `--user nobby-agents` sets the user of release 0.8.3 again. |
| `nobby user list` | Each agent, its user, and the agents that share a user; each user the harness created whose agent was removed |
| `sudo nobby upgrade AGENT`, `sudo nobby upgrade --all` | Not built: [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73). Brings a unit written by an earlier release to the current one: the steps of `nobby user set AGENT`, and the unit's service grants, key-proxy grant and egress drop-in |
| `sudo nobby remove AGENT [--purge]` | Never deletes the agent's user or its `sysusers.d` file, and says so (decision 17) |
| `nobby check` | Reports: a user that holds more than one agent, as a `note` (decision 27); a unit that names no user or a user the machine does not have; a `requests/` directory whose owner is not the unit's `User=`; a state directory with access for other users under a state root they can pass; a shared service with the 0.8.3 `tmpfiles.d` line that serves an agent with a user of its own. With [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73): a unit that `nobby upgrade` would change |

- `nobby user set` and `nobby upgrade` change a unit the harness wrote. For a unit written by
  hand they print the lines and change nothing.
- Both list each `--rw` path of the unit outside its state directory with its owner, and do
  not change it. A unit that grants `/var/lib/nobby-agents/harness` writes the usage logs of
  `claude_call.py` or `local_call.py`; the command says that the agent loses that access with
  a user of its own.
- A failure before the unit is started puts back the unit, the settings directory, the copy
  and `requests/`, and starts what was running. The user that was created, the mode of the
  state root and a replaced `tmpfiles.d` line are not put back: each is a state the current
  release creates, and none stops an agent of release 0.8.3. When the unit does not start
  as the new user, the unit keeps it and the command prints the one that sets the earlier
  user again.
- `nobby user set` refuses while a transient unit of `nobby run AGENT` is running, and when
  a drop-in of the unit sets `User=`.
- An upgrade of the package changes no agent.
- An agent created only for a short time, under a generated name, leaves one user for each
  name. systemd's `DynamicUser=` is the mechanism for that case and is not used: no such
  agent exists yet. The harness identifies an agent by its unit, so `DynamicUser=` would
  need no change to the services.

## Packaging

- No new dependency. `systemd-sysusers` is in `systemd`; ID-mapped mounts need `mount` from
  `util-linux` 2.39 or later.
- `postinst` creates no agent user and no group `nobby-callers`.
- `postrm purge` removes each `/etc/sysusers.d/_nobby-agent-*.conf`. It removes no user, no
  agent unit and no agent state.

## Not enforced

- **Agents of one user.** The kernel separates nothing between them. They are separated by
  the sandbox, and identified by unit.
- **An agent whose user is a person's** (`--user P`). The person's other processes are not
  the agent to any harness service, and they own the agent's files.
- **A socket passed from one unit to another.** A connection is attributed to the unit whose
  process created the socket, at accept and afterwards, whichever process sends on it. An
  agent that passes a connected socket to another process gives that process its identity
  for that connection. Both processes must cooperate, and the first could forward the
  request itself.
- **A host with another program on TCP port 4318**
  ([#60](https://github.com/dendrobates/nobby-agents-harness/issues/60)). That program looks
  up no peer: no name is verified, and the run span arrives without `nobby.source`. The
  supported arrangement is that program on another port and
  `sudo nobby telemetry export NAME --address URL`.
- **An agent run as a user unit.** It is not identified, and receives nothing from the key
  proxy, the egress proxy or a shared service.
- **A process that is not in a unit.** The key proxy and a shared service refuse it.
- **`nobby exec` run by the agent's user without root.** That user cannot write into the
  unit's cgroup. The command stays in the caller's cgroup: it is not identified as the
  agent, and the unit's `MemoryMax=` and `IPAddressDeny=` do not apply to it.
- **A command of `sudo nobby exec` is the agent to every harness service.** It receives
  what the agent receives. The journal entry of `nobby exec` records who ran it.
- **The usage logs and the Claude Code credentials in the home of `nobby-agents`.** Agents
  that use them stay in that user and can each read and overwrite them.
- **Pending approval requests between agents of one user.** `libexec/sandbox` does not hide
  the approvals root.

- The comparison of a started mount reads the mount point and the source once, after the
  start. A mount replaced later is not detected.
- On a machine where `root` cannot read `/proc/self/mountinfo`, no mount unit is deleted:
  `nobby remove` then exits with status 1 for every agent adopted in place, and `nobby paths`
  and `nobby user set` change no agent that has a mount. No such machine is known.
- The restore does not put back a mount of a source that no longer exists: its start fails
  and is reported.

- The user is read when a command runs. A drop-in written after that is not seen until the
  next command. Between a change of a file and `systemctl daemon-reload`, the answer is the
  user of the loaded unit, and the difference from the file is printed.
- **A directory above a mapped path that is replaced by a symbolic link after adoption**
  ([#107](https://github.com/dendrobates/nobby-agents-harness/issues/107)). The owner of a granted directory owns the directories between their home and it.
  When the mount unit next starts, systemd resolves the link and mounts what it leads to;
  no harness code runs then, and `AssertPathIsSymbolicLink=` examines the last component
  only. The mount maps the original owner's UID, so through it the agent has, of another
  user's directory, what the mode gives every user: on Ubuntu 26.10, with the last
  component replaced and no assertion, it listed the directory and read a file of mode
  0644 below a home of mode 0700, and could not read a file of mode 0600 or create a file.
  `nobby check` does not report it.
- `nobby adopt` and `nobby new` write `User=` in the unit file and do not look for a drop-in
  of `service.d` or `agent-.service.d` that would override it. `nobby check` reports the
  difference afterwards.

## Not implemented

- An external identifier for an agent, such as a directory's object ID: an optional
  `Environment=NOBBY_AGENT_ID=VALUE` in the agent unit, sent as `gen_ai.agent.id` on the run
  span.
- Tokens for an agent's identity in an external directory: a shared service outside the
  sandbox that holds the credential.
- The attributes of decision 5 of `design/run-span.md` on every span of an agent
  ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)). The peer's unit is
  available to the telemetry proxy as of this design; [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43) needs the proxy to rewrite requests.
- A journald entry for a span received as OTLP/protobuf
  ([#66](https://github.com/dendrobates/nobby-agents-harness/issues/66)).
- `nobby services add` creating its user from a `sysusers.d` file
  ([#64](https://github.com/dendrobates/nobby-agents-harness/issues/64)).

## Design decisions

2026-12-09:

1. A static Unix user for each agent, created by the harness by default; any existing NSS
   user with `--user`. `DynamicUser=yes` was rejected: its UID does not exist while the unit
   is stopped, so files outside `StateDirectory=` have no stable owner, and a directory cannot
   supply it.
2. An agent's identity is not derived from its user's name, and the harness never assumes it
   allocated a UID. A host may take its users from an external directory.

2026-12-10:

3. The default user is `_nobby-agent-NAME`. It is readable in `ps` and `ls -l`, at the cost of
   an 18-character limit on NAME that `--user` lifts. The underscore was added on 2026-12-11,
   before any release created such a user: Debian Policy 9.2.1 recommends it for a system
   user, so that the name cannot be a local account's. The users the package creates
   (`nobby-agents`, `nobby-approvals`, `nobby-svc-NAME`) are in released versions and keep
   their names.
4. The user is created from a `sysusers.d` file. It is not Debian-specific, and the file
   records which users the harness created.
5. A user may hold more than one agent. Agents that share credentials rewritten on refresh
   require it, and every agent of 0.8.3 is in that case.
6. An agent adopted in place runs as its own user through an ID-mapped mount. OpenClaw and
   Hermes Agent are adopted in place; without this they would get no UID of their own.
7. The calling agent is identified by the peer's unit, not by its UID. The unit is exact for
   agents that share a user and needs no record of which agents a UID holds.
8. The state path is unchanged; the parent is 0751 and each state directory 0700.
9. On TCP port 4318 a name from an agent unit must match the unit, and a peer that is not an
   agent unit may not use an installed agent's name. Development from a shell keeps working,
   and no installed agent can be impersonated. Every rejection is reported.
10. The telemetry proxy reads OTLP/protobuf to apply the same checks. Without it the other
    encoding bypasses verification. The cost is a hand-written decoder of agent-supplied
    bytes in the process that holds the backend's API key. Confirmed 2026-12-12 against
    `python3-opentelemetry-proto`, which Ubuntu 26.04 and 26.10 package: `python3-protobuf`
    there has no compiled parser and builds every message as an object. One 4 MiB request of
    2.1 million empty spans took 1.46 GB and 4.9 s, and eight at once under `MemoryMax=256M`
    ended in an OOM kill; the decoder here read the same request in 0.3 s with no memory
    beyond the body, and the service answered eight at once in 2 s with a memory peak
    under 50 MB (`trials/agent-identity.md`). The library with one request decoded at a
    time and a limit near 2 GB was the alternative. The decoder reads keys only and is about
    120 lines; an encoder, which
    [#43](https://github.com/dendrobates/nobby-agents-harness/issues/43) and
    [#66](https://github.com/dendrobates/nobby-agents-harness/issues/66) need, is not part of
    it. A bug in it that accepts a request leaves that request as release 0.8.3 treated
    every protobuf request: forwarded unverified.
11. Approvals: the owner of `requests/` follows the unit's `User=`. Nothing else changes.
12. The package upgrade changes no agent. `postinst` cannot know which agents must share a
    user, and must not restart agents.
13. The usage logs and the shared Claude Code credentials are out of scope.

2026-12-11:

14. The unit is the only identification. The socket per agent, the key-proxy token and the
    loopback address per agent are removed, each after its runs pass. This supersedes a
    decision of 2026-12-10 that kept them beside the unit lookup: four mechanisms where one
    is sufficient, and a credential in the agent's files with no function.
15. `nobby adopt` asks no question about mode; `--copy` remains as an option and is the first
    fallback where an ID-mapped mount is not supported.
16. `postinst` creates `/var/lib/nobby-agents` at 0751 on a fresh install.
17. The harness creates users and never deletes one. `nobby remove`, with or without
    `--purge`, leaves the agent's user and its `sysusers.d` file; a new agent of the same
    name gets the user again; package purge deletes no user. This supersedes an earlier
    decision that deleted the user at `remove --purge` under conditions. In the test run
    `systemd-sysusers` gave the UID of a deleted user to the next user created, which then
    owned a file the first had left in a `--rw` directory (`trials/agent-identity.md`). No
    search of the paths the harness knows finds every such file. Debian packages keep their
    system users for this reason, and the administrator has `userdel`.
    Amended 2026-12-23 ([#106](https://github.com/dendrobates/nobby-agents-harness/issues/106)):
    a purge of the package removes the `sysusers.d` files and leaves the users, so after a
    new installation a user the harness created had no record, `nobby user list` gave
    `the owner` for it, and `nobby new` and `nobby adopt` refused its agent's name. A user
    with no file is the harness's when its name is `_nobby-agent-NAME`, its comment is
    `Agent NAME` and its shell is `/usr/sbin/nologin`, which is what the harness writes;
    its home is not compared. `users.create()` writes the file of such a user again, with
    the home the user has. The purge keeps removing every file: a purged package leaves
    none in `/etc`, and a user that exists with no file is the state after any package's
    removal. Creating a user with that name, comment and shell requires root.
    Run as root in one virtual machine each, Ubuntu 26.04.1 (systemd 259.9) and Ubuntu 26.10
    (systemd 261.3), with a test build of commit a5ec024: after `apt-get purge` of the
    packages the user exists and `/etc/sysusers.d` has no file of the harness;
    `systemd-sysusers` exits 0 and leaves the user as it was; after a new installation
    `nobby user list` gives `the harness` for that user and for five more of removed agents;
    `nobby remove AGENT --purge` and `nobby new AGENT` then exit 0, the user's entry is
    unchanged, its file is written again, and the agent runs. Not run: an agent adopted in
    place, and a user whose comment or shell differs.
18. `harness.sock` accepts UID 0 or the units of the key proxy and the egress proxy. Their
    spans keep `nobby.source=harness`. Amended 2026-12-12: this is built with
    [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) and not as a step
    of this note. Neither service sends a span before that issue is built, so the admission
    would have no sender to be tested with, and the socket would be open to every local
    process for no use. Until then `harness.sock` is as release 0.8.3 has it.
19. Two commands: `nobby upgrade` for a unit of an earlier release, `nobby user set` for the
    user alone. Amended 2026-12-12: `nobby upgrade` is built with
    [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73). `nobby user set`
    gives an agent of release 0.8.3 a user of its own without it.
20. The TCP lookup is one exact `sock_diag` request. It returns `INET_DIAG_CGROUP_ID` to an
    unprivileged caller on systemd 259 and 261, and a lookup takes 0.010 ms with 10,000 TCP
    sockets open, where a dump of every socket takes 5 to 7 ms. `peer.py` sends a dump only
    when an exact reply has no cgroup attribute, which no run produced.
21. `sudo nobby run AGENT` and `sudo nobby exec AGENT` are identified as the agent. The
    transient units of `nobby run` are named `agent-NAME.run-ID.service` and
    `agent-NAME.cmd-ID.service`, and the package's drop-in for `agent-*.service` applies to
    both: `libexec/run-agent` passes no `OnSuccess=` or `OnFailure=`. The run span of
    `nobby run AGENT` has `nobby.unit` set to `agent-NAME.service` and
    `nobby.run.trigger` set to `manual`. `nobby run AGENT -- COMMAND` gets no run span.
    `nobby exec`, run by root, writes the command into the cgroup of the agent's process,
    so that the unit's `MemoryMax=` and `IPAddressDeny=` apply and the command stops with
    the unit, and writes one journal entry: the agent, the login and the program, without
    arguments. This was unresolved decision 1. The alternative, a second identity for
    commands run by the owner, would have needed its own rules in every service.
22. A systemd mount unit for each directory creates the ID-mapped mount, written by `nobby
    adopt`, with `AssertPathIsDirectory=` and default dependencies; the agent's unit names
    it in `RequiresMountsFor=`; the parent directory is mode 0700. This was unresolved
    decision 2. systemd 259 and 261 have no ID-mapping option for `BindPaths=`. The
    alternative, a root helper that makes the mount inside the unit and then drops to the
    agent's user, would replace systemd's `User=` with harness code that runs as root at
    every start.
23. Shared services are changed before an agent gets a user of its own (implementation
    step 2). The earlier order left an agent with its own user unable to connect to a
    shared service until the group `nobby-callers` was replaced.
24. The forms an installed agent's unit names are removed in implementation step 10, not in
    the step that adds the unit lookup to a service: one socket per agent, the key proxy's
    tokens, and one loopback address per agent. An upgrade of the package changes no agent,
    and `nobby upgrade` is what rewrites a unit, so an earlier removal would stop every
    installed agent that uses the service. Each of steps 2, 7 and 8 makes the unit the only
    thing its service trusts; the form that stays identifies nobody.
    Amended 2026-12-12: the removal is
    [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73) and not step 10
    of this note. After step 8 the three forms identify nobody, so the removal closes no
    gap. It is the only change of this design that can stop an installed agent: the three
    services are shared by every agent of a machine, and with one agent upgraded and
    another not, each service must serve both forms. How long a service serves the earlier
    form is not decided here; it is the first decision of that issue.
25. The mode of every agent's state directory is 0750, set by `StateDirectoryMode=0750` in a
    drop-in of the package for every agent unit. No unit file carries the line. This amends
    decision 8, which had 0700 in each unit: the group of a state directory is the unit's
    `Group=`, which for an agent with a user of its own has that one member. systemd sets
    the mode of a `StateDirectory=` at every start, and its default is 0755: a run showed that
    the state directory of an agent of release 0.8.3, closed to other users by `nobby new`,
    was 0755 again after its next start, under a state root that every user then passes
    (`trials/agent-identity.md`). A drop-in applies after the unit file, so it decides for a
    unit an earlier release wrote, and no agent's unit file is edited. The alternative, a
    `StateDirectoryMode=` line written into each unit, leaves every unit of an earlier
    release open until its owner runs a command for it.
26. `nobby user set` replaces the `tmpfiles.d` line release 0.8.3 wrote for each shared service
    the unit grants, where the agent's user is not `nobby-agents`, and applies it. That line
    gives the socket directory to the group `nobby-callers`, and an agent whose user is not a
    member cannot start
    ([#69](https://github.com/dendrobates/nobby-agents-harness/issues/69)). The service
    admits a caller by its unit (decision 23), so a directory open to every user admits
    nobody new. The alternative, a refusal that names `nobby services add`, leaves the owner
    a second command for a change that has one correct outcome. `nobby check` reports the
    line when an agent the service serves has a user other than `nobby-agents`.
27. `nobby check` prints a user that runs more than one agent on a line that starts `note`,
    and the exit status does not count it. The setup is valid: it is what release 0.8.3
    installed, and `--user` selects it. A `WRONG` line means that something does not work
    as configured.
28. `nobby user set` does not change the owner of the state directory: systemd gives a
    `StateDirectory=` to the unit's `User=`, recursively, at the unit's next start. A run on
    systemd 259 and 261 showed it for nested directories and files of modes 0644, 0640 and
    0600 (`trials/agent-identity.md`). Until that start the directory stays the earlier
    user's, mode 0750.
29. An ID-mapped mount maps the owner and the group of the path it mounts, read with `stat`,
    not the person who ran `adopt`. The mapping is then correct when an administrator adopts
    another user's agent and when `adopt` is not run through `sudo`. A path that `root` owns
    is never mapped, and `--rw` for one is refused: the mapping would make root's files the
    agent's. The group `root` is not mapped either: the owner's primary group is.
30. A mount maps one UID and one GID, and `adopt` reports the entries under each mapped path
    that have another owner or group. A run showed that the kernel refuses a write through
    the mount to an entry whose group is not mapped, also for its owner
    (`trials/agent-identity.md`). The alternative, a mapping of every GID with the path's
    group and the agent's exchanged, makes more agents work with no action by the owner; no
    run has shown it, and it leaves the same limit for an entry with another owner. It can be
    added later without a change to what this decision writes.
31. Each mount has `nosuid,nodev`, and `adopt` reads each mount back after systemd starts it.
    On ramfs, `mount` made the bind mount with neither the mapping nor those options and the
    mount unit became `active` (`trials/agent-identity.md`): the result of `systemctl start`
    does not show whether a path is mapped.

32. The telemetry proxy forwards a verified request unchanged. The verified unit and the
    name for a span that states none are in the journald entry only. The alternative, a
    resource attribute with the unit added to the forwarded copy, puts the identity where a
    backend's queries are, and it could be added only to OTLP/JSON until the proxy can
    encode OTLP/protobuf: the spans of one agent would then differ by encoding. It is
    reconsidered after step 6
    ([#43](https://github.com/dendrobates/nobby-agents-harness/issues/43)).
    Reversed on 2026-12-21 for release 0.8.6 by decision 1 of `span-context.md`: the
    telemetry proxy adds resource attributes to the request, in both encodings.

2026-12-12:

33. In implementation step 7 the key proxy requires the unit and the token: a request must
    come from the unit of the agent its token was issued to, and the tokens file is the list
    of grants until [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73) writes `[grants]`. Nothing is written for an installed agent. A
    valid token from any other sender is refused from this step on, not from the removal of tokens: until
    it is, a token read from an agent's files is a usable credential. Three arrangements
    that release 0.8.3 served stop with it: the owner running an agent's own program from a
    shell with the agent's settings, a program given a token with `nobby keys grant --show`
    that is not run as `agent-NAME.service`, and two agents with one token. The refusal
    names `sudo nobby exec AGENT -- COMMAND`, and `nobby check` and `nobby keys list` count
    the refusals. An agent has at most 32 connections, counted from accept, under the total
    of 256 ([#4](https://github.com/dendrobates/nobby-agents-harness/issues/4),
    [#70](https://github.com/dendrobates/nobby-agents-harness/issues/70)).

2026-12-22, by the maintainer:

34. Each step of stopping, starting and restoring an agent's ID-mapped mounts is checked, and
    what was not restored is stated ([#91](https://github.com/dendrobates/nobby-agents-harness/issues/91)). `nobby remove`, when a mount does not
    stop, completes the removal, keeps that mount's unit and exits with status 1. The
    alternative was to refuse the removal at that point, when the agent is already stopped
    and its tokens revoked, so that "nothing was changed" would be false.

35. The user and group of an agent are the ones systemd reports for the loaded unit; the
    files are read only when systemd gives no answer, and the output states which
    ([#95](https://github.com/dendrobates/nobby-agents-harness/issues/95)). The alternative was to make `nobby show --json` use the file reader the
    other commands had: every command would agree, and a drop-in outside
    `agent-NAME.service.d` or a unit not reloaded would still be missed. The Unix user is
    what separates one agent from another, and systemd is what assigns it.
36. `nobby paths add`, `nobby paths remove`, `nobby user set` and `nobby approvals on` act
    for the user and group systemd reports, and each reloads systemd. While systemd reports
    `NeedDaemonReload=yes` for the agent's unit, each of them runs `systemctl daemon-reload`
    first and then reads what systemd reports (`users.current()`). With a unit file changed and not yet
    read, systemd reported the user of the earlier file; the command made mounts for it, or
    gave it directories, and after its own reload the agent ran as the user of the changed
    file. The first form of decision 35, commit `4a8f8c6`, reported the pending reload and
    went on. Found by an outside review of commit `082294b`.
    - The second form, commit `363bd34`, refused the command and printed `sudo systemctl
      daemon-reload`. systemd reports `NeedDaemonReload=yes` for every unit of the machine
      after any unit is enabled without a reload, which snapd does when it refreshes a snap:
      measured on systemd 259 and 261 with `systemctl --no-reload enable` of an unrelated
      unit, after which `cron.service` reported it too. The refusal stopped the commands for
      agents nobody had changed, until something reloaded systemd, and its sentence said the
      agent's files had changed. Found in the release checks, in `nobby-desktop`, seconds
      after an adopt.
    - The reload at the start applies nothing that the command's own reload at its end would
      not apply. It happens before the command's question, so it also happens when the owner
      answers no. A reload that fails, or after which systemd still reports
      `NeedDaemonReload=yes`, is refused and nothing is changed.
    - A preview reloads nothing and needs no root. With a reload pending it shows the plan
      for the user systemd reports then; the apply reloads and acts for the user reported
      after that. The plan hash does not cover the agent's user.
    - Where the unit assigns a group with `Group=`, that group and not the user's primary
      group is the one a mount maps and `nobby paths` tests access with
      (`users.resolve_as()`).
    - Not covered: a file that changes between the question to systemd and the command's
      own reload at its end.
37. A path that needs an ID-mapped mount and is, or lies below, a symbolic link root does not
    own is refused by `nobby adopt`, `nobby paths add` and `nobby user set`, preview
    included. The mount is of what the link leads to, and the owner mapped to the agent is
    that directory's: the owner of the link would choose whose files the agent owns. Run on
    Ubuntu 26.10 before the change: a user linked a granted path to another user's
    directory below a home of mode 0700; root's `nobby adopt` exited 0; the agent read that
    user's file of mode 0600 and created a file there, owned on disk by that user. A link
    root owns is accepted: `/home` can be one. A path that needs no mount is not examined:
    the agent has there what its own user has. After a mount starts, `nobby` also fails it
    when its source is not owned by the user the unit maps. Decided 2026-12-22, by the
    maintainer, from an outside review. Not closed: [#107](https://github.com/dendrobates/nobby-agents-harness/issues/107).

## Unresolved design decisions

None.

## Implementation steps

Each step ends with the maintainer's review, and each is run on Ubuntu 26.04 and Ubuntu
26.10.

1. `nobby_harness/peer.py`, and the runs that decide what each later step may remove. Built
   (`trials/agent-identity.md`). No run prevents the removal of a mechanism in steps 2, 7
   or 8. `nobby run` and `nobby exec` are identified as the agent (decision 21).
2. Shared services: the unit check, and no group that admits agents. Built
   (`design/services.md`, decision 11; `trials/agent-identity.md`). This step precedes the
   user of an agent because a shared service's socket admitted the group `nobby-callers`,
   and only `nobby-agents` is a member: an agent with a user of its own could not connect.
3. The user of an agent, in three parts. Built: `sysusers.d`, `nobby new`, `nobby user
   list`, the owner of an approval requests directory, the state root of a fresh install
   (`trials/agent-identity.md`); `nobby adopt --copy`, the message of `nobby remove` and the
   removal of the harness's `sysusers.d` files at package purge; `nobby user set` for an
   agent with a state directory, the state root of an upgraded machine in that command, the
   users section of `nobby check`, and
   [#69](https://github.com/dendrobates/nobby-agents-harness/issues/69). `nobby user set`
   for an agent adopted in place is part of step 4.
4. `nobby adopt` in place with the ID-mapped mount, in two parts. Built: `nobby adopt`, the
   detection of a filesystem that does not support the mount, `nobby remove`, `nobby run`
   and the owner of the Hermes Agent plugin's files; `nobby user set` for an agent adopted in
   place by release 0.8.3, with a turn, a model call and a tool call of OpenClaw and of
   Hermes Agent, the Hermes Agent plugin and an egress allowlist
   (`trials/agent-identity.md`). No run: an agent that updates its own code; a user supplied
   by authd.
5. `nobby-telemetry-proxy.service`: verification on OTLP/JSON, `NOBBY_UNIT`, the `rejected`
   entries. Built for traces (`trials/agent-identity.md`).
6. The OTLP/protobuf decoder; logs and metrics; tests with malformed input. Built
   (`trials/agent-identity.md`).
7. `nobby-key-proxy.service`: the unit check; a grant is required beside the token. Built
   (decision 33; `trials/agent-identity.md`).
8. `nobby-host-proxy.service`: the unit check on each agent's listener. Built: a connection
   at the address of the agent NAME is served from NAME's unit, the address of
   `nobby-telemetry` from `nobby-telemetry-proxy.service`, and every other is answered 403
   (`trials/agent-identity.md`). `nobby telemetry export` no longer sends the test request
   to a backend: `nobby-telemetry-proxy.service` sends it when it starts and writes the
   result to the journal, and the command prints that result.
9. `harness.sock` admission. Not a step of this note: built with
   [#13](https://github.com/dendrobates/nobby-agents-harness/issues/13) (decision 18).
10. In this note, in three parts. Done: the upgrade from the released 0.8.3 package, run on
    both machines, with lintian, remove and purge (`trials/agent-identity.md`;
    [#74](https://github.com/dendrobates/nobby-agents-harness/issues/74)). Done:
    the guides, `threat-model.md` and the statements of `direction.md` about what is built
    ([#75](https://github.com/dendrobates/nobby-agents-harness/issues/75)). Done: the
    five amended design notes, each with the date of its amendment, what it changes and
    the test record. `nobby upgrade` and the removals of decision 24 (one
    socket for a shared service, grants in place of tokens, one listener of the egress
    proxy, the group `nobby-callers` on an upgraded machine) are
    [#73](https://github.com/dendrobates/nobby-agents-harness/issues/73).

## Test coverage

Run on 2026-12-10 in one virtual machine, Ubuntu 26.04.1, systemd 259.9, kernel 7.0.0-44,
ext4, util-linux 2.41.3, harness 0.8.3 (`trials/agent-identity.md`):

- `systemd-sysusers`: a 31-character name accepted and a 32-character name rejected.
- Hermes Agent and OpenClaw, each adopted in place, started as `nobby-agent-NAME`, the name
  before the underscore was added: with POSIX
  ACLs both failed; with an ID-mapped mount both were `active` with no restart for 35 s, and
  every file they created was owned by the person on disk.
- From a transient unit with `User=nobby-telemetry`, `ProtectSystem=strict` and an empty
  `CapabilityBoundingSet=`: the UID and the cgroup of a peer inside `libexec/sandbox`, on
  loopback TCP and on a Unix domain socket; two units of one user told apart; a client in a
  child cgroup of a unit with `Delegate=yes`; a client in no unit.

Run on 2026-12-11 on one physical machine, Ubuntu 26.04.1, systemd 259.9, as a login user:
`user.invocation_id` of a unit's cgroup equals the unit's `InvocationID`.

Run on 2026-12-11 in one virtual machine each, Ubuntu 26.04.1 (systemd 259.9, kernel
7.0.0-48) and Ubuntu 26.10 (systemd 261.3, kernel 7.3.0-11), with the same results:
`peer.of()` from a unit with `ProtectControlGroups=yes` and an empty `CapabilityBoundingSet=`,
for a client inside `libexec/sandbox` on `127.0.0.1`, `::1` and a Unix domain socket; the
invocation ID; a socket passed between units; a client that has exited; a process moved
between child cgroups of a unit with `Delegate=yes`; the cost with 10,000 TCP sockets open.

Run on 2026-12-11 in the same two virtual machines, with the same results: the mount unit of
decision 22 across a reboot.

Run on 2026-12-11 in the same two virtual machines, with the same results, for
implementation steps 3 to 5 (`trials/agent-identity.md`): the user of an agent, `nobby user
set`, `nobby adopt` in place with ID-mapped mounts, and the telemetry proxy's check of
`gen_ai.agent.name` from an agent's unit, from the two transient units of `nobby run`, from
a shell and from a system unit that is no agent's, with the entries for rejected requests,
the export of accepted requests unchanged, and the unit without `AF_NETLINK`. On Ubuntu
26.04.1, Hermes Agent and OpenClaw through mount units, and Hermes Agent's plugin with the
check.

Run on 2026-12-12 in the same two virtual machines, with the same results, for
implementation step 6 (`trials/agent-identity.md`): the checks on OTLP/protobuf traces, logs
and metrics and on OTLP/JSON logs and metrics, with requests encoded by the test program and
with the OpenTelemetry SDK and OTLP/HTTP exporter that Ubuntu packages, versions 1.39.1 and
1.44.0; the cost of the decoder on 4 MiB requests; and the decoder's fields against the
descriptors of `python3-opentelemetry-proto`.

Run on 2026-12-12 in the same two virtual machines, with the same results, for
implementation step 7 (`trials/agent-identity.md`): the key proxy with a mock model service,
from an agent's unit with its own token, another agent's and none, from `nobby run`, from a
shell and from a system unit that is no agent's; the limit of connections for each agent;
1,100 calls per second with 64 clients in four agents; the unit without `AF_NETLINK`. On
Ubuntu 26.04.1, a turn of Hermes Agent and of OpenClaw through the key proxy with the tokens
release 0.8.3 gave them.

Run on 2026-12-12 in the same two virtual machines, with the same results, for
implementation step 8 (`trials/agent-identity.md`): the egress proxy with a mock host, from
an agent's unit, from `nobby run`, from the unit of another agent, from a shell and from a
system unit that is no agent's; 512 tunnels held open as shipped and 1,256 with the settings
raised; 1,600 to 2,000 tunnels opened per second with 64 clients in four agents; the unit
without `AF_NETLINK`; and `nobby telemetry export` with the test request sent by the
telemetry proxy, to a mock backend through the egress proxy. On Ubuntu 26.04.1, a turn of
Hermes Agent, and the export to a remote backend with a key it accepted.

Run on 2026-12-12 in two new virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10, with the
same results (`trials/agent-identity.md`): release 0.8.3 installed from its package files, a
machine set up with its commands (three agents, the key proxy, an egress allowlist, a shared
service, telemetry export), the upgrade to a test build, and the same runs of every agent
after the upgrade, after a restart of each service and after a reboot, with every unit and
settings file unchanged; then `nobby user set`, lintian, `apt-get remove` and `apt-get
purge`.

Not tested:

- `nobby exec` in an agent with `Delegate=yes` on Ubuntu 26.10.
- A kernel without `SO_PEERPIDFD`.
- A user supplied by authd in `User=`, at boot and with the identity provider unreachable.
- A home directory on its own filesystem, on a network filesystem, or supplied by authd,
  with the mount unit of decision 22.
- The run span sent for a start that failed on its dependency.
- A request answered 503 by the running telemetry proxy, and OpenClaw's and Claude Code's
  own spans with the check.
- OTLP/protobuf from an OpenTelemetry SDK other than the Python SDK that Ubuntu packages.
- arm64.
