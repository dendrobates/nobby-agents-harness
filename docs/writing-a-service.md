# Writing a shared service

For someone adding a service of their own. The design and its reasons are in `design/services.md`. A
complete example to copy is `examples/echo-service/`.

A shared service does something for agents that an agent should not hold the means to do
itself: it holds a secret, or it performs an action the owner wants a rule on. It runs outside
the agents' sandbox, as a user of its own, and agents call it over a socket.

You write two files. You write no unit, and you change nothing in the harness.

## 1. The declaration

A settings file named after the service. `mail-send.conf` declares the service `mail-send`.

    [service]
    summary = Sends mail for agents
    exec = /usr/lib/example-mail-send/serve
    private = mail-send
    settings = mail-send

    [ops]
    send = reaches-outside cannot-undo
    draft = leaves-machine

| Line | Meaning |
|---|---|
| `summary` | One line for the person running `nobby services list`. Required |
| `exec` | The full path of your program. Required |
| `private` | The name of the one secret your service is granted, in `/etc/nobby-agents/private/`. Leave it out if you hold no secret |
| `settings` | The name of your plain settings file, `/etc/nobby-agents/<name>.conf`. Leave it out if you have none |
| `[ops]` | Each operation an agent may ask for, with what it does outside the machine |

The words after an operation are effects, from the fixed list in `approvals.md`:
`leaves-machine`, `reaches-outside`, `cannot-undo`, `spends`, `personal-data`, `deletes`. An
operation that does none of these lists nothing. State them truthfully: they are what an owner's
rules are written against.

The name is lower case letters, digits, `-` and `_`, at most 22 characters. Your service's user,
its directories and its unit are all named after it and need no line.

Where the file goes:

- A package installs it in `/usr/share/nobby-agents-harness/services/`.
- An owner adding one by hand puts it in `/usr/local/share/nobby-agents-harness/services/`.

## 2. The program

In Python, with the harness's helper:

    #!/usr/bin/python3 -P
    from nobby_harness import service

    SETTINGS = {'smtp_host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    def draft(agent, args, settings):
        ...

    service.run({'send': send, 'draft': draft}, settings=SETTINGS)

- **One function per operation**, and exactly the operations the declaration lists. The service
  does not start if the two differ.
- **`agent`** is the name of the agent that asked. It comes from the socket the call arrived on,
  never from what the agent sent. It can be relied on only as far as the agents' sandbox can: all
  agents run as one user, so an agent's unit that does not use the sandbox, or that adds back
  more than its own socket directory, can impersonate any agent. `nobby check` reports
  such a unit. Decide what an agent may do by this name, and say in your documentation that
  the answer depends on it.
- **`args`** is what the agent sent: a dictionary. Treat it as untrusted input.
- **`settings`** is your own settings, already checked against `SETTINGS`.
- **What you return** is sent to the agent. It must be something JSON can hold.

### Settings and secrets

`SETTINGS` says what you accept, in the vocabulary of `nobby_harness.config`: `required` or
`optional`, and `secret` for a value that must never be shown. Your settings live in a section
named after your service:

    [mail-send]
    smtp_host = mail.example.com

A key you declare `secret` is accepted only in the secret. The same line in the plain
file stops the service with an error that names the key and not its value. A key you did not
declare is an error too.

### Refusing

    raise service.Error('denied')

The agent receives the error code as `error`. Use lower case letters, digits and `_`. Any other
exception reaches the agent as `failed` and nothing more.

No message of any exception is sent to an agent or written to the log. The log gets one line
per refused or failed call: the service, the agent, the operation, and the error code. So a secret
that ends up in an error message is not sent and not logged, and you find the cause of a `failed` by the
exception's type in that line.

### Limits you should know

- A request and a reply each hold at most 1 MiB.
- A service answers one request at a time.
- A function that runs longer than 60 seconds is answered `timeout` to the agent. It is not
  stopped; it finishes on its own. Do not rely on a timeout to undo anything. Until it has
  finished, every other call is answered `busy`, so your functions never run two at a time.
- Listen on nothing else. A port on localhost is open to every agent on the machine, whatever
  the owner listed.

### Without Python

The contract is the socket and the declaration, not the helper. A service in any language:

- reads the agents it serves from the `[<name>]` section of `/etc/nobby-agents/services.conf`,
  the line `agents = a b c`;
- for each, creates the directory `/run/nobby-agents-harness/services/<name>/<agent>` with mode 0750
  in one step, and listens on a Unix socket named `socket` in it, mode 0660. Do not change the
  mode or the group of the directory afterwards: its group is inherited, and that is what lets
  agents connect;
- answers one line of JSON, `{"op": ..., "args": {...}}`, with one line,
  `{"ok": true, "result": ...}` or `{"ok": false, "error": "<code>"}`, and closes;
- exits with status 2 when its settings are wrong, so that systemd does not restart it.

This path has not been tested. The Python helper is the one that is tested.

## What the owner does

Your service runs nowhere until the owner of a machine does this:

    sudo nobby services add mail-send

It makes the service's user and its socket directory, grants its unit the secret, and prints
the rest: the secret to create, the agents to list in `services.conf`, the line each agent's
unit needs, and

    sudo systemctl enable --now nobby-service@mail-send.service

A package that ships a service may run `nobby services add` from its install script. It must
not enable or start the service: that is the owner's decision.

## What an agent does

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'body': text})
    if r.ok: use(r.result)
    else:    give_up(r.error)

`call` never raises because your service is stopped, absent or not granted. The agent gets
`unavailable` and treats it as no.

## What you get, and what you are trusted with

The harness runs your program as its own user, with a read-only system, no home directory, write
access to its own state directory (`/var/lib/nobby-agents-harness/services/<name>/`) and nothing
else, and one secret. No agent can read your state or your secret, and no other service
can call you as if it were an agent.

The harness does not read your code. An owner who turns your service on trusts you with its
secret and with everything agents send it. Say in your own documentation what the service does
with both.
