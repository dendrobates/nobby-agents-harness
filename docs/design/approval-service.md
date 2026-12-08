# The approval service: answering from Slack

Status: decided by the maintainer 2026-11-14 (see "Decided"). Built, released in 0.2.0. The
guide is `approvals.md`, under "Answer from Slack". It is the next form named in
`design/approvals.md`: something that listens for the owner's answer when it does not come from a
terminal on the machine.

## What it is for

The first form works and has three weak points:

- The owner is notified once, by one alert, and has to be at a terminal to answer.
- Nothing reminds the owner before a request expires.
- After an approval, the agent acts only at its next scheduled run.

The service fixes the first two. The third is fixed in the agent's package, not here (see "After
an approval").

## What it is

One small process, outside every agent, that does three things:

1. Shows each pending request on a frontend the owner can answer from.
2. Receives the owner's answer from that frontend and writes the decision file, the same file
   `nobby-approve` writes.
3. Keeps what it showed up to date: when a request is answered another way, expires or is withdrawn,
   it shows that on the frontend.

It decides nothing. The rules, the hash, expiry and what counts as approved stay in
`nobby_harness.approval`, and the service calls that library. A request the service never saw is
still answered from the terminal. If the service is stopped, nothing is approved by accident:
silence is never consent.

Frontends are modules, one file each, the same way notification channels are. Slack is the first.
The service has no Slack-specific code; the Slack module does.

## Why Slack, and how it reaches the machine

Slack's Socket Mode lets an app receive button clicks over a WebSocket that the app opens
outward. The machine exposes no port and needs no public address. The app needs one permission
to post messages (`chat:write`), and one app-level token (`connections:write`) to open the
socket. It cannot read the owner's channels.

There is no Slack SDK in the Ubuntu archive. The module is a small Socket Mode client of our own
on `python3-websocket`, which is in the archive, plus the HTTP helper the notification channels
already use.

## Who it runs as, and what it can reach

- Its own system user, `nobby-approvals`. That user is a member of `nobby-approvers` and is
  never the agents' user. So it can read every agent's requests and write decisions, and no
  agent can read its files.
- The Slack tokens are a secret granted to this one unit (`LoadCredential`). No agent's
  unit is ever granted it. This is a rule, not a convenience: see "What an agent must not be
  able to do".
- The unit is confined by systemd: no home, a read-only system, write access only to the
  approvals root and its own state directory, no new privileges.
- Its own state directory, `/var/lib/nobby-agents-harness/approval-service`, holds which request
  was posted where. Nothing else.

## What the owner sees

One message per request, in one channel the owner chooses for approvals:

- A first line that mentions the people who may answer. Slack alerts a phone for a mention
  under its default settings. A plain message in a channel alerts nobody unless each person
  changes that channel's setting on each device; the first three proof requests on 2026-11-14
  arrived silently for that reason.
- The summary as the headline.
- The agent, the action, its effects, and when the request expires.
- The detail in full: the exact text the agent would act on.
- Two buttons: Approve and Deny. Approve asks "are you sure" before it counts, so a touch in a
  pocket does not send mail.

**Buttons only when everything was shown.** An approval covers the hash of the whole request. If the
detail does not fit in a message, the message says so, shows no buttons, and names the terminal
command. The owner never approves text the frontend did not show.

After an answer the buttons are replaced by one line: who answered, how and when. The same
happens when the request is answered from the terminal, settled by a rule, expires or is
withdrawn. A message never offers a button that no longer does anything.

## What a click does

1. The click arrives with the Slack user who made it, the channel, the message, and the value
   the button carried (the request id and its hash).
2. The user must be on the owner's list (`[approvers]`: a login and that person's Slack member
   id). Anyone else gets a refusal only they can see. The first time, that refusal
   shows them their member id, which is how the owner learns their own.
3. The message must be the one the service itself posted for that request, in that channel.
   This is checked against the service's own record, not against anything in the click.
4. The request must still be open and its hash must be the one on the button. If the agent has
   since filed a different request, the click is refused and the message is replaced by
   the new request.
5. The service writes the decision through the library, by "`<login>` via slack".

Deny carries no reason in this form. A reason needs a second dialog; it can follow.

## Reminders

One reminder per request, a set time before it expires (`remind`, default 6 hours), as a reply
under the request's message that mentions the owner. No reminder for a request that is open for
less than twice that time.

## After an approval

The agent acts at its next run. To make that soon, the agent's package ships a path unit that
starts the agent when a file appears in its `decisions` directory. That needs no privilege, works
for an answer from the terminal as well, and keeps the service from starting anything: the
service never starts, stops or signals an agent.

If the agent is already running when the answer arrives, nothing is started, and the agent's next
scheduled run picks the answer up.

## Settings

Two files, both read through `nobby_harness.config`.

The secret `approval-slack`, granted only to the service:

    [slack]
    bot_token = ...
    app_token = ...

The plain file `/etc/nobby-agents/approval-service.conf`:

    [service]
    remind = 6h

    [slack]
    channel = <channel id>

    [approvers]
    <login> = <that person's Slack member id>

The tokens are accepted only as a secret. The same lines in a plain file are refused.
`remind` may be left out (6 hours) or set to `off`.

`nobby-approve check` reports on the service: whether it is set up, running and connected, and
whether a pending request has been shown.

The service is `nobby-approval-service.service`, installed and never enabled by the package. It
runs as the user `nobby-approvals`. Its state directory is readable by `nobby-approvers` so that
`check` can read its status; the record of what it showed is readable by the service alone.

## What an agent must not be able to do

A person answers what they are shown. So what has to be protected on any frontend is what the
person is shown, not the decision file. Three rules follow, and the design depends on each.

- **No agent holds the bot token.** With it an agent could change the text of a request's
  message after it was posted, and the owner would approve one text while the decision is
  written for another.
- **A click counts only on a message the service posted.** Agents may post alerts to Slack
  through webhooks. A webhook can post a message with buttons that belong to the same app, next
  to any text. Rule 3 under "What a click does" is why such a button does nothing.
- **Agents get no webhook into the approvals channel.** Alerts go to other channels. The
  approvals channel shows only what the service posted.

What this form still does not prevent is in `approvals.md`: an agent can rewrite its own request
file, and an agent that holds the means to act can act without asking. Both end only when a
service holds the capability.

## Alerts through the same workspace

Separate from approvals, and optional. The existing `slack` notification channel posts through a
webhook, and a webhook is tied to one channel. So the owner can route by priority to channels:
one webhook for alerts that need action, one for routine reports. The app gains the
`incoming-webhook` permission for that. Agents hold webhooks, never the bot token.

When a request is pending, the agent's own "Approval needed" alert still goes out on the owner's
alert routes. It is the fallback for when the service or Slack is down.

## When Slack or the connection is down

- Requests stay pending and are answered from the terminal, as today.
- The service reconnects with increasing backoff and, once connected, shows every pending request that
  was not shown.
- A click that reached Slack but not the service is lost. The message keeps its buttons and the
  owner clicks again.
- If the decision cannot be written, the click is answered with the reason and nothing is
  marked as answered.

## What leaves the machine

The summary and the detail of each request go to Slack and are retained there under the workspace's
retention. For the first agent that is the text of an email the owner is about to send to
someone outside. The owner chooses this by setting the service up; an agent cannot enable it.
The record of requests and decisions stays on the machine either way.

## Decided, 2026-11-14

1. Deny from Slack carries no reason in this form.
2. One reminder, 6 hours before a request expires.
3. The agent runs at once after an answer, through a path unit in the agent's package.
4. Approvals first. Alerts to Slack through webhooks follow once the service is proven.
5. The message shows the full text the agent would act on.

## Build order

Each step stops for review.

1. The Socket Mode client and the Slack frontend module, with tests against a mock for
   Slack. No service yet.
2. The service: showing, answering, keeping messages up to date, reminders. Tests with the mock.
3. Packaging: the user, the unit (shipped disabled), the settings, `nobby-approve check`.
4. First run against the real workspace with a proof request, then with the first agent.

## Checked against Slack's reference, 2026-11-14

- A message holds at most 50 blocks, the text of one section block at most 3,000 characters, a
  button's value at most 2,000. The limit on a whole message was not found, so a message with
  buttons shows at most 12,000 characters of detail; a longer request is answered from the
  terminal.
- The socket: `apps.connections.open` with the app-level token returns a `wss` URL. Slack
  sends `hello`, then sends envelopes with an `envelope_id`, each acknowledged by sending that
  id back. A `disconnect` message with the reason `refresh_requested` or `warning` means
  reconnect; `link_disabled` means Socket Mode was disabled for the app.
- A click is a `block_actions` payload: who clicked, the container (channel and message), the
  button's `action_id` and `value`, and a `response_url`.
- `chat:write` covers posting, updating a message and the "only you can see this" reply.

Not checked until the first real run: that Slack accepts our messages exactly as built, and the
reply only the clicker sees.
