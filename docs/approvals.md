# Approvals

An agent asks before it does something that matters, and a person answers. The owner
writes the rules for what needs a yes. The agent's code does not change when the rules do.

**Approvals are cooperative today.** They organize agents that ask. They do not stop an
agent that holds the means to act and does not ask. What an agent can do is set by its
grants. Enforcement by a service that holds the capability is planned.

## Set it up

    sudo nobby approvals on AGENT
    sudo adduser YOUR-LOGIN nobby-approvers

`on` creates the agent's request and decision directories, creates the rules file if there
is none, writes the two grants the agent needs into its unit, and restarts the agent if it
is running. For a unit the harness did not write, it prints the two lines for you to add.
`sudo nobby approvals off AGENT` removes the grants and keeps the agent's requests.
Members of `nobby-approvers` can answer without sudo. The agents' user is never a member, so no agent can answer.

    nobby check

`nobby check` reports what is wrong in every part. For approvals: a missing group or directory, a decisions directory an agent
could write, rules that do not parse, a unit without its grants.

## Write the rules

`/etc/nobby-agents/approvals.conf`:

    [effects]
    reaches-outside = ask
    spends = ask
    deletes = ask

    [standing]
    scheduler.send-reply = approve

    [limits]
    longest = 7d

- `[effects]` sets a rule for every agent at once: `ask`, `approve` or `deny`.
- `[standing]` sets one agent's one action: `<agent>.<action>`.
- Order: any `deny` wins. Then the action's own `[standing]` line. Then the strictest
  of its effects.
- Anything with no line is `ask`. Nothing is approved until this file says so.
- There are no conditions. A rule that needs one is `ask`, and a person decides.

The effects are a fixed list:

| Effect | The action |
|---|---|
| `leaves-machine` | sends data off this machine |
| `reaches-outside` | reaches a person or system outside the owner's own |
| `cannot-undo` | cannot be undone |
| `spends` | costs money |
| `personal-data` | reads or sends data about a person |
| `deletes` | removes something |

## Answer a request

    nobby approvals list              what is waiting (--all: every request)
    nobby approvals show ID           one request in full
    nobby approvals approve ID
    nobby approvals deny ID [REASON]

An ID can be shortened to its first characters. A yes against a `deny` rule is refused.
A request nobody answers ends as not approved.

## Ask from an agent

    from nobby_harness import approval

    a = approval.ask('scheduler', 'send-reply', key=thread_id,
                     effects=['reaches-outside', 'cannot-undo'],
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:
        if approval.take('scheduler', 'send-reply', thread_id): send(reply_text)
    elif a.pending:  pass        # the next run calls ask() with the same key and gets the same request
    else:            give_up()   # denied, expired, withdrawn or already used

- Asking does not wait. The agent files the request and ends its run. A later run reads
  the answer.
- `key` identifies one request. Asking again with the same key returns the same request.
- `take` consumes an approval: it succeeds exactly once. Call it just before acting.
- An approval covers exactly what was shown. If the agent changes the summary or the
  detail, the earlier answer no longer applies.

There is no command for this yet, so an agent in another language cannot ask (issue #21).

## Answer from Slack

Optional. `nobby-approval-service.service` posts each waiting request to one Slack
channel with Approve and Deny buttons, sends one reminder before it expires, and updates
the message when it is answered.

1. Create a Slack app with Socket Mode on, the bot scope `chat:write`, and an app-level
   token with `connections:write`. Add the app to the channel.
2. Put the two tokens in the secret `approval-slack`:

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

The machine opens the connection outward, so no port is exposed. Buttons appear only when
the whole request fits in the message; a longer one is answered from the terminal. The
summary and detail of each request are sent to Slack and kept there.

Keep agents out of the approvals channel: give them no webhook into it, and never grant
an agent the bot token.

## What it does not prevent

- An agent that holds a credential and the network acting without asking.
- An agent understating its effects, or rewriting its own request file.
- An agent reading another agent's pending requests. All agents run as one user.
- An agent whose unit lacks the rules file sees no rules, so a `deny` meant for it
  becomes `ask`. `nobby check` reports it.

Why it is built this way: `design/approvals.md` and `design/approval-service.md`. The
dated test runs: `trials/approvals.md`.
