# Shared services: what one is and how one is added

Status: decided by the maintainer 2026-11-15 and 2026-11-16 (see "Decided"). Steps 1 to 3 of
the build order are built, and the example service has run under its unit on a real machine
(see "Proven"). Released in 0.4.0.

Since this was written: the per-agent manifest and the model broker were removed from the
project's direction on 2026-11-24. Where the text names them, read "not planned". The key proxy
(`key-proxy.md`) now keeps a model key out of an agent.

## The problem

Agents will need many services: sending mail, writing to a calendar, model calls through a
broker, delivering alerts, storing recordings. Other people will want to add their own.

The rule is already written: an addition is a new file, not an edit to the core. It holds for a
notification channel, which is one file of about twenty lines. It does not hold for a service.
The approval service needed a line per directory in `nobby_harness/paths.py`, a user and a group in
the package's install script, its own unit, and four build steps. Nobody outside the
harness could have added it.

This note defines a service so that adding one is a declared step: a declaration and a program,
in a directory the harness owns.

## The rules

The harness supplies mechanism. The owner supplies policy.

- An agent asks for a service and never learns how it is delivered.
- A service that holds a secret or the means to act runs outside the sandbox, as its own user.
  Agents call in. This is the rule in `direction.md`.
- An agent reaches a service only when its unit grants it, with one line.
- No service runs until the owner turns it on. Installing one starts nothing.
- Adding a service changes no agent's code, no file of the core and no file of the harness
  package.
- Fail safe. A service that is stopped returns nothing, and an agent treats that as a refusal.

## Two forms, and which this note is about

- **A library module in the agent's process.** Notifications and model calls are built this way
  today. It needs no contract beyond a Python module, and it suits a service with no secret of
  its own.
- **A service process outside the sandbox.** The approval service is the first. The rest of this
  note is about this form.

## What a service is

Three things, all found by the service's name:

1. **A declaration.** One settings file in the shared format, read through `nobby_harness.config`.
2. **A program** that answers requests on a socket.
3. **An account and its directories**, created once by a setup command.

### The declaration

    [service]
    summary = Sends mail for agents
    exec = /usr/lib/example-mail-send/serve
    private = mail-send
    settings = mail-send

    [ops]
    send = reaches-outside cannot-undo
    draft = leaves-machine

- The file's name is the service's name: `mail-send.conf` declares `mail-send`. A name holds at
  most 22 characters, because the service's user is named after it and a user name holds 32.
- `exec` is the program to run. `private` names the one secret its unit is granted.
  `settings` names its plain settings file under `/etc/nobby-agents`, if it has one. A setting
  the service declares secret is accepted only in the secret.
- `[ops]` lists the operations an agent may call, each with its effects in the terms `approvals.md`
  defines. An operation with no effect outside the machine lists none. The service that performs
  an action declares what the action does. That is the later form `design/approvals.md` names: the
  agent no longer declares the effect.

Everything else follows from the name, so nothing is declared twice and `paths.py` has one
function, `paths.service(kind, ...)`, not an entry per service:

| What | Where |
|---|---|
| Its user | `nobby-svc-<name>` |
| Its state | `/var/lib/nobby-agents-harness/services/<name>/`, owned by that user |
| Its sockets | `/run/nobby-agents-harness/services/<name>/` |
| Its unit | `nobby-service@<name>.service` |

### Where declarations live

- Shipped by the harness or by another package: `/usr/share/nobby-agents-harness/services/`.
- Added by the owner: `/usr/local/share/nobby-agents-harness/services/`, writable only by root.

These are the same two kinds of place that notification channels use. A declaration from a
package takes precedence over an added one of the same name.

### One unit for every service

The harness ships one template unit, `nobby-service@.service`, and one launcher,
`libexec/run-service`. The launcher reads the declaration and starts `exec`. So a custom service
ships no unit.

The template gives every service the confinement the approval service has today: its own user, a
read-only system, no home, write access to its own state directory and its socket directory only, and
no new privileges. A service that needs more gets a drop-in from the owner, who then sees
exactly what was widened.

Two things the template does in a way that is not the obvious one:

- **The secret.** A template cannot read the name of the secret from the
  declaration. `nobby-service setup` writes a drop-in for the service with that one line.
- **The socket directory.** It is not a directory systemd manages for the unit (`RuntimeDirectory=`),
  and the unit does not create it. `systemd-tmpfiles` creates it, at boot and when
  `nobby-service setup` is run, from one line that `setup` writes in `/etc/tmpfiles.d`; the unit
  is given write access to that one path. The package's own `tmpfiles.d` file creates its parent
  directory. Two forms came before this one, and each failed on a real machine. The first used
  `RuntimeDirectory=`. systemd sets the owner and mode of such a directory again each time it
  starts a process of the unit, which reset the group it had been given, so no agent could
  connect; and systemd removes such a directory when the unit stops, while a running agent still
  has it added back into its sandbox. The second had the unit create the directory itself, in a command
  run as root before the service. After a restart of the machine the directory was gone and that
  command never ran: systemd sets up the unit's mount namespace before it runs any command of
  the unit, and that fails when a path the unit names does not exist. Nothing removes the directory
  now until the machine restarts, and then it is created again before any unit starts.

## How an agent calls a service

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'subject': s, 'body': text})
    if r.ok: ...

`libexec/call-service NAME OP` does the same for a shell agent, with the arguments as JSON on
standard input. Not built.

**The call goes over a Unix socket under `/run`.** Since the confinement baseline, `/run` is
empty inside the sandbox. An agent reaches a service's socket only when its unit adds that one
path back:

    --ro-try /run/nobby-agents-harness/services/mail-send/scheduler

Granting a service is then the same act as granting a file, in the same place, and the probe
shows it.

**The line is `--ro-try`, not `--ro`.** The directory is under `/run`, so it does not exist after a
boot until the service has started, or ever on a machine where the owner has not enabled the
service. The sandbox refuses to start when a `--ro` path is missing, and the agent would not
run at all. `--ro-try` adds the path back when it exists and nothing when it does not, so the
agent runs and `call` answers `unavailable`. That is the fail-safe rule above. `--ro` keeps
failing on a missing path, so that a mistyped grant of anything else is still detected.

**The caller is identified by the socket the request arrived on.** All agents run as one user, so
the kernel cannot tell a service which agent connected. A stated name could be false. So a
service listens on one socket per agent it serves, each in a directory named for the agent, and an
agent's unit adds back only its own. This is the rule approvals already use: an agent can file a
request only in its own directory, so the name it gives has to be its own. Inside its sandbox an
agent sees one socket directory for a service, so `call` needs no name from it.

**Which agents a service serves is the owner's file**, `/etc/nobby-agents/services.conf`:

    [mail-send]
    agents = scheduler gmail

The service creates a socket for each agent listed and for no other. An agent's grant is then in
two places, this file and its unit. `nobby-service check` reports any agent that has one without
the other. The per-agent manifest on the roadmap will write both from one statement.

**Who may connect.** A service runs as its own user and agents run as another, so they share one
group, `nobby-callers`. Its only member is the agents' user. A socket is open to its owner and to
that group and to nobody else. No service's user is a member: before a service starts, root
changes the group of the service's socket directory to it and sets the setgid bit, so that everything created
inside belongs to it. So a service cannot connect to another service's sockets and be mistaken for
an agent.

**The wire format is the contract.** One request and one reply per connection, each a single
line of JSON:

    {"op": "send", "args": {...}}
    {"ok": true, "result": {...}}
    {"ok": false, "error": "denied"}

`error` is an error code, never a message that could hold a secret. A service may be written in
any language that can listen on a socket.

## Writing a service in Python

The harness offers a helper, so that a small service is one file, the way a channel is:

    from nobby_harness import service

    SETTINGS = {'smtp_host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    service.run({'send': send}, settings=SETTINGS)

`service.run` creates the sockets, reads and validates the settings, and limits the size of a request
and the time a call may take. The functions must be exactly the operations the declaration
lists. A function refuses with its own error code (`service.Error('denied')`); any other failure
reaches the agent as `failed`, and no message of an exception is sent to an agent or written to
the log. Invalid settings end the program with one line and exit status 2, and the unit
does not restart it.

Two limits of this form: a service answers one request at a time, and a call whose function runs past
its time limit returns `timeout` to the agent, but the function is not stopped. Until that function has
finished, every other call returns `busy` and nothing is run, so two calls never run
concurrently.

One telemetry span per call (the service, the operation, the agent, the outcome, the duration
and an enumerated error type, no content) is planned and not built: the telemetry module builds
spans for model calls only.

`writing-a-service.md` is the page for someone writing one, and `examples/echo-service/` is one
to copy.

## Commands for a person

    nobby-service list
    nobby-service setup <name>
    nobby-service check

- `list` shows each declared service, whether it is running, and which agents it serves.
- `setup`, run by root, checks the declaration, creates the service's user, writes the tmpfiles.d line that
  creates its socket directory and has the directory created, writes the drop-in that grants the
  secret, reloads systemd, and prints the remaining steps for the owner: the
  secret to create, the agents to list, the line each listed agent's unit needs, and the
  command that starts the service. It starts and enables nothing. A package that ships a
  service runs it from its own install script.
- `check` lists every problem: a declaration that cannot be parsed, a service with no
  user, a service whose socket directory nothing creates at boot, a secret that is not granted
  or does not exist, an agent listed without its unit
  line or the reverse, a unit that grants the directory with `--ro`, a unit that adds back another
  agent's socket directory, all of them, or any directory above them, a unit that runs as the agents'
  user without the sandbox, a secret that another unit or service also holds, and the
  agents' user missing from `nobby-callers`. It reads each agent's unit together with its
  drop-ins. It does not yet check for a service that also listens on a network port, and it does
  not check who owns a socket directory, a service's program or the directory declarations are
  added in.

## What the harness guarantees about a service, and what it does not

- A service cannot read an agent's state or another service's secret. It runs as its own user
  and is granted one secret.
- An agent cannot read a service's state or secret.
- A service cannot connect to another service's sockets.
- A declaration cannot name a user. A service's user follows from its name, so it is never root
  and never the agents' user. A declaration cannot replace one a package ships: the
  package's takes precedence.
- The harness does not review a service's code. Installing one trusts its author with the
  service's secret and with everything agents send it. That is the owner's decision, and it is
  made by enabling the service.

## What this does not prevent

- **An agent outside its sandbox.** All agents share a user. Outside the sandbox any of them
  could connect to any agent's socket. The separation is the sandbox, not the account.
- **A service that listens on localhost.** Every localhost port is open to every agent. The
  contract is a socket under `/run`. Nothing stops a service from also listening on a port, and
  `check` does not look for one yet.
- **A call while the service is starting.** A service creates its sockets after it starts. An
  agent that calls in that moment, or in the 30 seconds before a service that failed is
  restarted, gets `unavailable`. It fails safe, and nothing here removes that interval. Removing
  it means systemd owning the sockets, which is to be decided together with a user per agent.
- **A service that ignores the owner's rules.** A service holds the means to act. Nothing here
  checks an approval before an operation runs. The helper checks the effects a declaration
  lists against the fixed list when the service starts, and does nothing with them when an
  agent calls. A service that needs the owner's approval has to check for it itself.
- **Every operation to a granted agent.** In this form an agent granted a service may call
  every operation it has. Grants per operation can follow.
- **Many calls.** The helper limits the size and time of one call, not how many an agent makes.
- **A mistyped service grant going undetected at start.** `--ro-try` adds nothing for a path that does
  not exist, whether the service is off or the path is wrong. `nobby-service check` is what
  detects the wrong path.

## What happens to what exists

- **Notifications** stay in the agent's process until the notifier is built on this contract.
  `design/notifications.md` describes that service as a later direction; it is the first real service
  here.
- **Approvals** stay as they are. Agents ask through files, not a socket, and that works. The
  approval service keeps its unit and its directories.
- **The model broker** on the roadmap would be a service under this contract.

## Decided

2026-11-15:

1. An agent calls a service over a Unix socket under `/run`, granted by path.
2. A service identifies the caller by the socket the request arrived on: one socket per agent.
3. The wire format is one line of JSON each way, one request per connection.
4. The harness ships one template unit and a launcher. A custom service is a declaration and a
   program, and ships no unit.
5. A grant is recorded in the agent's unit line and in the owner's `services.conf`, with `check`
   comparing them, until the manifest exists.
6. The first real service is the notifier, so that the first one tests the contract and nothing
   else. Sending mail follows as the first service that performs an action, as `design/approvals.md`
   decided.

2026-11-16:

7. No service's user joins the group agents connect through. Root prepares each service's socket
   directory for the group `nobby-callers`, whose only member is the agents' user.
8. An agent's unit grants a service with a new sandbox option, `--ro-try`, which adds nothing
   when the path does not exist. `--ro` stays strict.

2026-11-20:

9. While a call that ran past its time limit is still running, every other call returns
   `busy` and nothing is run. A service's functions never run two at a time.

2026-11-23:

10. A service's socket directory is created by `systemd-tmpfiles`, from a line `nobby-service setup`
    writes, not by the service's unit. A service set up before this needs `setup` run once more.

## Build order

Each step stops for review.

1. `nobby_harness.service`: the declaration and its check, `call`, and `serve`, and
   `paths.service`. Tests with sockets in a temporary directory. Built.
2. In two parts.
   - 2a. The launcher, the template unit, the group and the packaging. Built.
   - 2b. `nobby-service`: `list`, `setup` and `check`. Built. The check for a service that
     listens on a network port is left for its own step.
3. An example service in `examples/`, and a page for someone writing their own, with the
   sandbox's `--ro-try`. Built, and the example was started under the template on a real
   machine. That start showed that the template's socket directory was wrong, and it was corrected.
4. The notifier. Not built.

## Proven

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

## Not verified

- A real machine with Ubuntu 24.04.
- A service that holds a real secret or performs an action. The example does neither.
- More than one agent and more than one service on a real machine.
- A service written in a language other than Python.
