# Confinement baseline: empty `/run`, PID, IPC, UTS and cgroup namespaces, sandbox probe

Status: built, released as 0.3.0 on 2026-11-15. Decided by the maintainer 2026-11-15.
Programs: `libexec/sandbox`, `libexec/sandbox-probe`. This note was rewritten on 2026-12-09;
the test results are unchanged, and the original proposal is in the history of this file.

The baseline applies to every agent whose unit runs `libexec/sandbox`. It requires no change
to an agent's code. An agent that needs a removed path declares it in its unit.

## Problem statement

Before 0.3.0 an agent in the sandbox could:

- reach every socket under `/run`, including the system D-Bus socket;
- see the host's processes;
- connect to every port on `127.0.0.1`;
- make any system call.

The baseline removes the first two. The last two are under "Threats not mitigated".

## `/run`

`libexec/sandbox` replaces `/run` with an empty read-only directory, as it does `/home` and
`/srv`. It then adds back:

| Path | Condition |
|---|---|
| `$CREDENTIALS_DIRECTORY` | Always. The agent's systemd credentials |
| The target of `/etc/resolv.conf` | When `/etc/resolv.conf` is a symlink into `/run`, as on Ubuntu (`/run/systemd/resolve/`). That one file, read-only. Not its directory, which has the resolver's sockets |
| The user systemd manager's sockets | With `--systemd` |
| Any other path | `--ro PATH` or `--rw PATH` in the unit. Options apply in order |

Removed from the agent's view:

- The system D-Bus socket.
- journald's sockets. The unit's standard output and standard error still reach the journal.
  A program that calls `syslog()` or writes to the journal socket does not.
- The sockets of every other daemon: a container runtime, a database, a print server.
- Name service lookups that use a socket under `/run`. `/etc/passwd` and `/etc/group` are
  unaffected.

## Namespaces

| Namespace | Unshared | Effect |
|---|---|---|
| Mount, user | Before 0.3.0 | Unchanged |
| PID | Yes, unless `--host-pids` or `--systemd` | The agent sees its own processes. bubblewrap is PID 1 and reaps orphans |
| IPC | Yes | No System V IPC or POSIX message queues shared with the host |
| UTS | Yes | The agent cannot read or set the host's hostname |
| cgroup | Yes, unless `--cgroup` | The agent sees its own cgroup as the root |
| Network | No | Egress is limited by an egress allowlist, not a network namespace (`private-network.md`, since 0.8.1) |

`--systemd` keeps the host's PID namespace, because an agent that uses the user's systemd
manager cannot have its own (`direction.md`). `--host-pids` keeps the host's PID namespace
without `--systemd`, and changes nothing else.

## Model sign-in

- `/home` is empty in the sandbox, so the owner's Claude sign-in is not readable unless a
  unit grants it.
- The service user has its own sign-in under the state root. A unit that calls Claude grants
  it with two `--rw` options (`examples/gmail`).

`sandbox-probe` prints which sign-in directories the agent can read and whether each is
under `/home`.

## Agent code

Code under `/usr/share` or `/usr/local/share` is read-only in the sandbox. It is writable
only when a unit grants it with `--rw`, or when it is inside a directory granted with
`--rw`. `libexec/sandbox` does not reject that (decision 4). `sandbox-probe` reports it.

## `sandbox-probe` output lines

| Line | Meaning |
|---|---|
| One line per entry under `/run`, to depth 2 | Type and access |
| `system-bus reachable`, `system-bus not reachable` | The system D-Bus socket |
| `processes N pid1 NAME` | Number of visible processes and the name of PID 1 |
| `signin PATH r\|rw home\|not-home`, or `signin none` | Each readable Claude sign-in directory |
| `code read-only PATH`, `CODE WRITABLE PATH`, `code absent PATH` | `$NOBBY_AGENTS_CODE`, and the directory `nobby_harness` is imported from |

The order of the lines does not depend on the locale.

## Threats not mitigated

- **Loopback ports.** The network namespace is shared. Every agent can connect to every
  listener on `127.0.0.1`: a local model server, `nobby-telemetry-proxy.service`, the stub
  resolver, a browser with a remote debugging port.
- **Abstract Unix sockets.** They are in the network namespace, not under `/run`.
- **System calls.** There is no seccomp filter.
- **The shared model sign-in.** Every agent that calls Claude can read and write the service
  user's sign-in.
- **Shared grants.** Two agents that are both granted `--rw` on the harness's usage logs can
  each change the other's lines.
- **Grants in the unit.** An agent granted the system D-Bus socket, as the watcher example
  is, can make any system bus call the service user is permitted.
- **A unit that does not run `libexec/sandbox`.** The baseline does not apply. `sandbox-probe`
  shows it.

## Design decisions (2026-11-15)

1. The baseline is on for every agent. An agent that needs a path back declares it in its
   unit.
2. `--host-pids` keeps the host's PID namespace, and `--systemd` implies it.
3. The resolver configuration file is added back without an option. Otherwise every agent
   that uses the network would need the same line.
4. Writable code is reported by `sandbox-probe`, not rejected by `libexec/sandbox`.
5. No seccomp filter in this step. The system calls of a model CLI and of a browser are not
   known.

## Implementation steps

1. The new lines of `sandbox-probe`, with a test for each. Built.
2. `libexec/sandbox`: empty `/run` and the resolver configuration file. Built.
3. `libexec/sandbox`: the namespaces and `--host-pids`. Built.
4. The examples, `README.md`, `direction.md` and the changelog. Built. The watcher example's
   unit grants the system D-Bus socket.
5. On one physical machine: `sandbox-probe` for each agent before and after, and one run of
   each agent. Done.

The tests of `sandbox-probe` run it outside a sandbox, against directories created for the
test. The tests of `libexec/sandbox` run bubblewrap with `sandbox-probe` as the command. Where
bubblewrap cannot create a user namespace, a test prints that it was skipped and that
nothing was verified. It does not pass.

## Test results (2026-11-15)

In a container, with bwrap 0.9.0 on Ubuntu 24.04, no AppArmor and no systemd, as root and as an
unprivileged user:

- Inside the sandbox `/run` holds only the parent directories of the resolver configuration file, and
  nothing can be written there.
- The resolver configuration file reads the same inside and cannot be written; its directory shows only that
  file.
- A directory under `/run` added with `--ro` is visible, and only that one. Secrets stored
  under `/run` stay readable.
- The agent sees at most three processes, the first is bwrap, and it cannot signal a process
  outside. Its IPC, UTS and cgroup namespaces are its own; the network namespace is the host's.
- `--host-pids` and `--systemd` give the host's process view, and `--host-pids` changes nothing
  else.

On a real machine, with bwrap 0.11.1 on Ubuntu 26.04, AppArmor and systemd, a test build of this
branch installed, and eight agents:

- Every test file passes as an unprivileged user.
- The probe before and after, for the seven agents that run under the sandbox: about 185
  entries under `/run` are gone for each, the system bus is not reachable, and the agent sees 2
  processes, the first bwrap. Nothing else changed. Sign-ins and code read the same before and
  after: the service user's own sign-in or none, and code read-only.
- A watcher whose unit adds back the system bus socket: `systemctl --failed` works from inside
  the sandbox, in the agent's own PID namespace.
- One real run each. Claude Code completes a call, which also shows that a hostname resolves.
  An agent that uses Google's client library runs without an error. An agent reaches a browser on a
  localhost port.
- One agent failed in its real run for a reason outside the sandbox: a web session it depends
  on was signed out. What it does after that point is not proven.
- The eighth agent is a browser that its owner runs outside the sandbox. The probe showed no
  change for it.
- Found there and fixed: the order of the probe's lines depended on the language setting.
- The release build of 0.3.0, installed over the test build: no unit changed state, and the
  probe and the watcher gave the same results.

## Not tested

- A real machine with Ubuntu 24.04 and its AppArmor profile for bwrap. 24.04 was a container.
- A browser run inside the sandbox.
- That `--systemd` still lets an agent talk to a real user manager. It was tested with two empty
  files in place of the sockets, and no agent on the real machine uses it.
- `--host-pids` through `nobby-run-agent`. The other options passed through it as written.
- Name resolution on a system where `/etc/resolv.conf` is not a symlink into `/run`, or where
  lookups go through a socket instead of the file.
- Why an agent that uses the user's systemd manager cannot have its own PID namespace. This note
  takes it from `direction.md`.
