# The confinement baseline

Status: decided by the maintainer 2026-11-15 (see "Decided"). Built, and run on a real machine
the same day (see "Proven"). Released as 0.3.0 on 2026-11-15.

It covers the roadmap item of the same name in `direction.md`: an empty `/run`, more
namespaces, agents off the owner's model sign-in, read-only code. Everything here is a change to
`libexec/sandbox`, `libexec/sandbox-probe`, the examples and the docs. No agent's code changes.

Written from the repository alone. `direction.md` said a fix for the first three weaknesses "has
been tested and not yet applied". That fix is not in this repository and this note was written
without it. Where the two differ, the tested one decides.

Since this was written: the per-agent manifest and the model broker were removed from the
project's direction on 2026-11-24. Where the text names them, read "not planned". The key proxy
(`key-proxy.md`) now keeps a model key out of an agent. "The roadmap" it cites no longer
exists: `direction.md` lists what is built and what is next.

## What it is for

Before this step `direction.md` listed what an agent could reach inside the sandbox:

- `/run` is visible, so every socket there is reachable.
- The system D-Bus socket is reachable. It is one of those sockets.
- Host processes are visible.
- Every localhost port is open to every agent.
- There is no seccomp filter.

This step closes the first three. The last two stay open and are named under "What this does
not prevent".

## 1. An empty /run

`/run` joins the directories the sandbox replaces with an empty read-only directory, beside `/home` and
`/srv`. Three things are added back:

- **The agent's secrets.** The sandbox already binds `$CREDENTIALS_DIRECTORY` after the
  empty directories. No change.
- **The resolver configuration file.** On Ubuntu `/etc/resolv.conf` is a symlink to a file under
  `/run/systemd/resolve`. With an empty `/run` no agent could resolve a hostname. When the symlink
  points into `/run`, the sandbox adds back that one file, read-only. It does not add back the
  directory, which also holds the resolver's sockets.
- **The user systemd sockets**, only with `--systemd`, as today.

Anything else under `/run` that an agent needs is added by its unit with `--ro` or `--rw`, the
same options as for any other path. Options apply in order, so they work without change.

What an agent loses that it had before:

- The system D-Bus socket.
- journald's sockets. An agent's output still reaches the journal, because the unit's output
  pipes are passed to the process. A program that calls `syslog()` or writes to the journal
  socket itself does not.
- The sockets of every other daemon: a container runtime, a database, a print server.
- Lookup services that answer over a socket in `/run`. Users and groups in `/etc/passwd` and
  `/etc/group` are unaffected, and the service user is there.

## 2. More namespaces

The sandbox unshared the mount and user namespaces before. It adds:

- **PID.** The agent sees only the processes in its own sandbox. bwrap is the first process
  there and collects the ones the agent leaves behind.
- **IPC.** No shared memory or message queues in common with the host.
- **UTS and cgroup.** The agent cannot see or change the host's hostname setting from inside,
  and sees its own cgroup as the root.

Not the network namespace. That is the roadmap's "network default deny" step and needs a way to
grant a host by name first. Since 0.8.1 there is one, and it does not use a network namespace:
`private-network.md`.

One exception. `direction.md` records that an agent that needs the user's systemd manager cannot
have its own PID namespace. So `--systemd` keeps the host's process view, and a new option,
`--host-pids`, does the same for an agent whose owner wants it without `--systemd`.

## 3. The model sign-in

The mechanism was already here and nothing in the sandbox changes for it:

- `/home` is empty inside the sandbox, so the owner's own Claude sign-in is not visible unless a
  unit adds it back.
- The service user has its own sign-in under the state root, and a unit that calls Claude adds
  it with two `--rw` lines (see `examples/gmail`).

What this step adds is a way to see it: the probe prints which sign-in directories the agent can
read and whether each is under `/home`. Moving a machine's agents onto the service user's
sign-in is done on that machine and is not part of this repository.

## 4. Read-only code

Agent code under `/usr/share` or `/usr/local/share` is inside the read-only system view. It is
writable only when a unit adds it with `--rw`, or when the code root is inside a directory a unit
added with `--rw`, such as code kept in the state directory.

The sandbox does not refuse that; where code lives is the owner's decision. The probe prints
`code read-only` or `CODE WRITABLE` for `$NOBBY_AGENTS_CODE` and for the directory the
`nobby_harness` library is imported from.

## The probe

The probe is the proof for every point above, so it changed first. New lines:

- Every entry under `/run`, to depth 2, with type and access, in the form the probe already uses.
- `system-bus reachable` or `system-bus not reachable`.
- `processes N pid1 NAME`: how many processes are visible and the name of process 1.
- `signin PATH r|rw home|not-home` for each Claude sign-in that can be read, or `signin none`.
- `code read-only PATH`, `CODE WRITABLE PATH` or `code absent PATH`, for the two code directories of
  section 4.

Run before and after the change, the two outputs differ in exactly what this note says is
removed. The order of the lines does not depend on the language setting of whoever runs it.

## What this does not prevent

- **Localhost ports.** The network namespace is shared, so every service that listens on
  localhost is reachable by every agent: a local model endpoint, the telemetry collector, the
  stub resolver, a browser that takes remote control on a port, anything else.
- **Abstract sockets.** They belong to the network namespace, not to `/run`. A daemon that
  listens on one is still reachable.
- **System calls.** No seccomp filter.
- **A shared sign-in.** Every agent that calls Claude can read and change the service user's
  sign-in. That ends with the model broker.
- **Agents reading each other through what both are granted.** Two agents that are both given
  `--rw` on the harness's usage logs can each change the other's lines.
- **What a unit adds back.** An agent given the system bus socket, as the watcher example is,
  can make any system bus call the service user is allowed to make.
- **An agent its owner runs outside the sandbox.** The baseline applies to units that call
  `libexec/sandbox`. A unit that does not is unchanged, and the probe shows that.

## Decided, 2026-11-15

1. The baseline is on for every agent, released as 0.3.0, with the changelog stating what an
   agent loses. Fail safe means the default is the closed one. An agent that needs something
   back declares it in its unit, where grants already are.
2. `--host-pids` keeps the host's process view, and `--systemd` implies it.
3. The resolver configuration file is added back without being asked for. Otherwise every agent that uses
   the network would need the same line.
4. Writable code is reported by the probe, not refused by the sandbox. Mechanism, not policy.
5. seccomp stays out of this step. It needs its own note: which calls a model CLI and a browser
   make is not known.

## Build order

Each step stops for review.

1. The probe's new lines, and a test for each. Built.
2. The sandbox: empty `/run` and the resolver configuration file. Built.
3. The sandbox: the namespaces and `--host-pids`. Built.
4. The examples, `README.md` and the weaknesses section of `direction.md`, and the changelog.
   Built. The watcher example's unit adds back the system bus socket.
5. On a real machine, outside this repository: the probe for each agent before and after, and
   one real run of each agent. Done on one machine.

The probe's tests run it outside any sandbox, against directories created for the test. The sandbox's
tests run the real sandbox with the probe as the command. Where bwrap cannot create a user
namespace, as on some build machines, a test prints that it was skipped and that nothing was
proven. It does not pass.

## Proven, 2026-11-15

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

## Not verified

- A real machine with Ubuntu 24.04 and its AppArmor profile for bwrap. 24.04 was a container.
- A browser run inside the sandbox.
- That `--systemd` still lets an agent talk to a real user manager. It was tested with two empty
  files in place of the sockets, and no agent on the real machine uses it.
- `--host-pids` through `nobby-run-agent`. The other options passed through it as written.
- Name resolution on a system where `/etc/resolv.conf` is not a symlink into `/run`, or where
  lookups go through a socket instead of the file.
- Why an agent that uses the user's systemd manager cannot have its own PID namespace. This note
  takes it from `direction.md`.
