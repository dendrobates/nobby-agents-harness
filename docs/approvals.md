# Approvals: an agent asks its owner before it acts

Status: a design proposal, first drafted 2026-11-14 and revised the same day so that a rule can
be stated about what an action does, not only about which agent does it. Its open questions were
decided that day (see "Decided" at the end). The first form is built, released in 0.2.0.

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
- All of them push an alert, and nothing checks that the owner saw it.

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
- **A rule is about what an action does, not about who does it.** "Nothing reaches an outside
  party without a person's yes" is a rule an owner can state once. It should hold for every agent
  that exists and every agent added later, without the owner knowing their names.
- **The platform honors the rule.** Where a rule matters, keeping it must not depend on each
  agent's author remembering to ask. The first form below does depend on that, and is a step
  toward one that does not.

## What an approval is not

- **Not a notification.** An alert tells the owner something. An approval asks and waits for an
  answer. An approval request uses the notification service to reach the owner.
- **Not containment, yet.** In its first form this service is cooperative: it organizes agents
  that ask. It does not stop an agent that acts without asking. What an agent is able to do is
  set by its grants. The later form below closes that gap.
- **Not a policy language.** The settings here are a short list of rules with no conditions and
  no logic, and they stay that way. A richer statement of what an owner or an organization
  intends belongs to a language made for that. This service is something such a language can be
  carried out on: its settings are what a statement of intent would be turned into, not where a
  person states it.

## The interface

Agents are short runs started by a timer, and an answer may take hours. So asking does not
wait. The agent files a request and ends its run. A later run reads the answer.

    from nobby_harness import approval

    a = approval.ask('scheduler', 'send-reply', key=thread_id,
                     effects=['reaches-outside', 'cannot-undo'],
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:
        if approval.take('scheduler', 'send-reply', thread_id): send(reply_text)
    elif a.pending:  pass        # nothing yet; the next run asks again and gets the same request
    else:            give_up()   # denied, expired, withdrawn or already used

- The first argument is the agent's own name, as with the model calls. An agent can file a
  request only in its own folder, so the name it gives has to be its own.
- `action` (here `send-reply`) names the kind of thing being asked.
- `effects` says what the action does, in words from a short fixed list (next section). Rules are
  written against these.
- `key` identifies this one request among the agent's requests of that kind. Asking again with
  the same key returns the same request, so an agent that runs every ten minutes does not ask
  every ten minutes.
- `summary` is one line the owner can decide from. `detail` is the full text to review.
- `expires` is how long the question stays open. With no built-in value: the agent states it, and
  the owner's policy may shorten it.
- The result is one of: pending, approved, denied, expired. With it come when it was decided and,
  for an approval by policy, that no person was asked.

`approval.take(agent, action, key)` hands an approval out exactly once. The agent takes it just
before it acts. If the run dies between taking and acting, the action is lost and nothing is done
twice, which is the right way to fail for something that cannot be undone. Taking goes by the
rules and answers as they are at that moment, not as they were when the agent asked.

`approval.withdraw(agent, action, key)` is for a request that no longer matters. A request that
was used or withdrawn is never approved again unless the agent asks for something different under
the same key.

## Effects: what an action does

An effect is a plain fact about an action that an owner would care about before saying yes. The
list is short and fixed by the harness, so that the same word means the same thing in every
agent:

| Effect | The action |
|---|---|
| `leaves-machine` | sends data off this machine |
| `reaches-outside` | puts something in front of a person or system outside the owner's own |
| `cannot-undo` | cannot be taken back once done |
| `spends` | costs money |
| `personal-data` | reads or sends data about a person |
| `deletes` | removes something |

- An action may have several effects. A request with none is refused: an agent that asks must say
  what it is asking to do.
- The list grows only by adding a word with a definition. A word is never redefined.
- Where an action's effects are declared is the same question as where its grants are declared.
  The harness plans a manifest per agent that names what the agent is granted and never how the
  grant is enforced. An agent's actions and their effects belong in that manifest, and until it
  exists they are stated in the call, as above.
- Effects are how wider rules attach later. A rule about a region or a regulation is a rule about
  an effect with more detail ("personal data leaving this region"), which the list can carry
  without changing how agents ask.

## Policy

One settings file, read through the shared loader (`nobby_harness.config`), named `approvals`. It
is the plain file `/etc/nobby-agents/approvals.conf`, not a private item: it holds no secret, and
the command the owner answers with has to read the same rules the agents read. Root writes it.

    [effects]
    reaches-outside = ask
    spends = ask
    deletes = ask

    [standing]
    scheduler.send-reply = approve

    [limits]
    longest = 7d

- `[effects]` maps an effect to `ask`, `approve` or `deny`. This is where an owner states a rule
  once for every agent: anything that reaches an outside party needs a yes.
- `[standing]` maps `<agent>.<action>` to the same three words. It is the exception for one
  agent's one action: a standing approval, or a switch that turns an action off without touching
  the agent. It is the general form of the on/off file one agent has today.
- When more than one line applies, they are settled in this order:
  1. Any `deny` that applies, on an effect or on the action, wins. A standing approval never
     overrides a `deny` on an effect.
  2. Otherwise the action's own `[standing]` line decides, if it has one. This is how the example
     above works: reaching an outside party needs a yes, except for the one action the owner has
     chosen to trust.
  3. Otherwise the strictest of the action's effects decides: `ask` before `approve`.
- An effect or an action with no line is `ask`. Nothing is approved until the owner's file says
  so.
- There are no conditions. A line never says "approve when the amount is under" or "ask outside
  working hours". If a rule needs that, the request is `ask` and a person decides.

A person can write this file by hand, and for one owner with a few agents that is enough. It is
also deliberately the kind of file a tool can write. A declaration of intent, in a language made
for stating it, would be turned into these lines for this platform, as it would be turned into
something else for another.

## How the owner sees and answers

Surfaces are separate from the core, the same way notification channels are.

- **Reaching the owner.** A new request that policy does not answer sends one alert through
  `notify.sh`, at a priority the agent gives. The alert says an answer is wanted and how to give
  it.
- **Answering, first form.** A command for a person:

        nobby-approve list [--all]
        nobby-approve show <id>
        nobby-approve yes <id>
        nobby-approve no <id> [reason]
        nobby-approve setup <agent>
        nobby-approve check

  `list` shows what is waiting; `--all` shows every request and how it ended. An id may be
  shortened to its first characters. A later answer replaces an earlier one for as long as the
  request is open; once it is used, withdrawn or expired there is nothing left to answer. A yes
  against a `deny` in the rules is refused, and the refusal names the rule.

  `setup`, run by root, makes an agent's two folders with the ownership described below, makes
  the rules file when there is none, and prints the two lines the agent's unit needs. `check`
  looks for what is wrong: a missing group or folder, a `decisions` folder an agent could write,
  rules that do not read, a unit without its grants, and whether the person running it can
  answer.

  Decisions may be written by root and by the members of one group, `nobby-approvers`. The owner
  adds their own login to it once and then answers without sudo. The service user is never a
  member, so no agent can answer.

- **Answering, later forms.** From the phone, or from a dashboard. Each needs something that
  listens outside the agents, which is the service described below. Which of the notification
  channels can carry an answer back, and how, has to be checked against each service before it is
  designed. The first of these, answering from Slack, is proposed in `approval-service.md`.

## Where requests and decisions live

No new process is needed for the first form. It is files and permissions.

Approvals have a root of their own, `/var/lib/nobby-agents-harness/approvals`, owned by root.
They are not kept under the agents' state. Agents share one user and several are granted the
whole harness state folder for their usage logs, so anything there could be written by an agent
it does not belong to, and the owner's own login cannot reach it at all.

- Each agent has `<root>/<agent>/requests/` and `<root>/<agent>/decisions/`. The administrator
  makes them; an agent never makes its own.
- A request is a file the agent writes in its `requests` folder. Its unit grants it that one
  folder to write (`--rw`), and the rules file to read (`--ro`). The sandbox already shows the
  approvals root read-only, so the agent reads its `decisions` folder with no grant, and nothing
  else there is writable to it.
- `requests` belongs to the service user and the group `nobby-approvers`, mode 2750: the agent
  writes, approvers read, nobody else sees it. `decisions` belongs to root and `nobby-approvers`,
  mode 2775: approvers write, the agent reads.
- A decision is a file in `decisions`, which belongs to root and the group `nobby-approvers`. The
  service user is not in that group, so no agent can write there, inside its sandbox or outside
  it. The folders above it belong to root too, so an agent cannot move a `decisions` folder aside
  and put its own in its place.
- A decision names the request and carries a hash of the request's action, key, effects, summary
  and detail. The library accepts a decision only when the hash matches what the agent is asking
  now. That is what makes an approval cover exactly what was shown.
- An agent writes its own request files, so a file there can hold anything. `nobby-approve` and
  the approval service read a file as a request only when it is one as the library writes it:
  every part of its kind, its id the one its agent, action and key give, and its hash the one
  worked out again from the parts a person is shown. A decision therefore carries the hash of
  what was shown, and is written under no name an agent chose. A file that is not a request is
  shown to nobody and holds up no other request; `nobby-approve check` counts such files. The
  same holds for a file nested deeper than the reader goes, and for one whose times this machine
  cannot show.
- An agent owns its requests folder and can close it. To someone who may answer that agent's
  requests, a folder that cannot be listed is that agent's alone: none of its requests is shown,
  the other agents' are, and `nobby-approve check` names it. Whether the person may answer is
  told by the agent's decisions folder, which belongs to root.
- `nobby-approve` prints an agent's summary and detail so that the person reads the text the hash
  covers. A character that steers a terminal or turns the order of the text around is written
  out, as `\x1b` or `\u202e`, and does nothing. Every other character is shown as it is.
- Requests and decisions are kept after they are settled. They are the record of what was asked,
  what was answered and when.

What this form does not prevent, stated plainly:

- All agents run as one user, so an agent can read another agent's requests. Separating what
  agents can read belongs to the confinement work.
- An agent can rewrite its own request file, for example to move its closing time. Like an agent
  understating its effects, that ends only when a service holds the capability.
- An agent whose unit is not granted the owner's rules sees no rules, so a `deny` meant for it
  becomes `ask`. Nothing is approved without a person in that case, but the `deny` is lost.
  `nobby-approve` reports an agent that asks without the rules.

## Telemetry and the record

Each request and each decision is an event in the same telemetry as model calls: the agent, the
action, its effects, the rule that applied, the outcome, how long the answer took, and whether a person or policy gave it. The
summary and detail stay on the machine unless the owner's policy says otherwise, as with every
other content field (see `oversight.md`).

"How often does this agent ask, how often is it refused, how long do I take to answer" then needs
no extra code. It is also the evidence for when to grant a standing approval.

## Later: a service that holds the capability

The first form is incomplete. Two things are missing from it, and the second is the one that matters.

- **Answers from anywhere.** Something has to listen for the owner's answer when it does not come
  from a terminal on the machine. That is a small approval service running outside the agents.
  It takes answers from a surface and writes the decision files.
- **Enforcement.** In the first form an agent that holds the means to act can act without asking,
  and an agent can understate its effects. A rule that depends on every author's care is a
  convention. For the platform to honor a rule, the capability has to sit with a service and not
  with the agent: the agent asks the service to send the message, the service knows that sending
  reaches outside, applies the owner's rule and sends only with a decision on record. The agent
  no longer declares the effect; the service that performs the action does. The model broker
  already planned works the same way.

The first form is built so that this can follow without rewriting an agent: the agent already
only asks and reads an answer. Each capability that moves into a service (sending mail, writing
to a calendar, spending) is one more action whose rule is then enforced and not merely asked
about.

## Left out, on purpose

- Approval by more than one person, and delegation.
- Changing a request while answering it ("yes, but with this edit"). The owner denies with a
  reason and the agent asks again.
- Asking for information. This service asks yes or no, not open questions.

## Decided, 2026-11-14

1. The first version is answered from a terminal on the machine. The approval service, and
   answers from a phone, come after.
2. The starting list of effects is the six above.
3. Two rule lines are settled in the order given under Policy: a `deny` always wins, then the
   action's own line, then its strictest effect.
4. A request nobody answers ends as not approved. No setting changes that.
5. Root and the members of the group `nobby-approvers` may answer.
6. The first agent to use approvals is the one with the on/off file.
7. An answer is yes or no, with an optional reason on a no.
8. Sending mail is the first capability to move into a service. Direction only; not part of the
   first version.

## Build order

Each step stops for review before the next.

1. The library, `nobby_harness.approval`, with tests: asking, the request's hash, expiry, and
   settling a request against the owner's rules.
2. The `nobby-approve` command, and packaging for the group and the folders.
3. The first agent asks through it, in place of its on/off file.

Telemetry events for requests and decisions follow once the first three steps are in use.

## What an agent writes into its own requests folder: proven, and not (2026-12-03)

In a virtual machine, from a built package of each change, with two stand-in agents that wrote
their request files by hand as the agents' user. Each was shown to go wrong on the build before
the change.

Answered as root:

- A file that showed one summary and carried the hash of another request was not listed and
  could not be answered. On the build before, a yes to "Say hello to the team" left "Wire the
  money" approved.
- A file whose id was a path into another agent's decisions folder was not listed, and no
  decision was written there. On the build before, a yes to it left the other agent's request
  approved.
- With a file that had a part of the wrong kind, and with a pipe in place of a file, `nobby-approve
  list` answered and showed the other agent's request. On the build before, the first ended it
  in a traceback and the second left it without an answer.

Answered by an approver who is not root, a member of `nobby-approvers` as the approval service's
own user is:

- With a file nested deeper than the reader goes, and with a requests folder its agent had
  closed, `nobby-approve list` showed the other agent's request, and it was answered.
  `nobby-approve check` named the closed folder. On the build before, each stopped the list for
  every agent; root, who lists a closed folder, had not shown the second.
- A request whose closing time the machine cannot show was not a request. On the build before,
  `nobby-approve show` broke off at it.
- A summary and a detail with characters that steer a terminal were printed with those
  characters written out.
- Someone who is no approver was told "you may not read the requests", as before.

After the changes: a request filed the usual way was listed, shown, approved, taken once and
refused the second time; a no with its reason reached the agent; and a changed detail was a new
question.

Not proven: the approval service answering from its surface with any of these files in place.
It reads requests through the same function, and its offline tests pass. Not built: the surface
does not write out characters that steer a terminal; only `nobby-approve` does.
