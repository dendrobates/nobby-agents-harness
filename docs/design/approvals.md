# Approvals: requests, rules and decisions

Status: built, released in 0.2.0. Decided by the maintainer 2026-11-14. Modules:
`nobby_harness/approval.py`, `nobby_harness/approve_cli.py`. Guide: `approvals.md`. Test
record: `trials/approvals.md`. The Slack frontend is specified in
`design/approval-service.md`. This note was rewritten on 2026-12-09 from the code; the
original proposal is in the history of this file.

Approvals are cooperative. An agent that holds a credential and network access can act
without filing a request. Enforcement requires a shared service that holds the credential
and checks the decision itself; see "Not implemented".

## Problem statement

Without a shared mechanism each agent implements its own: one saves a draft and never
sends, one enables all sending by the existence of a file in its own state directory, one
reads labels on a mail thread. None records who approved what, none expires, and none can
change from "ask every time" to "always approved" without a code change.

## Design rules

1. The agent always files a request. Whether a person is asked is decided by the owner's
   rules, not by the agent's code.
2. The agent receives a decision. It does not learn how the approver was reached or how the
   answer arrived.
3. An agent cannot write a decision, for its own request or another agent's.
4. A request with no answer at its expiration is not approved.
5. A decision applies to the hash of the request. A changed request needs a new decision.
6. A rule is written against an effect of an action, not against an agent, so one rule
   covers every agent.
7. The rules file has no conditions and no logic. A declarative policy language, if one is
   adopted, compiles to this file.

## Library interface: `nobby_harness.approval`

    from nobby_harness import approval

    a = approval.ask('scheduler', 'send-reply', key=thread_id,
                     effects=['reaches-outside', 'cannot-undo'],
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:
        if approval.take('scheduler', 'send-reply', thread_id): send(reply_text)
    elif a.pending:  pass
    else:            give_up()

| Call | Behavior |
|---|---|
| `ask(agent, action, key=, effects=, summary=, detail=, expires=)` | Does not block. Writes the request, or returns the existing request with the same `agent`, `action` and `key`. Returns a `Result` |
| `take(agent, action, key)` | Consumes an approval. Returns true exactly once. Evaluated against the rules and decision at the time of the call |
| `withdraw(agent, action, key)` | Withdraws a request |

| Argument | Meaning |
|---|---|
| `agent` | The agent's name. An agent can write only its own requests directory |
| `action` | The kind of action, such as `send-reply` |
| `key` | Identifies one request among the agent's requests for that action |
| `effects` | One or more effects from the fixed list. A request with none raises `approval.Refused` |
| `summary` | One line an approver decides from |
| `detail` | The full text the agent will act on |
| `expires` | How long the request stays pending: `30m`, `12h`, `2d`. No default. `[limits] longest` caps it |

`Result.state` is `pending`, `approved`, `denied`, `expired`, `withdrawn` or `used`.
`Result` also has `by`, `at`, `reason` and `rule`.

- A request file is at most 1 MiB.
- If the agent's process exits between `take` and the action, the action is not performed
  and is not repeated.
- A used or withdrawn request is not approved again unless the agent files a different
  request under the same key.
- With no requests directory the agent can write, `ask` raises `approval.NotSetUp`.
- A new request that the rules do not settle sends one notification through
  `nobby_harness.notify`.

## Effects

| Effect | The action |
|---|---|
| `leaves-machine` | Sends data off the host |
| `reaches-outside` | Reaches a person or system that is not the owner's |
| `cannot-undo` | Is irreversible |
| `spends` | Costs money |
| `personal-data` | Reads or sends data about a person |
| `deletes` | Deletes something |

The list is fixed in `approval.EFFECTS`. It is extended only by adding a word with a
definition. A word is never redefined. The agent declares the effects in the call.

## Rules file

`/etc/nobby-agents/approvals.conf`, parsed by `nobby_harness.config`, written by root. It is
not a secret: `nobby approvals` and every agent read the same file.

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
| `[effects]` | An effect | `ask`, `approve` or `deny` |
| `[standing]` | `<agent>.<action>` | `ask`, `approve` or `deny` |
| `[limits]` | `longest` | The maximum `expires` |

Evaluation order:

1. A `deny` on any of the action's effects or on its `[standing]` line.
2. An approver's decision on this request. It takes precedence over a `[standing]` approval.
3. The action's `[standing]` line.
4. The strictest rule among the action's effects: `ask` before `approve`.
5. With no matching line, or no rules file: `ask`.

## Owner commands

| Command | Effect |
|---|---|
| `nobby approvals on AGENT` | Creates the agent's two directories and, if absent, the rules file. Adds the grants to the agent unit |
| `nobby approvals off AGENT` | Removes the grants |
| `nobby approvals list [--all]` | Pending requests, or every request with its final state |
| `nobby approvals show ID` | One request |
| `nobby approvals approve ID`, `deny ID [REASON]` | Writes the decision |
| `nobby check` | Reports a missing group or directory, a decisions directory an agent can write, a rules file that does not parse, a unit without its grants |

- ID may be a unique prefix.
- A later decision replaces an earlier one while the request is pending.
- `approve` against a `deny` rule is rejected, and the message names the rule.
- Decisions are written by root and by members of `nobby-approvers`. The Unix user that
  agents run as is never a member.

## Storage

Root: `/var/lib/nobby-agents-harness/approvals`, owned by root, outside the agents' state
directories.

| Path | Owner, group, mode | Written by | Read by |
|---|---|---|---|
| `<root>/<agent>/requests/` | The agents' Unix user, `nobby-approvers`, 2750 | The agent | Approvers |
| `<root>/<agent>/decisions/` | root, `nobby-approvers`, 2775 | Approvers | The agent |

- The owner creates both directories with `nobby approvals on`. An agent never creates
  them.
- The agent unit grants the requests directory with `--rw` and the rules file with `--ro`.
  The sandbox shows the approvals root read-only, so the agent reads its decisions directory
  with no grant.
- The parent directories are owned by root, so an agent cannot replace a decisions
  directory.
- A decision file names the request and has a hash over the request's action, key, effects,
  summary and detail. `approval.py` accepts a decision only when the hash equals the hash of
  the current request.
- `nobby approvals` and the approval service accept a file as a request only when every
  field has the correct type, its ID equals the ID derived from agent, action and key, and
  its hash equals the hash recomputed from the displayed fields. Any other file is not
  displayed and blocks no other request. `nobby check` counts such files. The same applies
  to a file nested deeper than the reader descends, and to a file with a timestamp the host
  cannot represent.
- An agent can make its own requests directory unreadable. That agent's requests are then
  not displayed; other agents' are. `nobby check` names the directory.
- `nobby approvals show` prints terminal control characters and bidirectional override
  characters escaped, as `\x1b` or `‮`.
- Requests and decisions are retained after they are settled.

## Threats not mitigated

- An agent acting without filing a request.
- An agent declaring fewer effects than the action has.
- An agent rewriting its own request file, including its expiration time.
- An agent reading another agent's requests. All agents run as one Unix user
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)).
- An agent unit that does not grant the rules file: the agent reads no rules, and a `deny`
  for its action is evaluated as `ask`. No request is approved without an approver in that
  case. `nobby check` reports the unit.

## Not implemented

- Enforcement. A shared service holds the credential for an action, such as sending mail,
  derives the action's effects itself, evaluates the owner's rules, and performs the action
  only with a decision on record. The agent then declares no effect and holds no credential.
  Sending mail is the first planned capability (decision 8). The interface of
  `approval.ask` does not change.
- Approval by more than one person, and delegation.
- Editing a request while answering it. The approver denies with a reason and the agent
  files a new request.
- Open questions to the approver. A decision is approve or deny.
- A command for `ask` and `take`, for an agent in another language
  ([#21](https://github.com/dendrobates/nobby-agents-harness/issues/21)).

Not verified in this rewrite: whether each request and decision is sent as a telemetry
event. The original proposal specified one event per request and per decision, with agent,
action, effects, rule, outcome and time to answer, and listed it as a later step.

## Design decisions (2026-11-14)

1. The first version is answered from a terminal on the host. The approval service came
   after.
2. The list of effects starts with the six above.
3. Rule precedence: `deny`, then the action's `[standing]` line, then the strictest effect.
4. A request with no answer is not approved. No setting changes that.
5. root and members of `nobby-approvers` write decisions.
6. The first agent to use approvals was the one with the enabling file.
7. A decision is approve or deny, with an optional reason on deny.
8. Sending mail is the first capability to move into a service. Direction only.

## Implementation steps

1. `nobby_harness.approval`, with tests: filing, the request hash, expiration, evaluation
   against the rules. Built.
2. The owner command, and packaging of the group and the directories. Built.
3. The first agent files requests in place of its enabling file.
