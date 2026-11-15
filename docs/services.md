# Shared services: what one is and how one is added

Status: proposal. Not decided, not built. For the maintainer's review.

## The problem

Agents will need many services: sending mail, writing to a calendar, model calls through a
broker, delivering alerts, keeping recordings. Other people will want to add their own.

The rule is already written: an addition is a new file, not an edit to the core. It holds for a
notification channel, which is one file of about twenty lines. It does not hold for a service.
The approval service needed a line per folder in `nobby_harness/paths.py`, a user and a group in
the package's install script, a unit of its own, and four build steps. Nobody outside the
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
- Fail safe. A service that is stopped answers nothing, and an agent treats that as no.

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
3. **An account and its folders**, made once by a setup command.

### The declaration

    [service]
    summary = Sends mail for agents
    exec = /usr/lib/example-mail-send/serve
    private = mail-send
    settings = mail-send

    [ops]
    send = reaches-outside cannot-undo
    draft = leaves-machine

- The file's name is the service's name: `mail-send.conf` declares `mail-send`.
- `exec` is the program to run. `private` names the one private item its unit is granted.
  `settings` names its plain settings file under `/etc/nobby-agents`, if it has one.
- `[ops]` lists what an agent may ask for, each with its effects in the words `approvals.md`
  fixes. The service that performs an action declares what the action does. That is the
  destination `approvals.md` names: the agent no longer declares the effect.

Everything else follows from the name, so nothing is declared twice and `paths.py` gains one
function, `paths.service(name, ...)`, not an entry per service:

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
package wins over an added one of the same name.

### One unit for every service

The harness ships one template unit, `nobby-service@.service`, and one launcher,
`libexec/run-service`. The launcher reads the declaration and starts `exec`. So a custom service
ships no unit.

The template gives every service the confinement the approval service has today: its own user, a
read-only system, no home, write access to its own state folder only, no new privileges, and its
one private item. A service that needs more gets a drop-in from the owner, who then sees exactly
what was widened.

## How an agent calls a service

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'subject': s, 'body': text})
    if r.ok: ...

`libexec/call-service NAME OP` does the same for a shell agent, with the arguments as JSON on
standard input.

**The call goes over a Unix socket under `/run`.** Since the confinement baseline, `/run` is
empty inside the sandbox. An agent reaches a service's socket only when its unit adds that one
path back:

    --ro /run/nobby-agents-harness/services/mail-send/scheduler

Granting a service is then the same act as granting a file, in the same place, and the probe
shows it.

**Who is asking is known by which socket the request came on.** All agents run as one user, so
the kernel cannot tell a service which agent connected. A stated name could be a lie. So a
service listens on one socket per agent it serves, each in a folder named for the agent, and an
agent's unit adds back only its own. This is the rule approvals already use: an agent can file a
request only in its own folder, so the name it gives has to be its own.

**Which agents a service serves is the owner's file**, `/etc/nobby-agents/services.conf`:

    [mail-send]
    agents = scheduler gmail

The service makes a socket for each agent listed and for no other. An agent's grant is then in
two places, this file and its unit. `nobby-service check` reports any agent that has one without
the other. The per-agent manifest on the roadmap will write both from one statement.

**The wire format is the contract.** One request and one reply per connection, each a single
line of JSON:

    {"op": "send", "args": {...}}
    {"ok": true, "result": {...}}
    {"ok": false, "error": "denied"}

`error` is a fixed class, never a message that could hold a secret. A service may be written in
any language that can listen on a socket.

## Writing a service in Python

The harness offers a helper, so that a small service is one file, the way a channel is:

    from nobby_harness import service

    SETTINGS = {'smtp_host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    service.serve({'send': send})

`service.serve` makes the sockets, reads and checks the settings, limits the size of a request
and the time a call may take, and sends one telemetry span per call: the service, the operation,
the agent, the outcome, the duration and a fixed error class. No content. The service's author
writes none of that.

## Commands for a person

    nobby-service list
    nobby-service check
    nobby-service setup <name>

- `list` shows each declared service, whether it is running, and which agents it serves.
- `setup`, run by root, makes the service's user and state folder, checks the declaration and
  prints the line each agent's unit needs. A package that ships a service runs it from its own
  install script.
- `check` finds what is wrong: a declaration that does not read, a missing user, an agent listed
  without its unit line or the reverse, a service that listens on a network port.

## What the harness guarantees about a service, and what it does not

- A service cannot read an agent's state or another service's secret. It runs as its own user
  and is granted one private item.
- An agent cannot read a service's state or secret.
- A declaration may not name root or the agents' user, and may not take the name of a service a
  package ships.
- The harness does not review a service's code. Installing one trusts its author with the
  service's secret and with everything agents send it. That is the owner's decision, and it is
  made by turning the service on.

## What this does not prevent

- **An agent outside its sandbox.** All agents share a user. Outside the sandbox any of them
  could connect to any agent's socket. The separation is the sandbox, not the account.
- **A service that listens on localhost.** Every localhost port is open to every agent. The
  contract is a socket under `/run`; `check` reports a service that also listens on a port, and
  cannot stop one.
- **A service that ignores the owner's rules.** A service holds the means to act. The helper can
  require an approval on record before an operation runs, and a service written without the
  helper may not.
- **Every operation to a granted agent.** In this form an agent granted a service may ask for
  every operation it has. Grants per operation can follow.
- **A flood.** The helper limits the size and time of one call, not how many an agent makes.

## What happens to what exists

- **Notifications** stay in the agent's process, as decided. The notifier service that
  `notifications.md` describes as a later direction would be built on this contract.
- **Approvals** stay as they are. Agents ask through files, not a socket, and that works. The
  approval service keeps its unit and its folders.
- **The model broker** on the roadmap would be a service under this contract.

## Decisions for the maintainer

1. **How an agent calls.** Recommended: a Unix socket under `/run`, granted by path. The
   alternative is files in a shared folder, as approvals do.
2. **How a service knows who is asking.** Recommended: one socket per agent. The alternative is
   one socket and a name the agent states, which cannot be checked.
3. **The wire format.** Recommended: one line of JSON each way, one request per connection.
4. **One template unit and a launcher.** Recommended, so that a custom service is a declaration
   and a program. The alternative is that every service ships its own unit.
5. **Where grants are recorded.** Recommended: the unit line and the owner's `services.conf`,
   with `check` comparing them, until the manifest exists.
6. **The first service built on it.** Recommended: a small example service in `examples/`, to
   prove the contract and to be copied, then the notifier. `approvals.md` decided that sending
   mail is the first capability to move into a service; that would follow as the first service
   that performs an action.

## Build order

Each step stops for review.

1. `nobby_harness.service`: the declaration and its check, `call`, and `serve`. Tests with
   sockets in a temporary folder. No unit, nothing installed.
2. The launcher, the template unit, `nobby-service`, `paths.service`, and the packaging.
3. An example service in `examples/`, and a page for someone writing their own.
4. The first real service.

## Not verified

- That systemd expands the instance name in `User=` and `LoadCredential=` of a template unit on
  Ubuntu 24.04 and 26.04.
- That an agent connects to a socket inside a folder its unit added back read-only. A socket
  file added back read-only works: the watcher did it on a real machine on 2026-11-15. The
  folder case was not run.
- That an agent already running sees a new socket after the service restarts.
- Anything under AppArmor.
- A service written in a language other than Python.
