# Write a shared service: the declaration file, the program and `nobby_harness.service`

A shared service is a program that runs outside every agent's sandbox, as its own Unix user,
and that agents call over a Unix domain socket. It holds a secret, or performs an action the
owner applies approval rules to, so that no agent holds the means itself.

The author writes two files: a declaration and a program. The author writes no unit and
changes no file of the harness. Design decisions: `design/services.md`. Complete example:
`examples/echo-service/`.

## 1. Declaration file

A settings file named after the service. `mail-send.conf` declares the service `mail-send`.

    [service]
    summary = Sends mail for agents
    exec = /usr/lib/example-mail-send/serve
    private = mail-send
    settings = mail-send

    [ops]
    send = reaches-outside cannot-undo
    draft = leaves-machine

| Key or section | Required | Meaning |
|---|---|---|
| `summary` | Yes | One line, printed by `nobby services list` |
| `exec` | Yes | Absolute path of the program |
| `private` | No | Name of the one secret the service is granted, in `/etc/nobby-agents/private/` |
| `settings` | No | Name of the service's settings file, `/etc/nobby-agents/<name>.conf` |
| `[ops]` | Yes | One line per operation: the operation's name and its effects |

- Effects are from the fixed list in `approvals.md`: `leaves-machine`, `reaches-outside`,
  `cannot-undo`, `spends`, `personal-data`, `deletes`. An operation with none has an empty
  value. The owner's approval rules are evaluated against the declared effects.
- Service name: lower-case letters, digits, `-` and `_`, at most 22 characters. The
  service's Unix user, directories and unit instance are named after it.

| Installed by | Directory |
|---|---|
| A package | `/usr/share/nobby-agents-harness/services/` |
| The owner | `/usr/local/share/nobby-agents-harness/services/` |

## 2. Program

In Python, with `nobby_harness.service`:

    #!/usr/bin/python3 -Ps
    from nobby_harness import service

    SETTINGS = {'smtp_host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    def draft(agent, args, settings):
        ...

    service.run({'send': send, 'draft': draft}, settings=SETTINGS)

The functions passed to `service.run` must be exactly the operations in `[ops]`. Otherwise
the service does not start.

| Argument | Value |
|---|---|
| `agent` | The calling agent's name, derived from the systemd unit of the calling process, not from the request body or the socket's path |
| `args` | The dictionary the agent sent. Untrusted input |
| `settings` | The service's settings, validated against `SETTINGS` |
| Return value | Sent to the agent. Must be JSON-serializable |

`agent` is the agent whose unit the kernel reports for the connection: `agent-NAME.service`,
or a transient unit of `sudo nobby run NAME` (`design/agent-identity.md`). A call on a socket
that was created for another agent is answered `denied` before the function runs, and so is a
call from a process in no agent's unit. It does not depend on the sandbox or on the agent's
Unix user. Only root creates or enters an agent's unit.

### Settings and secrets

`SETTINGS` uses the vocabulary of `nobby_harness.config`: `required` or `optional`, and
`secret` for a value that is never printed. The settings are in a section named after the
service:

    [mail-send]
    smtp_host = mail.example.com

- A key declared `secret` is accepted only in the secret file. In the settings file it
  stops the service with an error that names the key and not its value.
- An undeclared key is an error.

### Errors

    raise service.Error('denied')

| Raised | The agent receives |
|---|---|
| `service.Error(CODE)`, CODE in lower-case letters, digits and `_` | `error` = CODE |
| Any other exception | `error` = `failed` |

No exception message is sent to an agent or logged. Each rejected or failed call writes one
journald entry: service, agent, operation, error code. For `failed`, the entry has the
exception's type.

### Limits

| Limit | Value |
|---|---|
| Request size, reply size | 1 MiB each |
| Concurrency | One request at a time |
| Function run time | 60 s. The agent then receives `timeout`. The function is not interrupted and runs to completion |
| Calls while a function is running | Answered `busy` |

- A timeout cancels nothing. Do not use it to undo an action.
- Listen on no other socket or port. Every agent can connect to every port on `127.0.0.1`,
  regardless of which agents the owner listed for the service.

### Without `nobby_harness.service`

The interface is the socket and the declaration. A service in any language:

- Reads the agents it serves from `/etc/nobby-agents/services.conf`, section `[<name>]`, key
  `agents = a b c`.
- `sudo nobby remove AGENT` removes the agent from `agents =` and restarts the service with
  `systemctl try-restart`, so that it stops listening on that agent's socket. A service that
  is not written with `nobby_harness.service` has to remove, when it starts, the socket and
  the directory of every agent its section no longer names: `nobby remove` waits 30 seconds
  for the directory to be gone and reports the step as failed when it is still there. It
  also has to read the section a second time once it has created its sockets, and remove
  the socket and the directory of an agent the second read does not name: `nobby remove`
  restarts a service only when it finds the agent's directory, and a name taken out between
  the read and the creation of the directory would otherwise be served.
- For each agent, creates `/run/nobby-agents-harness/services/<name>/<agent>` with mode 0755
  and listens on a Unix domain socket named `socket` in it, mode 0666.
- For each accepted connection, reads the peer's PID (`SO_PEERPIDFD`, or `SO_PEERCRED`) and
  the peer's cgroup from `/proc/PID/cgroup`. The peer's unit is the first component of that
  path that ends in `.service`. It answers `{"ok": false, "error": "denied"}` and reads
  nothing unless that unit is `agent-AGENT.service`, `agent-AGENT.run-ID.service` or
  `agent-AGENT.cmd-ID.service`, with ID 16 hex digits, for the AGENT of the socket's
  directory. `nobby_harness/peer.py` is the reference. A client that is refused may find the
  connection closed before it has written its request; the reply can still be read.
- Reads one line of JSON, `{"op": ..., "args": {...}}`, writes one line,
  `{"ok": true, "result": ...}` or `{"ok": false, "error": "<code>"}`, and closes the
  connection.
- Exits with status 2 on invalid settings, so that systemd does not restart it.

Not tested. Only the Python module is tested.

## Enable a service: the owner

    sudo nobby services add mail-send

`add` creates the service's Unix user and socket directory and grants its unit the secret.
It prints the remaining steps: the secret to create, the agents to list in `services.conf`,
the line each agent unit needs, and:

    sudo systemctl enable --now nobby-service@mail-send.service

A package that ships a service may run `nobby services add` from its `postinst`. It must
not enable or start the service.

## Call a service: the agent

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'body': text})
    if r.ok: use(r.result)
    else:    give_up(r.error)

`call` does not raise when the service is stopped, not installed or not granted. It returns
the error `unavailable`.

## Confinement of a service

| Property | Value |
|---|---|
| Unix user | The service's own |
| Filesystem | Read-only system directories, no home directory |
| Writable path | `/var/lib/nobby-agents-harness/services/<name>/` |
| Secret | The one named by `private` |

No agent can read the service's state or secret. No other service can call it as an agent.

The harness does not review a service's code. An owner who enables a service trusts it with
its secret and with every request agents send. The service's documentation must state what
it does with both.
