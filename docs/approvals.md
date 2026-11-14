# Approvals: an agent asks its owner before it acts

Status: a design proposal, first drafted 2026-11-14. Nothing here is built.

## The problem

An agent that may only prepare work is safe and limited. An agent that may act on its own is
useful and has to be trusted completely. Most real work sits between the two: the agent should
do the work, and a person should say yes before the part that cannot be taken back.

Without a shared way to ask, every agent invents one. The author's own agents did, each
differently:

- One never sends. It saves a draft in the owner's mail program and stops.
- One has a file whose existence turns all sending on. It is all or nothing, and it lives in the
  agent's own state folder.
- One takes instructions from labels the owner puts on a mail thread.
- All of them push an alert and hope the owner sees it.

None of these records who approved what. None expires. None can be turned from "always ask" to
"this is fine from now on" without editing the agent. And an owner with five agents has five
habits to remember.

## The rules

The harness supplies mechanism. The user supplies policy.

- **The agent always asks.** Whether a person is asked is the owner's policy, not the agent's
  code. An owner who trusts an action grants it a standing approval; the agent's code does not
  change.
- **The agent never learns how the owner is asked or how the answer came.** It gets a decision.
- **An agent cannot answer its own request,** or another agent's. Decisions are written where no
  agent can write.
- **Silence is never consent.** A request nobody answers ends as not approved.
- **An approval covers exactly what was shown.** If the agent changes what it is asking for, the
  earlier answer no longer applies.

## What an approval is not

- **Not a notification.** An alert tells the owner something. An approval asks and waits for an
  answer. An approval request uses the notification service to reach the owner.
- **Not containment.** In its first form this service is cooperative: it organizes agents that
  ask. It does not stop an agent that acts without asking. What an agent is able to do is set by
  its grants. The later direction below closes that gap.

## The interface

Agents are short runs started by a timer, and an answer may take hours. So asking does not
wait. The agent files a request and ends its run. A later run reads the answer.

    from nobby_harness import approval

    a = approval.ask('send-reply', key=thread_id,
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:   send(reply_text)
    elif a.pending:  pass        # nothing yet; the next run asks again and gets the same request
    else:            give_up()   # denied or expired

- `action` (here `send-reply`) names the kind of thing being asked. Policy is written against it.
- `key` identifies this one request among the agent's requests of that kind. Asking again with
  the same key returns the same request, so an agent that runs every ten minutes does not ask
  every ten minutes.
- `summary` is one line the owner can decide from. `detail` is the full text to review.
- `expires` is how long the question stays open. With no built-in value: the agent states it, and
  the owner's policy may shorten it.
- The result is one of: pending, approved, denied, expired. With it come when it was decided and,
  for an approval by policy, that no person was asked.

There is one more call, `approval.withdraw(action, key)`, for a request that no longer matters.

## Policy

One settings file, read through the shared loader (`nobby_harness.config`), named `approvals`.

    [standing]
    mail-drafts.send-reply = ask
    scheduler.send-reply = approve
    scheduler.cancel-meeting = ask

    [limits]
    longest = 7d

- `[standing]` maps `<agent>.<action>` to `ask`, `approve` or `deny`. `approve` is a standing
  approval: the agent's request is answered at once and recorded as approved by policy. `deny`
  switches an action off without touching the agent.
- An action with no line is `ask`. Nothing is approved until the owner's file says so.
- A standing approval is the general form of the on/off file one agent has today. It is per
  agent and per action, it is in one place, and removing the line takes it back.

## How the owner sees and answers

Surfaces are separate from the core, the same way notification channels are.

- **Reaching the owner.** A new request that policy does not answer sends one alert through
  `notify.sh`, at a priority the agent gives. The alert says an answer is wanted and how to give
  it.
- **Answering, first form.** A command for a person:

        nobby-approve list
        nobby-approve show <id>
        nobby-approve yes <id>
        nobby-approve no <id> [reason]

- **Answering, later forms.** From the phone, or from a dashboard. Each needs something that
  listens outside the agents, which is the service described below. Which of the notification
  channels can carry an answer back, and how, has to be checked against each service before it is
  designed.

## Where requests and decisions live

No new process is needed for the first form. It is files and permissions.

- A request is a file the agent writes in a folder only that agent's sandbox can write:
  `harness/approvals/<agent>/requests/`.
- A decision is a file in `harness/approvals/<agent>/decisions/`, owned by root. No agent can
  write there, inside its sandbox or outside it.
- A decision names the request and carries a hash of the request's action, key, summary and
  detail. The library accepts a decision only when the hash matches what the agent is asking
  now. That is what makes an approval cover exactly what was shown.
- Requests and decisions are kept after they are settled. They are the record of what was asked,
  what was answered and when.

One known weakness: all agents run as one user today, so an agent can read another agent's
requests. It cannot write them. Separating what agents can read belongs to the confinement work.

## Telemetry and the record

Each request and each decision is an event in the same telemetry as model calls: the agent, the
action, the outcome, how long the answer took, and whether a person or policy gave it. The
summary and detail stay on the machine unless the owner's policy says otherwise, as with every
other content field (see `oversight.md`).

"How often does this agent ask, how often is it refused, how long do I take to answer" then needs
no extra code. It is also the evidence for when to grant a standing approval.

## A later direction: a service that holds the capability

Two things are missing from the first form.

- **Answers from anywhere.** Something has to listen for the owner's answer when it does not come
  from a terminal on the machine. That is a small approval service running outside the agents.
  It takes answers from a surface and writes the decision files. Agents and the interface do not
  change.
- **Enforcement.** Today an agent that holds the means to act can act without asking. The
  stronger design gives the capability to a service, not to the agent: the agent asks the service
  to send the message, and the service sends it only with an approval on record. That is the same
  shape as the model broker already planned. It turns approval from a convention into a control.

The first form is built so that both can follow without changing an agent: the agent already
only asks and reads an answer.

## Left out, on purpose

- Approval by more than one person, and delegation.
- Changing a request while answering it ("yes, but with this edit"). The owner denies with a
  reason and the agent asks again.
- Asking for information. This service asks yes or no, not open questions.

## Open questions

1. Is answering from a terminal on the machine enough for a first version, or is an answer from
   the phone the point, so the service comes first?
2. Standing approvals in the owner's settings, as proposed: is `<agent>.<action>` the right grain?
3. A request nobody answers ends as not approved, always. Should the owner be able to set
   otherwise for an action? The proposal says no.
4. Who may answer: root only, or the owner's own login without sudo?
5. Which existing agent is the first user: the one that drafts and never sends, or the one with
   the on/off file?
6. Yes or no only, as proposed, or a short list of choices the agent supplies?
