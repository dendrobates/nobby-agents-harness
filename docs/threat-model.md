# The threat model

Status: decided by the maintainer 2026-11-20, and amended 2026-12-12 for
`design/agent-identity.md`: a Unix user for each agent, and the calling agent identified by
its systemd unit. It describes `main` as it stands; the shared-service contract is noted
where it changes an answer.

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
- What `libexec/sandbox` runs before it starts bubblewrap, as the agent's user and outside the
  sandbox: bash, and for a unit with `--model`, `/usr/bin/python3` with the library. That Python
  is started with `-P -s`, so it reads no module from the current directory or from the user
  site directory under the agent's home, which is the agent's state directory and which the
  agent writes. Through commit `f2be888` it was started with `-P` alone, and a `.pth` file an
  agent left in `HOME/.local/lib/pythonX.Y/site-packages` in one run was run outside the
  sandbox at its next start, with the unit's credentials directory and the unsandboxed view
  of `/run`, `/home` and `/etc/nobby-agents`. Released 0.8.5 has that defect. Not enforced:
  the `PYTHON*` variables of the unit's own environment are honored; the unit file is root's,
  and an agent cannot change it.
- The owner's unit files and settings. A grant written there is given.
- Each shared service's code, with that service's secret and with everything agents send it.
- The key proxy, with the keys it holds, and the egress proxy, with each agent's egress allowlist.
- systemd's placement of every process of a unit in that unit's cgroup, and the kernel
  interfaces `nobby_harness/peer.py` reads the cgroup of a connection's peer from
  (`SO_PEERPIDFD`, `NETLINK_SOCK_DIAG`). Every service of the harness identifies its caller
  with them.
- The telemetry proxy, with the key of the backend it exports to and with every span agents send
  it; and `run-span`, which runs as UID 0 in a unit of the harness when an agent's unit stops.
- The login of every person who may answer an approval. A member of `nobby-approvers` writes
  the decisions directory of every agent; through release 0.8.5 such a member could also have
  root write a file of the member's choosing, through a symbolic link in that directory.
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
| An agent cannot reach a local service it was not granted | Open | Nothing | Agents share the host's network namespace. Every localhost port and every abstract socket is reachable, so a local service with no authentication of its own is open to every agent. An egress allowlist does not change this: an agent with an egress allowlist still reaches 127.0.0.1. The harness's own services are reachable and are not open in this way: each answers by the caller's unit, as the next row states. |
| An agent cannot call a service of the harness as another agent, or as the harness | Enforced | The key proxy, the egress proxy, the telemetry proxy and every shared service read the systemd unit of a connection's peer from the kernel (`design/agent-identity.md`). The key proxy also requires a token issued to that unit's agent. A service that cannot determine a peer's unit refuses the connection, and one that cannot determine any does not start | A connection is attributed to the unit whose process created the socket: an agent that passes a connected socket to another process gives that process its identity for that connection. A command of `sudo nobby exec AGENT` is the agent to every service. An agent run as a user unit, and a process in no unit, are identified as no agent: the key proxy, the egress proxy and a shared service refuse them, and the telemetry proxy accepts their spans under any name that is not an installed agent's. When another program has TCP port 4318, no name on telemetry is verified. |
| An agent reaches only the outside hosts it was granted | Enforced for an agent with an egress allowlist. Open for an agent without one. | The unit's `IPAddressDeny=` and `IPAddressAllow=` settings, which systemd enforces, and the egress proxy (`private-network.md`) | An agent has an egress allowlist only when its owner sets one: `nobby adopt` does unless told otherwise, `nobby new` does not. An agent can send any data it holds to a host on its allowlist. For a `CONNECT` request the egress proxy authorizes the TCP destination only: it does not see the TLS server name or the HTTP `Host` header inside the tunnel, so an agent can reach another host at the same address as a listed host where the server allows it. A command of `sudo nobby exec` is a process of the agent's unit and has the agent's egress allowlist; a command run with `nobby exec` by the agent's Unix user, without root, is not and has none. The egress proxy serves an agent's address to that agent's unit only. An agent with DNS allowed can exfiltrate data in DNS queries. |
| An agent cannot read another agent's state or secrets | Enforced by the kernel's file permissions and by the sandbox, between agents with different Unix users. Enforced by the sandbox only, between agents of one user | The owner and mode of each agent's state directory (0750), settings directory and approval requests directory; and the sandbox's file view | `nobby new` and `nobby adopt` give each agent a user of its own. Agents share a user in three cases: an agent installed by release 0.8.3 runs as `nobby-agents` until its owner runs `sudo nobby user set AGENT`; the owner names one user for several agents with `--user`; and agents that use the usage logs or the model sign-in in the home of `nobby-agents` stay in that user. Between agents of one user the kernel's file permissions separate nothing: anything running outside the sandbox as that user, and anything it can be asked to do over a local port, is not separated, and the sandbox does not hide the approvals root, so each can read the other's pending approval requests, the text of outgoing mail included. Between agents of different users one exposure remains: a decision file has mode 0644 in a directory every user can search, and the sandbox does not hide the approvals root, so an agent can read the decisions written for every other agent: the approver's login, the answer, a reason and the times ([#100](https://github.com/dendrobates/nobby-agents-harness/issues/100)). It cannot read another user's requests. `nobby check` reports a user that holds more than one agent. The shared model sign-in is writable by every agent of `nobby-agents` that calls the model, so one agent can change the credential the others use; that does not enlarge what the credential permits. An agent whose user is a person's (`--user P`) is not separated from that person's other processes, which own its files. No user is deleted when an agent is removed, so that a reused UID cannot inherit files. |
| An agent cannot widen its own authority | Enforced, with one exception | Unit files and the secrets directory (`/etc/nobby-agents/private`) belong to root; units set no-new-privileges | Code that another unit runs, where a unit makes it writable to an agent: that agent gains the other unit's grants. The probe reports writable code; the sandbox does not refuse it. |
| An agent cannot change its own code | Enforced where the code is under the read-only system view. Open where a unit makes it writable. | The sandbox's read-only view | Writable code gives the agent no new access. It changes what the agent attempts, and it lets a prompt injection persist after the run. |
| An agent made with the name of a removed agent gets nothing that was given to the removed one | Enforced for an agent removed with release 0.8.7 or later | `nobby remove` removes the name from `services.conf` and `[standing]`, ends its sockets, revokes its key proxy tokens and retires or deletes its approval records; `nobby new` and `nobby adopt` refuse a name that one of these still names (`design/agent-removal.md`) | What a release through 0.8.6.1 left stays until `sudo nobby remove NAME`; `nobby check` notes it. A name the owner writes into either file by hand before the agent exists. The agent's own Unix user and its settings and state without `--purge`, which a new agent of the name gets again by design. A shared service's own state for the agent. Two commands that rewrite one of the files at the same time. |
| An agent cannot act on a protected operation without the control | Open | Nothing | An agent that holds a credential and the network can act without asking. Approvals on `main` are cooperative. This is enforced only where a shared service holds the credential and checks the decision itself. No such service exists yet. |
| An agent cannot answer its own request | Enforced for an agent whose user is not a member of `nobby-approvers`. Enforced by the sandbox only for one whose user is | Decisions are written under a directory root owns, by the group `nobby-approvers`. `nobby-agents` and the users the harness creates for agents are never members. The sandbox's view of the directory is read-only | An agent whose unit runs as a person who is a member, with `nobby adopt --user` or as release 0.8.3 adopted it in place: the kernel's file permissions allow the write. `nobby check` reports such an agent as `WRONG`, and no command refuses the user ([#75](https://github.com/dendrobates/nobby-agents-harness/issues/75)). `nobby check` verifies the owner and mode of the directories. No automated test runs as two users. |
| An approval covers exactly what was approved | Cooperative | The hash in the decision, checked by the library the agent calls. The hash a decision carries is worked out by `nobby approvals` or the approval service from what the person was shown, never taken from the agent's file | The check that a decision fits what the agent then does runs in the agent. An agent can also change its request's expiration time. Enforced only where the service that acts checks the hash over what it is about to do. |
| An approval is used once | Cooperative | A marker file in the agent's own directory | The agent can remove the marker. It prevents a duplicate run. It does not stop a prompt-injected agent. |
| An agent cannot change the record of what it asked and what was answered | Decisions: enforced. Requests: open. | File ownership, for decisions | An agent owns its requests directory and can rewrite its own request. Nothing prevents it. |
| An agent cannot change the record of what it did | Enforced for the run span, and for the spans `nobby-key-proxy.service` and `nobby-host-proxy.service` send for the agent's requests. Open for everything the agent's own process records. | The run span is sent by a unit of the harness as UID 0, over a Unix domain socket on which the telemetry proxy accepts UID 0 (`SO_PEERCRED`) and the units `nobby-key-proxy.service` and `nobby-host-proxy.service` (`design/proxy-spans.md`), and closes every other peer before it reads a request. Those two services send one span for each request they served, with the agent's name from the unit of the connection's peer. The telemetry proxy rejects the attribute `nobby.source` on TCP port 4318 (`design/run-span.md`) | Usage logs and the spans of an agent's own process are written by the agent. For an OTLP/JSON traces request the telemetry proxy verifies `gen_ai.agent.name` against the systemd unit of the sender, so a stored span with an installed agent's name came from that agent's unit (`design/agent-identity.md`); what the span says the agent did is the agent's statement. The same check applies to logs and metrics and to OTLP/protobuf, which `nobby_harness/otlp_protobuf.py` reads for the attribute keys of OTLP 1.44.0. Agents granted the usage logs can change each other's lines. The run span records that the unit ran, how it ended and the unit's settings when it ended. It does not record what the agent did during the run. The key proxy's span records that a request from the agent's unit reached the key proxy, its path, status and sizes, and for a model call the token counts the model service's response stated. The egress proxy's span records the host, port, verdict and bytes of a connection. Neither records content. A request can have no span: the unit sets `NOBBY_OTEL=off`, the service's queue of 1,024 spans overflowed, journald's rate limit suppressed the entry, or the limit of 16 spans for refusals in 10 s was reached; no limit and no count reads spans. A model call that does not pass through the key proxy, and a connection of an agent with no egress allowlist, have no such span. An agent can send a span with the run span's span id: that span has no `nobby.source`. The telemetry proxy refuses `nobby.source` in OTLP/protobuf as in OTLP/JSON; an attribute list that a later version of OTLP adds is not read, so only a journal entry with `NOBBY_SOURCE=harness` is certain. When another program has TCP port 4318, such as an OpenTelemetry Collector, the telemetry proxy does not start, the run span is sent to that program over TCP without `nobby.source`, and an agent can send that program a span that looks the same: the row is then open for the run span too. No run span is sent when nothing listens on TCP port 4318. The journal's own fields for which unit wrote a line are set by the journal, not the agent; the line's text is the agent's. |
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
`nobby-key-proxy.service`, up to a daily request limit, until its owner revokes the token. The
key proxy accepts the token only from the unit of the agent it was issued to: read from the
agent's files and sent from a shell, from another service or from another agent's unit, it is
refused. For a model call the key proxy reads the usage fields of the response as it relays
it, for the span of the request: token counts, model, response ID and finish reason. It
parses bytes a model service sent in the process that holds the API keys, keeps no other
part of the response, and reads nothing of the request body. `usage_off` in its settings
turns the reader off for a model service (`key-proxy.md`). A key it held before is
still in its files until its owner rotates that key with the provider. An agent granted the
service with `--model` still holds the key.

## A command the harness runs with an agent's own program

`nobby keys grant`, `nobby telemetry on` and `off`, and `nobby network limit` and `open` run
the agent's own program, to set a token, a plugin or a proxy in the agent's own settings
(`design/agent-configuration.md`, decision 16). This changes no row.

- The command is the agent's code. Its program is at a path the agent can often write, and
  it runs as the agent's user, in the agent's sandbox. An agent that is compromised runs its
  code in that command.
- The command is given nothing the agent does not hold: a token passed to it is the agent's
  own.
- What the command prints or returns is not evidence of anything. The harness reads what it
  did from outside: the token's record in the key proxy, the unit, the agent's settings file.
- The harness reads nothing of a running agent's process for it. The command runs in a
  transient unit with the environment systemd gives the unit, and its arguments and input
  reach it through a pipe. They are not in the unit's properties or in the journal.
- Not enforced: while the command runs, its arguments are in the machine's process list,
  which every user of the machine reads, as for any process. Hermes Agent's own command
  takes the token as an argument.
- Not enforced: an `EnvironmentFile=` of the agent's unit that the agent can write is read
  by systemd for that transient unit too.

## Not tested

- Everything in the table is from reading the code and the units. Nothing has been run beyond
  what `design/confinement-baseline.md`, `trials/approvals.md`, `trials/private-network.md`
  and `trials/agent-identity.md` record as tested.
- That one agent with a user of its own cannot read another's state directory, settings
  directory or approval requests directory. The owner and mode of each were read in the runs
  of `trials/agent-identity.md`; no run made the attempt from one agent against another.
- That a local service outside the sandbox can be used to read files across agents. It follows
  from the layout and has not been tried.
- Whether an agent outside its sandbox can read another running agent's systemd credentials.
- Abstract sockets: which, if any, a real machine exposes.
