# Echo: an example shared service

A shared service does something for agents from outside their sandbox. This one does nothing
useful. It is here to be read and copied, and to show every part of the contract working:

| File | What it is |
|---|---|
| `echo.conf` | The declaration. Its file name is the service's name |
| `serve` | The whole service, about twenty lines |
| `call.py`, `agent-echo-caller.service` | An agent that calls it once and prints what it answers |

`docs/writing-a-service.md` explains each part. `docs/design/services.md` is the design.

## What it shows

- **A service is a declaration and a program.** It ships no unit. The harness's one template
  unit runs it, as a user of its own.
- **The service knows which agent is asking.** `echo` answers with the agent's name, and the
  agent never stated one: it is the name of the socket folder the call arrived on.
- **A secret reaches the service and no agent.** `hello` says whether a token was set and never
  returns it. The token is accepted only in the service's private item.
- **An agent is granted a service in two places that must agree.** The owner lists it in
  `/etc/nobby-agents/services.conf`, and its unit adds back its own socket folder.
- **A service that is not running is `unavailable`, not a failure to start.** Stop the service
  and run the agent again.

## Installing it by hand

As root, with the `nobby-agents-harness` package installed.

1. The service's program and its declaration, in the places the owner adds things:

       install -D -m 0755 serve /usr/local/lib/nobby-agents-harness/services/echo/serve
       install -D -m 0644 echo.conf /usr/local/share/nobby-agents-harness/services/echo.conf

2. Its user, and the drop-in that grants its unit the private item:

       nobby-service setup echo

   It prints what is left, which is the next three steps.

3. Its private item, readable by root only. The value is made up; the service only says whether
   one is set:

       printf '[echo]\ntoken = not-a-real-secret\n' > /etc/nobby-agents/private/echo
       chmod 600 /etc/nobby-agents/private/echo

   Optionally a greeting, in a plain file: `/etc/nobby-agents/echo.conf` with

       [echo]
       greeting = Good day

4. The agent it serves, in `/etc/nobby-agents/services.conf`:

       [echo]
       agents = echo-caller

5. The agent:

       install -D -m 0644 call.py /usr/local/share/nobby-agents/echo-caller/call.py
       install -m 0644 agent-echo-caller.service /etc/systemd/system/
       systemctl daemon-reload

6. Start the service, look at the setup, and run the agent:

       systemctl start nobby-service@echo.service
       nobby-service check
       systemctl start agent-echo-caller.service
       journalctl -u agent-echo-caller.service -n 5 --no-pager

   The journal shows two lines: what `echo` answered, with `'agent': 'echo-caller'`, and what
   `hello` answered, with `'token_set': True`.

   Wait a moment between starting the service and starting the agent. The service makes its
   socket after it starts, and an agent that calls before then is answered `unavailable`.

## Seeing the grant matter

- Stop the service (`systemctl stop nobby-service@echo.service`) and start the agent again. It
  runs, prints `NOT ANSWERED: unavailable` twice and ends with exit status 1.
- Start the service, take `echo-caller` out of `services.conf`, restart the service and start
  the agent. The same: there is no socket for it.
- `nobby-service check` reports each of these.

## Removing it

    systemctl disable --now nobby-service@echo.service
    rm -r /usr/local/lib/nobby-agents-harness/services/echo /usr/local/share/nobby-agents-harness/services/echo.conf
    rm -r /etc/systemd/system/nobby-service@echo.service.d /etc/systemd/system/agent-echo-caller.service
    rm /etc/tmpfiles.d/nobby-service-echo.conf
    rm -r /usr/local/share/nobby-agents/echo-caller /etc/nobby-agents/private/echo
    systemctl daemon-reload

Then take the `[echo]` section out of `/etc/nobby-agents/services.conf`. The user
`nobby-svc-echo` stays, as system users do; `deluser nobby-svc-echo` removes it.
