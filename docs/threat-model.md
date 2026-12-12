# The threat model

Status: decided by the maintainer 2026-11-20. It describes `main` as it stands; the
shared-service contract is noted where it changes an answer.

## Scope of this document

This document states, for the harness as a whole: the trusted parties, the assumptions about
an agent, and for each security property whether it is enforced outside the agent, depends on
the agent's own code, or is not enforced.

It specifies no fix. Each property that is not enforced is addressed in its own design note.

## Parties

- **The owner.** Whoever is root on the machine. The owner controls unit files, installed
  software, settings and rules.
- **An approver.** A person the owner adds to the group that may answer approval
  requests. An approver can answer a request from any agent and can change nothing else.
- **The harness.** The packaged code, and what its install script and its setup commands make as
  root.
- **A shared service.** A program that holds a secret or the means to act, outside every agent,
  as a user of its own. The approval service is the one on `main`.
- **An agent.** A unit that runs the owner's or another author's code, part of whose decisions
  are made by a model at run time.
- **Outside parties.** Whoever wrote the text an agent reads, and the outside systems an agent
  or a service communicates with.

## Assumptions about an agent

An agent is not trusted.

- **Prompt injection.** An agent that reads text from an outside party can be caused to
  attempt any operation its grants allow. This is a design assumption, not a description of
  every agent.
- **Defects.** An agent has bugs, runs twice, exits part way through a task, and makes a wrong
  decision with no prompt injection.

These are distinct failure modes. A check implemented in the agent's own code is effective
against a defect and not against prompt injection.

No property marked enforced depends on an agent following its instructions.

## Status values: enforced, cooperative, open

- **Enforced.** A boundary outside the agent's control prevents the prohibited operation,
  including when the agent deliberately attempts it.
- **Cooperative.** Implemented in the agent's own code. Effective against defects only.
- **Open.** Not enforced.

## Trusted components

A property marked enforced holds only if these can be trusted:

- The kernel and systemd.
- Root, and every package installed on the machine, this one included.
- bubblewrap, wherever the sandbox is what holds a property.
- The owner's unit files and settings. A grant written there is given.
- Each shared service's code, with that service's secret and with everything agents send it.
- The key proxy, with the keys it holds, and the egress proxy, with each agent's egress allowlist.
- The telemetry proxy, with the key of the backend it exports to and with every span agents send
  it; and `run-span`, which runs as UID 0 in a unit of the harness when an agent's unit stops.
- The login of every person who may answer an approval.
- The frontend an approval is answered from: the outside chat service, the application
  registered there, and each approver's account on it. Whoever controls one of those can answer.
- The model provider, which sees every prompt sent to it.
- The model runtime an agent starts, with what that agent can reach and no more. It runs inside
  the agent's sandbox, so it is not trusted with the rest of the machine.

## Out of scope

- Root or the kernel being compromised, and physical access to the machine.
- An owner who grants too much. The harness supplies the means and does not judge a grant.
- A package or a shared service written with bad intent.
- Whether an agent's decision was a good one. Containment limits what a wrong decision can
  reach; it does not make the decision right.
- What an outside system does with an action it was correctly sent.
- An agent using up what its unit's limits allow.
- Timing and other side channels.

## Security properties and their status

| Property | Status | Enforced by | Not covered |
|---|---|---|---|
| An agent reaches only the files it was granted | Enforced inside the sandbox | The sandbox's file view | Nothing inside the sandbox: the state and configuration roots are hidden whether or not the unit names them (`design/measured-baseline.md`). The approvals root is not hidden; that is in the row on another agent's state. |
| An agent cannot reach a socket under `/run` it was not granted, or see the host's processes | Enforced inside the sandbox, except where a unit adds a path back or keeps the host's PID namespace | An empty `/run` and the agent's own PID and IPC namespaces | Nothing beyond those stated exceptions. |
| An agent cannot reach a local service it was not granted | Open | Nothing | Agents share the host's network namespace. Every localhost port and every abstract socket is reachable, so a local service with no authentication of its own is open to every agent. An egress allowlist does not change this: an agent with an egress allowlist still reaches 127.0.0.1. |
| An agent reaches only the outside hosts it was granted | Enforced for an agent with an egress allowlist. Open for an agent without one. | The unit's `IPAddressDeny=` and `IPAddressAllow=` settings, which systemd enforces, and the egress proxy (`private-network.md`) | An agent has an egress allowlist only when its owner sets one: `nobby adopt` does unless told otherwise, `nobby new` does not. An agent can send any data it holds to a host on its allowlist. For a `CONNECT` request the egress proxy authorizes the TCP destination only: it does not see the TLS server name or the HTTP `Host` header inside the tunnel, so an agent can reach another host at the same address as a listed host where the server allows it. A command run with `nobby exec` has no egress allowlist. An agent with DNS allowed can exfiltrate data in DNS queries. |
| An agent cannot read another agent's state or secrets | Enforced by the sandbox only | The sandbox's file view | All agents run as one user, so the kernel's file permissions separate nothing. Anything running outside the sandbox as that user, and anything it can be asked to do over a local port, is not separated at all. Approval requests are not separated even inside the sandbox: every agent's requests directory belongs to the shared user and the sandbox does not hide the approvals root, so any agent can read another agent's pending requests, the text of outgoing mail included. The shared model sign-in is writable by every agent that calls the model, so one agent can change the credential the others use; that does not enlarge what the credential permits. |
| An agent cannot widen its own authority | Enforced, with one exception | Unit files and the secrets directory (`/etc/nobby-agents/private`) belong to root; units set no-new-privileges | Code that another unit runs, where a unit makes it writable to an agent: that agent gains the other unit's grants. The probe reports writable code; the sandbox does not refuse it. |
| An agent cannot change its own code | Enforced where the code is under the read-only system view. Open where a unit makes it writable. | The sandbox's read-only view | Writable code gives the agent no new access. It changes what the agent attempts, and it lets a prompt injection persist after the run. |
| An agent cannot act on a protected operation without the control | Open | Nothing | An agent that holds a credential and the network can act without asking. Approvals on `main` are cooperative. This is enforced only where a shared service holds the credential and checks the decision itself. No such service exists yet. |
| An agent cannot answer its own request | Enforced | Decisions are written under a directory root owns, by a group the agents' user is never in | Verified on a machine by `nobby check`. No automated test runs as two users. |
| An approval covers exactly what was approved | Cooperative | The hash in the decision, checked by the library the agent calls. The hash a decision carries is worked out by `nobby approvals` or the approval service from what the person was shown, never taken from the agent's file | The check that a decision fits what the agent then does runs in the agent. An agent can also change its request's expiration time. Enforced only where the service that acts checks the hash over what it is about to do. |
| An approval is used once | Cooperative | A marker file in the agent's own directory | The agent can remove the marker. It prevents a duplicate run. It does not stop a prompt-injected agent. |
| An agent cannot change the record of what it asked and what was answered | Decisions: enforced. Requests: open. | File ownership, for decisions | An agent owns its requests directory and can rewrite its own request. Nothing prevents it. |
| An agent cannot change the record of what it did | Enforced for the run span. Open for everything the agent's own process records. | The run span is sent by a unit of the harness as UID 0, over a Unix domain socket on which the telemetry proxy accepts only UID 0 (`SO_PEERCRED`). The telemetry proxy rejects the attribute `nobby.source` on TCP port 4318 (`design/run-span.md`) | Usage logs and the spans of an agent's own process are written by the agent. For an OTLP/JSON traces request the telemetry proxy verifies `gen_ai.agent.name` against the systemd unit of the sender, so a stored span with an installed agent's name came from that agent's unit (`design/agent-identity.md`); what the span says the agent did is the agent's statement. An OTLP/protobuf request, and logs and metrics, are not parsed: any process on the machine can state any agent's name in them, and they are forwarded to a backend unchanged ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)). Agents granted the usage logs can change each other's lines. The run span records that the unit ran, how it ended and the unit's settings when it ended. It does not record what the agent did during the run. An agent can send a span with the run span's span id: that span has no `nobby.source`. An agent can set `nobby.source` in an OTLP/protobuf request, which the telemetry proxy does not parse and forwards to a backend unchanged, so only a journal entry with `NOBBY_SOURCE=harness` is certain. When another program has TCP port 4318, such as an OpenTelemetry Collector, the telemetry proxy does not start, the run span is sent to that program over TCP without `nobby.source`, and an agent can send that program a span that looks the same: the row is then open for the run span too. No run span is sent when nothing listens on TCP port 4318. The journal's own fields for which unit wrote a line are set by the journal, not the agent; the line's text is the agent's. |
| A control that fails grants nothing | Enforced | Rules that cannot be parsed raise an error; a stopped approval service approves nothing; an unanswered request ends as not approved; a sandbox that cannot start fails the unit; a unit that names no root runs with the roots hidden | Nothing known. |

Three qualifications:

- **A hash of the content is not the whole approval.** For an approval to be enforced, its
  identity, its lifetime, the rule that applied and whether it has been used must all sit where
  the agent cannot write. Today only the decision does.
- **"Enforced by the sandbox" is one layer.** Where the sandbox is the only thing between two
  agents, a unit that does not use it has no separation.
- **Knowing who wrote a record is not knowing that what it says happened.** A record counts as
  independent only when something other than the agent observed the event: the service that
  performed it, or the outside system it was performed on.

## Effect of the shared-service contract

Under the shared-service contract on `main` (`design/services.md`) a service runs as its own user and
holds its own secret. That changes one row when a service that acts is built on it and
checks the approval itself: the agent no longer holds the credential, so acting without the
control stops being possible for that one capability. The contract as it stands does not do the
second half. The library checks an operation's declared effects when the service starts and
enforces no approval when it is called. It changes no other row. A service knows which agent is
calling by the systemd unit of the calling process, which the kernel reports for the connection
(`design/agent-identity.md`). That does not depend on the sandbox or on the agents' user.

## Effect of model access and the key proxy

Model access (`model-access.md`) changes no row. An agent that a unit grants a model service
holds that service's key: it is in the agent's environment, and in the environment of every
command the agent starts, and the agent can use it for anything the key allows. The key is the
one the unit granted and no other, the agent sees that service's file and no other, and a key
is on no command line. An agent that is not granted a service gets nothing. That one agent
cannot read another's key rests on the sandbox, as for every secret. Keeping a key away
from the agent that uses it is the key proxy's work (`key-proxy.md`, in 0.8.1). An agent given a
token in place of the key needs no key: it can call that one model service through
`nobby-key-proxy.service`, up to a daily request limit, until its owner revokes the token. A key it held before is
still in its files until its owner rotates that key with the provider. An agent granted the
service with `--model` still holds the key.

## Not tested

- Everything in the table is from reading the code and the units. Nothing has been run beyond
  what `design/confinement-baseline.md`, `trials/approvals.md` and `trials/private-network.md` record as
  tested.
- That a local service outside the sandbox can be used to read files across agents. It follows
  from the layout and has not been tried.
- Whether an agent outside its sandbox can read another running agent's systemd credentials.
- Abstract sockets: which, if any, a real machine exposes.
