# Shared services: declaration, unit and socket interface

Status: built, released in 0.4.0. Decided by the maintainer 2026-11-15, 2026-11-16,
2026-11-20 and 2026-11-23. Modules: `nobby_harness/service.py`,
`nobby_harness/service_cli.py`, `libexec/run-service`, `units/nobby-service@.service`.
Guide for a service's author: `writing-a-service.md`. Example: `examples/echo-service/`.
This note was rewritten on 2026-12-09; the test results are unchanged, and the original
proposal is in the history of this file. Caller identification and socket permissions were
changed on 2026-12-11 (decision 11, `design/agent-identity.md`, implementation step 2).

A shared service is a program that runs outside every agent's sandbox, as its own Unix user,
and that agents call over a Unix domain socket. The other form of shared code, a Python
module in the agent's own process (`nobby_harness.notify`, `nobby_harness.model`), needs no
interface beyond the module and is not specified here.

## Problem statement

The approval service, the first service outside the sandbox, required a function per
directory in `nobby_harness/paths.py`, a Unix user and a group in the package's `postinst`,
its own unit, and four implementation steps. A third party could not have added it. This
design makes a service two files, a declaration and a program, installed in a directory the
harness reads.

## Design rules

1. An agent calls a service by name and operation. It does not learn how the service
   performs the operation.
2. A service that holds a secret or a credential runs outside the sandbox, as its own Unix
   user.
3. An agent reaches a service only when its unit grants the service's socket directory.
4. Installing a service starts nothing. The owner enables it.
5. Adding a service changes no agent's code and no file of the `nobby-agents-harness`
   package.
6. A stopped service returns `unavailable`, which an agent treats as a rejection.

## Declaration file

    [service]
    summary = Sends mail for agents
    exec = /usr/lib/example-mail-send/serve
    private = mail-send
    settings = mail-send

    [ops]
    send = reaches-outside cannot-undo
    draft = leaves-machine

| Key or section | Meaning |
|---|---|
| File name | `<name>.conf` declares the service `<name>`. At most 22 characters: the Unix user is `nobby-svc-<name>`, and a user name has at most 32 |
| `exec` | The program `libexec/run-service` starts |
| `private` | The one secret the unit is granted |
| `settings` | The service's settings file under `/etc/nobby-agents`. A key the service declares `secret` is accepted only in the secret |
| `[ops]` | Each operation and its effects, from the list in `approvals.md`. An operation with no effect has an empty value |

| Declared by | Directory | Precedence |
|---|---|---|
| A package | `/usr/share/nobby-agents-harness/services/` | First |
| The owner | `/usr/local/share/nobby-agents-harness/services/`, writable only by root | Second |

Derived from the name, through `paths.service(kind, ...)`:

| Resource | Value |
|---|---|
| Unix user | `nobby-svc-<name>` |
| State directory | `/var/lib/nobby-agents-harness/services/<name>/`, owned by that user |
| Socket directory | `/run/nobby-agents-harness/services/<name>/` |
| Unit | `nobby-service@<name>.service` |

A declaration cannot name a Unix user, so a service never runs as root or as the agents'
user.

## Unit: `nobby-service@.service`

One template unit for every service. `libexec/run-service` reads the declaration and starts
`exec`. A service ships no unit.

| Property | Value |
|---|---|
| Unix user | `nobby-svc-<name>` |
| Filesystem | Read-only system directories, no home directory |
| Writable paths | The state directory and the socket directory |
| `NoNewPrivileges=` | `yes` |
| Secret | A drop-in written by `nobby services add`, with one `LoadCredential=` line. A template unit cannot read the secret's name from the declaration |
| Restart after failure | After 30 seconds |
| Exit status 2 | Invalid settings. Not restarted |

A service that needs more access gets a drop-in from the owner.

The socket directory is created by `systemd-tmpfiles`, at boot and when `nobby services add`
runs, from a line that command writes in `/etc/tmpfiles.d` (decision 10). Two earlier
mechanisms failed on a physical machine:

| Mechanism | Failure |
|---|---|
| `RuntimeDirectory=` | systemd resets the directory's owner and mode at each start of a process of the unit, which removed the group agents connected through until 0.8.4. systemd also removes the directory when the unit stops, while a running agent still has it bound into its sandbox |
| A command in the unit, run as root before the service, that creates the directory | After a reboot the directory is absent, and systemd fails to set up the unit's mount namespace, which names the path, before it runs any command of the unit |

## Call interface

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'subject': s, 'body': text})
    if r.ok: ...

`service.call` does not raise when the service is stopped, not installed or not granted. It
returns the error `unavailable`.

### Grant

An agent unit grants one service with one sandbox option:

    --ro-try /run/nobby-agents-harness/services/mail-send/scheduler

- `/run` is empty in the sandbox (`design/confinement-baseline.md`), so the agent reaches
  only the socket directories its unit grants.
- `--ro-try` binds the path when it exists and binds nothing when it does not. The directory
  is absent after a boot until the service starts, and on a host where the owner has not
  enabled the service. With `--ro`, `libexec/sandbox` exits when the path is missing, and
  the agent would not run.
- `--ro` still fails on a missing path.

### Caller identification

A service identifies the caller by the systemd unit of the calling process. For each accepted
connection `nobby_harness/peer.py` reads the peer's PID from the kernel (`SO_PEERPIDFD`) and
its cgroup from `/proc/PID/cgroup`; the unit is the first component of that path that ends in
`.service` (`design/agent-identity.md`, "Identification of the calling agent by its unit").

| Peer's unit | Agent |
|---|---|
| `agent-NAME.service`, or a descendant cgroup of it | NAME |
| `agent-NAME.run-ID.service`, `agent-NAME.cmd-ID.service` (`sudo nobby run NAME`) | NAME |
| A command of `sudo nobby exec NAME`, which is a process of `agent-NAME.service` | NAME |
| Any other unit, a user unit, a login session, no unit | None |

A service listens on one socket per agent, in a directory named for the agent:
`/run/nobby-agents-harness/services/<name>/<agent>/socket`. An agent's unit grants only its
own directory. A call is answered only when the peer's agent is the agent of the socket's
directory. Any other peer is answered `denied` before its request is read, and the service
writes one journal line: the peer's unit and the socket's agent.

The agents a service serves are listed by the owner in `/etc/nobby-agents/services.conf`:

    [mail-send]
    agents = scheduler gmail

The service creates a socket for each listed agent and for no other. A grant is therefore in
two places: this file and the agent unit. `nobby check` reports an agent that has one
without the other.

### Socket permissions

- A socket directory is mode 0755 and a socket is mode 0666, both owned by the service's
  Unix user. Any local user can connect; the unit of the caller decides who is answered.
- The `tmpfiles.d` line `nobby services add` writes is
  `d /run/nobby-agents-harness/services/<name> 0755 nobby-svc-<name> nobby-svc-<name> -`.
- Release 0.8.3 and earlier admitted agents through the group `nobby-callers`: the line was
  `2750 nobby-svc-<name> nobby-callers`, a directory 0750 and a socket 0660. On a machine
  upgraded from such a release the group, its member `nobby-agents` and that line stay until
  the owner runs `sudo nobby services add NAME` again. A service started with the earlier
  line sets each agent's directory to 0755, and agents of the user `nobby-agents` connect.
  The unit of an agent of another user fails to start until that command is run: `bwrap`
  cannot read the path its unit grants (`trials/agent-identity.md`). `nobby check` accepts
  both lines.

### Wire format

One request and one reply per connection, each one line of JSON:

    {"op": "send", "args": {...}}
    {"ok": true, "result": {...}}
    {"ok": false, "error": "denied"}

`error` is a code, never a message. A service can be written in any language.

## `nobby_harness.service.run`

    from nobby_harness import service

    SETTINGS = {'smtp_host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    service.run({'send': send}, settings=SETTINGS)

| Property | Behavior |
|---|---|
| Operations | The functions must be exactly the operations in `[ops]`. Otherwise the service does not start |
| Effects | Validated against the fixed list at start. Not used when an agent calls |
| Settings | Parsed and validated against `SETTINGS`. Invalid settings: one line, exit status 2 |
| Request and reply size | 1 MiB each |
| Concurrency | One request at a time |
| Time for a request to arrive | 10 s in all. The connection is then closed with no reply |
| Time limit | 60 s. The agent then receives `timeout`. The function is not interrupted |
| Calls while a function is running | `busy` (decision 9) |
| Rejection | `raise service.Error(CODE)`; the agent receives CODE |
| Any other exception | The agent receives `failed`. No exception message is sent or logged |

## Owner commands

| Command | Effect |
|---|---|
| `nobby services list` | Each declared service, whether its unit is active, and the agents it serves |
| `nobby services add NAME` | Validates the declaration. Creates the Unix user. Writes the `tmpfiles.d` line and creates the socket directory. Writes the drop-in with `LoadCredential=`. Reloads systemd. Prints the remaining steps: the secret to create, the agents to list, the option for each agent unit, the command that enables the unit. Enables and starts nothing |
| `nobby check` | Reports the conditions below |

`nobby check` reports, for services:

- A declaration that does not parse.
- A service with no Unix user, or with no `tmpfiles.d` line for its socket directory.
- A secret that is not granted, does not exist, or is also held by another unit or service.
- An agent listed in `services.conf` without the option in its unit, or the reverse.
- A unit that grants the socket directory with `--ro`.
- A unit that grants another agent's socket directory, the service's whole socket directory,
  or a parent of it. The service answers such a unit `denied` on another agent's socket.

It reads each agent unit with its drop-ins. It does not check for a service that also
listens on a TCP port, or the ownership of a socket directory, a service's program, or the
owner's declaration directory.

A package that ships a service may run `nobby services add` from its `postinst`.

## Guarantees

- A service cannot read an agent's state or another service's secret.
- An agent cannot read a service's state or secret.
- A service is answered `denied` by another service: it is in no agent's unit.
- A process that is not in the unit of the agent a socket was created for is answered
  `denied` on that socket, whatever its Unix user and whether or not it is in a sandbox.
- An owner's declaration cannot replace a package's declaration of the same name.

The harness does not review a service's code. An owner who enables a service trusts it with
its secret and with every request agents send it.

## Threats not mitigated

- **A service that does not make the lookup.** A service written without
  `nobby_harness.service` for release 0.8.3 or earlier takes the agent's name from the socket's
  path. Any local process that reaches the path is then that agent to it.
- **A local process that connects and is denied.** Any local user can connect. Each refusal
  costs the service one lookup and one journal line.
- **A socket passed from an agent to another process.** The connection stays the agent's
  (`design/agent-identity.md`, "Not enforced").
- **A service that also listens on a loopback TCP port.** Every agent can connect to it.
  `nobby check` does not detect it.
- **A service that does not check approvals.** `service.run` validates declared effects at
  start and enforces no approval on a call. A service that requires the owner's approval
  checks the decision itself.
- **Every operation of a granted service.** A grant covers all of a service's operations.
- **Call volume.** The size and time of one call are limited. The number of calls is not.
  One connection is read at a time: an agent that sends each request as slowly as the 10 s
  allow delays every other agent's call by up to 10 s for each. Through release 0.8.5 the
  10 s were a limit for one read, and an agent that sent a byte at a time kept the service
  from every other agent for as long as it sent. A request of nested brackets deeper than
  Python's recursion limit ended the service for every agent; it is now answered
  `bad_request`.
- **A mistyped grant.** `--ro-try` binds nothing for a path that does not exist, whether the
  service is disabled or the path is wrong. `nobby check` detects the wrong path.

## Not implemented

- `libexec/call-service NAME OP`, for an agent in another language
  ([#21](https://github.com/dendrobates/nobby-agents-harness/issues/21)).
- One span per call: service, operation, agent, outcome, duration, error type.
- Socket activation. A call made before a service has created its sockets, or in the 30
  seconds before a failed service restarts, returns `unavailable`.
- Grants per operation.
- A notifier service that holds the notification channel secrets (decision 6, step 4).
- A check in `nobby check` for a service that listens on a TCP port.

Notifications and model calls remain modules in the agent's process. Approval requests
remain files, and `nobby-approval-service.service` keeps its own unit and directories.

## Design decisions

2026-11-15:

1. An agent calls a service over a Unix domain socket under `/run`, granted by path.
2. A service identifies the caller by the socket the request arrived on: one socket per
   agent.
3. The wire format is one line of JSON in each direction, one request per connection.
4. One template unit and one launcher. A service is a declaration and a program.
5. A grant is recorded in the agent unit and in `services.conf`, and `nobby check` compares
   them.
6. The first service is the notifier. Sending mail follows as the first service that
   performs an action (`design/approvals.md`).

2026-11-16:

7. No service's Unix user is a member of `nobby-callers`. Root sets each socket directory's
   group.
8. The grant uses a new sandbox option, `--ro-try`. `--ro` stays strict.

2026-11-20:

9. While a call that exceeded its time limit is still running, every other call returns
   `busy`. A service's functions never run concurrently.

2026-11-23:

10. The socket directory is created by `systemd-tmpfiles`, not by the service's unit. A
    service added before this needs `nobby services add` run once more.

2026-12-11:

11. A service identifies the caller by the systemd unit of the calling process
    (`nobby_harness/peer.py`), and answers only the agent a socket was created for. This
    replaces decisions 2 and 7: the socket's path identifies nobody, and no group admits
    agents. Socket directories are mode 0755 and sockets 0666. One socket per agent remains
    until `nobby upgrade` exists
    ([#73](https://github.com/dendrobates/nobby-agents-harness/issues/73)), because the unit
    of an installed agent grants that path (`design/agent-identity.md`, decision 24).

## Implementation steps

1. `nobby_harness.service`: the declaration and its validation, `call`, `serve`, and
   `paths.service`. Tests with sockets in a temporary directory. Built.
2. The launcher, the template unit, the group and the packaging; then `list`, `add` and the
   checks. Built.
3. `examples/echo-service/` and `writing-a-service.md`, with `--ro-try`. Built. The example
   was started under the template unit on a physical machine; that run found the defect in
   the socket directory that decision 10 corrects.
4. The notifier. Not built.

## Test results

In a container, Ubuntu 24.04, no systemd and no AppArmor, 2026-11-15 and 2026-11-16:

- The tests of the library, the launcher, the sandbox and `nobby-service`, as root and as an
  unprivileged user.
- Through the real sandbox with bwrap: an agent whose unit adds back its own socket directory
  read-only reaches the service, and the service is given that agent's name. The same agent
  cannot reach another agent's socket. An agent granted nothing is answered `unavailable`. A
  running agent reaches the service again after the service restarts, when the directory is kept.
- With a socket directory prepared by root and a service user outside the group: the directories and
  sockets the service makes belong to the group, a member of the group connects, and a user
  outside it, another service's among them, is refused.

On a real machine, Ubuntu 26.04 with AppArmor and systemd, a test build of this branch
installed, 2026-11-16:

- Every test file passes as an unprivileged user.
- The package's install script makes the group `nobby-callers` and adds the agents' user.
- `nobby-service setup` makes the example service's user and writes its drop-in.
  `nobby-service check` reads the machine's real agent units and finds the setup in agreement.
- Before the service has ever started, the example agent runs under systemd and is answered
  `unavailable`. That is what `--ro-try` is for: the directory was not there.
- The template starts the service as its own user under the confinement. Its socket directory and
  socket belong to `nobby-callers`, and the service's user is not a member.
- The example agent, in its sandbox, is answered by both operations: with its own name, which
  it did not state, and with the token from the secret seen and not returned.
- With the service stopped, the agent runs and is answered `unavailable`. With it
  restarted, the agent is answered, and the socket directory is the one from before.
- The template as it is in this repository, installed from a package with no override: the
  service starts, and the example agent is answered by both operations.

On the same machine, 2026-11-23, a test build with the socket directory made by `systemd-tmpfiles`:

- The form before it failed here: on the first start after a restart of the machine, the unit
  could not start, because the directory was gone and the unit could not make it. `--ro-try`
  worked as intended: the agent ran and was answered `unavailable`.
- With this form, after a restart of the machine: the socket directory is there, with the
  service's user, the group `nobby-callers` and the bit that gives that group to what is made
  inside. The enabled unit starts on its own. The example agent is answered by both operations.

In two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10, 2026-12-11 and 2026-12-12
(`trials/agent-identity.md`):

- The caller identified by its unit: an agent's own unit, the transient units of
  `sudo nobby run`, another agent's unit, a process in no agent's unit, and an agent with a
  user of its own.
- The example service set up by release 0.8.3, through an upgrade of the package, a restart
  of the service and a reboot, with the `tmpfiles.d` line of release 0.8.3; and after
  `sudo nobby user set`, which replaces that line.

## Not tested

- A real machine with Ubuntu 24.04.
- A service that holds a real secret or performs an action. The example does neither.
- More than one agent and more than one service on a real machine.
- A service written in a language other than Python.
