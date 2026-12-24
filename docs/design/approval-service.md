# Approval service (`nobby-approval-service.service`): answering requests from Slack

Status: built, released in 0.2.0. Decided by the maintainer 2026-11-14. Modules:
`nobby_harness/approval_service.py`, `nobby_harness/frontends/slack.py`. Guide:
`approvals.md`, "Answer from Slack". Requests, rules and decisions are specified in
`design/approvals.md`. This note was rewritten on 2026-12-09 from the code; the original
proposal is in the history of this file.

## Purpose

With `nobby approvals` alone, an approver is notified of a request once, must answer at a
terminal on the host, and gets no reminder before the request expires. The approval service
posts each pending request to a frontend, accepts the answer there, and posts one reminder.

## Function

One process, outside every agent's sandbox:

1. Posts each pending request to a frontend.
2. Receives an answer from the frontend and writes the decision with
   `nobby_harness.approval.decide()`, which writes the same decision file as
   `nobby approvals approve` and `deny`.
3. Replaces a posted request with its final state when the request is answered by another
   path, expires or is withdrawn.

- The service evaluates no rule. Rules, the request hash, expiration and the definition of
  "approved" are in `nobby_harness.approval`.
- A request the service never posted is answered with `nobby approvals`.
- When the service is stopped, no request is approved.
- A frontend is one file in `nobby_harness/frontends/`. `approval_service.py` names no
  frontend. `slack.py` is the only frontend.

## Unit

| Setting | Value |
|---|---|
| `User=`, `Group=` | `nobby-approvals` |
| `SupplementaryGroups=` | `nobby-approvers` |
| `ConditionPathExists=` | `/etc/nobby-agents/approval-service.conf` |
| `LoadCredential=` | `approval-slack:/etc/nobby-agents/private/approval-slack` |
| `ProtectSystem=`, `ProtectHome=` | `strict`, `yes` |
| `ReadWritePaths=` | `/var/lib/nobby-agents-harness/approvals`, `/var/lib/nobby-agents-harness/approval-service` |
| `CapabilityBoundingSet=` | Empty |
| `NoNewPrivileges=`, `PrivateTmp=`, `PrivateDevices=` | `yes` |
| `RestrictAddressFamilies=` | `AF_INET AF_INET6 AF_UNIX` |
| `MemoryMax=` | `256M` |
| `Restart=`, `RestartSec=`, `RestartPreventExitStatus=` | `on-failure`, `30`, `2` |

- The package installs the unit and does not enable or start it.
- `nobby-approvals` is a member of `nobby-approvers` and is not the Unix user that agents
  run as. It reads every agent's requests and writes decisions. No agent can read its files.
- The Slack tokens are loaded into this unit only. No agent unit is granted them.
- State: `/var/lib/nobby-agents-harness/approval-service/shown.json` records, for each
  request ID, the message it was posted as, its hash, and whether it was reminded and
  settled. The directory is readable by `nobby-approvers`, so that `nobby check` can read the
  service's status. `shown.json` is readable by the service only.
- An unreadable `shown.json` stops the service. It is not replaced, because a click cannot be
  verified without it.

## Settings

Both files are parsed by `nobby_harness.config`.

The secret `approval-slack`:

    [slack]
    bot_token = ...
    app_token = ...

`/etc/nobby-agents/approval-service.conf`:

    [service]
    remind = 6h

    [slack]
    channel = <channel id>

    [approvers]
    <login> = <that person's Slack member id>

| Key | Required | Meaning |
|---|---|---|
| `bot_token`, `app_token` | Yes | Accepted only in the secret. In the plain file they are an error |
| `remind` | No | Time before expiration at which the reminder is posted. Default `6h`. `off` disables it |
| `channel` | Yes | The Slack channel ID for requests |
| `[approvers]` | Yes | Unix login and Slack member ID of each person who may answer |

## Slack connection

- Socket Mode: the service opens an outbound WebSocket. `apps.connections.open` with the
  app-level token returns a `wss` URL. The host listens on no port.
- Scopes: `chat:write` for the bot token; `connections:write` for the app-level token. The
  app cannot read channels.
- The client is implemented in `frontends/slack.py` on `python3-websocket`. The Ubuntu
  archive has no Slack SDK.
- Slack sends `hello`, then envelopes with an `envelope_id`, each acknowledged by returning
  the ID. A `disconnect` with reason `refresh_requested` or `warning` causes a reconnect.
  `link_disabled` means Socket Mode is disabled for the app.

## The Slack message

One message per request, in the configured channel:

| Part | Content |
|---|---|
| First line | A mention of each approver. A message without a mention does not notify a phone under Slack's default settings |
| Headline | The request's `summary`, at most 300 characters |
| Fields | Agent, action, effects, expiration time |
| Detail | The request's `detail` in full |
| Buttons | Approve and Deny. Approve has a confirmation dialog |

- **Buttons are posted only when the whole detail is in the message.** A decision applies to
  the hash of the whole request. Above 12,000 characters of detail the message states that
  the request is too long, has no buttons, and names the `nobby approvals` command.
- After a decision, the buttons are replaced by one line: who answered, the result and the
  time. The same replacement is made when the request is answered with `nobby approvals`,
  settled by a rule, expired or withdrawn.

Limits from Slack's API reference, checked 2026-11-14: 50 blocks per message; 3,000
characters per section block; 2,000 characters per button value. The limit on a whole
message was not found; 12,000 characters of detail is the service's own limit.

## Validation of a button click

A click is a `block_actions` payload: the Slack user, the channel and message, the button's
`action_id` and `value` (the request ID and its hash), and a `response_url`.

A click is accepted only when all of these hold:

1. The Slack user is in `[approvers]`. Any other user gets an ephemeral rejection. That
   rejection includes the user's Slack member ID.
2. The message is the one the service posted for that request, in that channel, according to
   `shown.json`. Nothing in the click payload is used for this check.
3. The request is pending and its hash equals the hash on the button. If the agent has filed
   a different request since, the click is rejected and the message is replaced with the new
   request.
   Amended 2026-12-23 (`agent-removal.md`): the request also has the `asked_at` of the
   request the message was posted for. A request of an agent made later with the same name
   has the same ID and, for the same content, the same hash; its `asked_at` is another.

Amended 2026-12-23 (`agent-removal.md`, [#111](https://github.com/dendrobates/nobby-agents-harness/issues/111)), what `step()` does with a record
of `shown.json` and the requests that exist:

| Case | Through release 0.8.6.1 | Since |
|---|---|---|
| A record that is not settled, and no request with its ID | Not visited: the message kept its buttons | The message is replaced with "The request no longer exists", and the record is forgotten |
| A request with the ID of a record and another hash or another `asked_at`, record not settled | Another hash only: the message is replaced with "Replaced" and the request shown | The same, for another `asked_at` too |
| The same, record settled | The record stayed for 14 days and the request was not shown | The record is forgotten and the request shown |

The decision is then written by `approval.decide()` with the approver recorded as
`<login> via slack`. Deny from Slack has no reason (decision 1).

## Timing

| Parameter | Value |
|---|---|
| Poll of pending requests when no event arrives | Every 5 s |
| After a frontend failure, no frontend call for | 60 s |
| Reminder | One per request, `remind` before expiration, as a reply in the message's thread that mentions the approvers. None for a request that is pending for less than twice `remind` |
| Record of a settled request kept for | 14 days |

## After a decision

The service does not start, stop or signal an agent. A scheduled agent reads the decision
at its next run. To run sooner, the agent's package ships a systemd path unit that starts
the agent when a file appears in its decisions directory (decision 3). The path unit also
covers a decision written by `nobby approvals`. If the agent is running when the decision
is written, nothing is started.

## Behavior when Slack is unreachable

- Requests stay pending and are answered with `nobby approvals`.
- The service reconnects with increasing backoff. After reconnecting it posts every pending
  request it has not posted.
- A click that reached Slack and not the service is lost. The message keeps its buttons.
- When the decision file cannot be written, the click is answered with the reason and the
  message is not marked as answered.

## Requirements on the Slack workspace

An approver answers the text the message shows. The message text is therefore what must be
protected.

| Requirement | Reason |
|---|---|
| No agent holds the bot token | With it, an agent could edit a posted request's text after the approver read it |
| A click is valid only on a message the service posted (validation step 2) | A webhook can post a message with buttons of the same app next to any text |
| No agent has a webhook into the approvals channel | The channel then has only messages the service posted |

The `slack` notification channel uses webhooks, one per Slack channel. Agents hold webhooks
for other channels and never the bot token. An agent's own "Approval needed" notification
is still sent on the owner's notification routes, and is the fallback when the service or
Slack is unavailable.

## Data sent to Slack

The `summary` and `detail` of each request are sent to Slack and retained under the
workspace's retention policy. The owner enables this by configuring the service; an agent
cannot. Requests and decisions are stored on the host in either case.

## Threats not mitigated

Stated in `approvals.md`: an agent can rewrite its own request file, and an agent that holds
a credential and network access can act without filing a request.

## Not implemented

- A reason with Deny from Slack. It needs a second dialog.
- A frontend other than Slack.

## Design decisions (2026-11-14)

1. Deny from Slack has no reason.
2. One reminder, 6 hours before a request expires.
3. An agent runs immediately after a decision through a path unit in the agent's package,
   not through the service.
4. Approvals before notifications: Slack webhooks for notifications followed after the
   service was tested.
5. The message has the full text the agent would act on.

## Implementation steps

1. The Socket Mode client and the Slack frontend, with tests against a mock of Slack. Built.
2. The service: posting, answering, replacing messages, reminders. Tests with the mock.
   Built.
3. Packaging: the Unix user, the unit, the settings, the check. Built.
4. A run against a real workspace. Three test requests were posted on 2026-11-14.

Not verified in the 2026-11-14 check of Slack's API reference: that Slack accepts the
messages exactly as built, and the ephemeral reply.
