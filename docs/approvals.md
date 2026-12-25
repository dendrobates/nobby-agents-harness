# Approvals: `nobby approvals`, `nobby_harness.approval` and `nobby-approval-service.service`

An agent files an approval request before an action. A member of the group
`nobby-approvers` answers it. The owner's rules file decides which actions need an answer.
A change to the rules needs no change to the agent's code.

**Approvals are cooperative, not enforced.** An agent that holds a credential and network
access can perform the action without filing a request. What an agent can do is limited by
its grants only. A shared service that holds the credential and checks the decision itself
is planned.

Design decisions: `design/approvals.md`, `design/approval-service.md`. Test record:
`trials/approvals.md`.

## Enable approvals for an agent

    sudo nobby approvals on AGENT
    sudo adduser YOUR-LOGIN nobby-approvers

| Command | Effect |
|---|---|
| `approvals on AGENT` | Creates the agent's requests directory and decisions directory. Creates the rules file if none exists. Adds two grants to the agent unit. Restarts the agent if it is running. For a unit that `nobby` did not write, prints the two lines to add |
| `approvals off AGENT` | Removes the grants. Keeps the agent's requests |
| `approvals on AGENT` or `off AGENT`, for an agent whose unit a package installed | The changed unit is written to `/etc/systemd/system` as a copy, and the package's file is not changed. systemd then uses the copy, and an upgrade of the package no longer changes the agent's unit. Both paths are printed and the command asks before anything is made; `--yes` answers. With no input to read, nothing is changed and the exit status is 1 |
| `nobby remove AGENT` | Moves the agent's `requests` and `decisions` to `/var/lib/nobby-agents-harness/approvals-removed/AGENT.YYYYMMDDTHHMMSSZ`, the UTC time, which no command and no service reads, and removes its lines from `[standing]`. An agent created later with the same name gets no decision of the removed one. `nobby remove AGENT --purge` deletes the two directories. Through release 0.8.6.1 both commands left them, and a later agent of the same name was answered from them ([#111](https://github.com/dendrobates/nobby-agents-harness/issues/111)) |

Members of `nobby-approvers` answer requests without root. The user the harness creates for
an agent, `_nobby-agent-NAME`, and `nobby-agents` are never members, so such an agent cannot
answer a request. An agent whose unit runs as a person who is a member, with
`nobby adopt --user` or as release 0.8.3 adopted it in place, is kept from the decisions
directory by the sandbox's read-only view only. `nobby check` prints `WRONG` for such an
agent and exits with status 1; `nobby adopt`, `nobby user set` and `nobby approvals on` do
not refuse the user ([#75](https://github.com/dendrobates/nobby-agents-harness/issues/75)).
Do not run an agent as a member of `nobby-approvers`: `sudo nobby user set AGENT` gives it a
user of its own.

`nobby check` reports, for approvals: a missing group or directory, a decisions directory an
agent can write, an agent whose user is a member of `nobby-approvers`, a rules file that
does not parse, an agent unit without its grants.

## Rules file

`/etc/nobby-agents/approvals.conf`:

    [effects]
    reaches-outside = ask
    spends = ask
    deletes = ask

    [standing]
    scheduler.send-reply = approve

    [limits]
    longest = 7d

| Section | Key | Value |
|---|---|---|
| `[effects]` | An effect | `ask`, `approve` or `deny`, for every agent |
| `[standing]` | `<agent>.<action>` | `ask`, `approve` or `deny`, for that one action of that one agent |

Evaluation order:

1. Any matching `deny`.
2. The action's `[standing]` line.
3. The strictest rule among the action's effects.
4. With no matching line: `ask`.

Rules have no conditions.

| Effect | The action |
|---|---|
| `leaves-machine` | Sends data off the host |
| `reaches-outside` | Reaches a person or system that is not the owner's |
| `cannot-undo` | Is irreversible |
| `spends` | Costs money |
| `personal-data` | Reads or sends data about a person |
| `deletes` | Deletes something |

The list of effects is fixed.

## Answer a request

| Command | Effect |
|---|---|
| `nobby approvals list` | Pending requests. `--all`: every request |
| `nobby approvals show ID` | One request in full |
| `nobby approvals approve ID` | Approves |
| `nobby approvals deny ID [REASON]` | Denies |

- ID can be abbreviated to a unique prefix.
- `approve` is rejected for an action that a rule sets to `deny`.
- A request with no answer at its expiration is not approved.

## File a request from an agent

    from nobby_harness import approval

    a = approval.ask('scheduler', 'send-reply', key=thread_id,
                     effects=['reaches-outside', 'cannot-undo'],
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:
        if approval.take('scheduler', 'send-reply', thread_id): send(reply_text)
    elif a.pending:  pass        # the next run calls ask() with the same key and gets the same request
    else:            give_up()   # denied, expired, withdrawn or already used

| Call | Behavior |
|---|---|
| `approval.ask(...)` | Does not block. Writes the request and returns its current state. A later run of the agent reads the decision |
| `key` | Identifies one request. `ask` with the same key returns the same request |
| `approval.take(...)` | Consumes an approval. Returns true exactly once. Call it immediately before the action |

A decision applies to the `summary` and `detail` that were shown. If the agent changes
either, the decision no longer applies.

Not implemented: a command for `ask` and `take`. An agent in another language cannot file a
request ([#21](https://github.com/dendrobates/nobby-agents-harness/issues/21)).

## Answer from Slack: `nobby-approval-service.service`

Optional. The service posts each pending request to one Slack channel with Approve and Deny
buttons, posts one reminder before the request expires, and updates the message when the
request is answered.

1. Create a Slack app with Socket Mode enabled, the bot scope `chat:write`, and an app-level
   token with `connections:write`. Add the app to the channel.
2. Store the two tokens in the secret `approval-slack`:

        [slack]
        bot_token = ...
        app_token = ...

3. Write `/etc/nobby-agents/approval-service.conf`:

        [service]
        remind = 6h

        [slack]
        channel = <channel id>

        [approvers]
        <login> = <that person's Slack member id>

4. `sudo systemctl enable --now nobby-approval-service.service`

- The service opens an outbound WebSocket connection to Slack. It listens on no port.
- Buttons are posted only when the whole request fits in one message. A longer request is
  answered with `nobby approvals`.
- The `summary` and `detail` of each request are sent to Slack and retained there.
- Do not give an agent a webhook into the approvals channel, and do not grant an agent the
  bot token.

## Threats not mitigated

- An agent that holds a credential and network access performing the action without filing
  a request.
- An agent declaring fewer effects than the action has, or rewriting its own request file.
- An agent reading the pending requests of another agent that has the same Unix user. A
  requests directory belongs to its agent's user and gives other users no access, and the
  sandbox does not hide it from another agent of that user (`threat-model.md`).
- An agent unit that does not grant the rules file: the agent reads no rules, so a `deny`
  for its action is evaluated as `ask`. `nobby check` reports it.
