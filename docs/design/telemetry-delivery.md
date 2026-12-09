# Telemetry delivery: where spans go

Status: a proposal for issue #23, written 2026-12-07. Eight decisions are made (see
"Decided"); the rest are open. Steps 1 to 3 of the build order are built. Of step 4, the guide, the man page and the threat
model's rows are written. The example collector configuration is not part of 0.8.3: the
owner moved it to [#30](https://github.com/dendrobates/nobby-agents-harness/issues/30) on 2026-12-08, because 0.8.3 needs no collector. Decision 6 is
built: `otel.child_env` sets `http/json` for a `claude -p` child.
It is a feature of 0.8.3.

## The problem

Every OTLP client in the harness posts OTLP over HTTP to `http://127.0.0.1:4318`, with no key. The
harness ships nothing that listens there. On a new install every span is dropped, and nothing
reports it. `telemetry.md` tells the owner to run an OpenTelemetry Collector and does not explain how.

## The design in short

**By default, with no setup:**

- The package installs one small service, the telemetry proxy, and it runs after install. It
  listens on `127.0.0.1:4318`.
- It stores what agents send on this machine: one journal entry for each span, holding the
  whole span.
- `nobby telemetry list` and `nobby telemetry show AGENT` read those entries and report what each
  agent did.
- Nothing leaves the machine. There is no key, no backend and no collector.

**For a larger setup, one command:**

- A hosted backend, by name: `sudo nobby telemetry export honeycomb`. It prompts for the key and
  stores it as a systemd credential. The proxy then also forwards everything it receives.
- A backend the harness has no definition for, or the owner's own collector: the owner gives it a
  name and a URL, with a key or without one. Sampling, transforms and several backends are
  a collector's work.

No agent and no unit changes for either.

## OTLP clients

| Client | Where it runs | What it sends |
|---|---|---|
| `nobby_harness.otel`: steps, notes, model calls, the Hermes Agent plugin | Inside the agent | Traces, OTLP as JSON |
| A `claude -p` child, through `otel.child_env` | Inside the agent | Traces, logs and metrics, from Claude Code's own library. OTLP as JSON (decision 6) |
| An agent's own OpenTelemetry library (#21) | Inside the agent | Whatever it is configured to send. Not inspected |
| The key proxy and the egress proxy (#13) | Outside the sandbox | Proposed, not built |

Two of these are not the harness's code. They use HTTP to a URL and nothing else, which
is why delivery is a port and not a socket for each agent (`design/services.md`). The key proxy
and the egress proxy are ports for the same reason.

## The telemetry proxy

`nobby-telemetry-proxy.service`, a program in the standard library, beside the key proxy and
the egress proxy.

- **It runs as its own user** and has no writable path. It holds no key unless the owner
  configures one.
- **It accepts a request** to `/v1/traces`, `/v1/logs` or `/v1/metrics`, up to a size limit, and
  responds immediately. A client never waits for a backend.
- **It writes one journal entry for each span it can parse**, which is a trace sent as JSON.
  The entry holds the whole span: every attribute is a journal field, the values an agent's
  author chose among them. `nobby telemetry list` and `show` are derived from these entries,
  and `journalctl -o json` prints them as they were sent.
- **A request it cannot parse** is counted, and forwarded when a destination is set: protobuf,
  logs and metrics. The harness's own clients send JSON, so their spans are parsed. For a
  `claude -p` child the harness sets the protocol, and sets it to `http/json` where it set
  `http/protobuf`, so the child's traces are parsed too. An agent's own OpenTelemetry library
  that sends protobuf is counted and forwarded, and its spans are not displayed on this machine.
- **It reaches a backend through the egress proxy** (decision 8), so the unit's own IP address filter, this machine
  and no other address, is the same with a backend set as without.
- **With a destination set, it forwards each request unchanged**, with the owner's header
  added. It has a bounded queue. When the destination is down and the queue is full,
  the oldest request is dropped, and one journal line reports how many.
- **When port 4318 is in use, it does not start, and systemd does not restart it.** An owner
  who already runs a collector there keeps it, and the clients keep reaching it. `nobby check`
  reports which program has the port.

It is disabled with systemd: `sudo systemctl disable --now nobby-telemetry-proxy.service`.

## The commands

| Command | What it does |
|---|---|
| `nobby telemetry list [--since WHEN]` | Each agent: its traces today, how many failed, its tokens, and the last one. The column is `TRACES`, not `RUNS`: a long-running agent sends many traces in one run of its unit |
| `nobby telemetry show AGENT [--since WHEN]` | One agent's runs today, and the spans of each |
| `sudo nobby telemetry export BACKEND` | Exports to a backend the harness or the owner has defined, such as `honeycomb`. It prompts for the key, when the backend has one, and stores it as a secret |
| `sudo nobby telemetry export BACKEND --address URL [--header HEADER]` | Defines a backend of the owner's own and exports to it. With `--header` it prompts for a key; without, there is none |
| `nobby telemetry export` | Prints where telemetry is exported, and lists the backends that are defined |
| `sudo nobby telemetry export off` | Stops the export. Spans are still stored in the journal |

`list` is the first check: that telemetry arrives, which agents ran and which failed. It counts
nothing else, and takes no option to group or filter. Every span is in the journal in full, so
any other question is answered from the journal (`journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout`)
or from a backend. The harness does not add its own query tool.

`nobby telemetry on AGENT` and `off AGENT` stay as they are: the plugin for one agent.

A backend is one small file: its name, its URL, and the header that carries its key, if it has
a key. It may also name a path that validates a key (`check`): the
command sends a request there when a backend is set, so that a wrong key is reported immediately. A backend with
no such path is sent a request with no span in it. Honeycomb rejects that request with status
400 when the key is valid, which is why its file names the path.
The package ships a file for each backend the harness has been tested against, with the
run recorded in `docs/trials/`. Today that is one, `honeycomb` (`trials/honeycomb.md`). An
owner's own backends are files under `/etc/nobby-agents`, and an owner's file takes precedence over a
shipped one of the same name. A new backend is a new file, and the proxy's code names no
backend.

Which backend is in use is one file, `/etc/nobby-agents/telemetry.conf`, read by the shared
loader. The key is a systemd credential granted to the proxy's unit and to nothing else, named in
that file, as a model service's key is.

## What it does not prevent

- **An agent sending spans under another agent's name.** Every local port is open to every
  agent, and the request states the name. `threat-model.md` already has "an agent cannot change
  the record of what it did" as open. Spans from the two proxies (#13) would be the record an
  agent does not write.
- **A limited agent exfiltrating data in span values, once a destination is set.** What an agent
  sends is forwarded outside the agent's own host list. It arrives in the owner's own
  backend account and nowhere else. With no destination, nothing leaves the machine.
- **What an author sends being read from the journal.** A span's values are in the journal as
  they were sent. On Ubuntu the journal is readable by root and by members of the groups `adm`
  and `systemd-journal`. The harness's own spans carry no content; an owner who enables content
  (#44) has prompts and replies there too.
- **An agent filling the journal or the queue.** The proxy limits the size of a request and of
  the queue, and the journal rate-limits a service's entries. Neither limits one agent.
- **Content from a library that is not the harness's.** The harness's own spans carry none. A
  third-party library sends what it is configured to send, and it is forwarded unchanged.

## What it does not do

- **It is not a collector.** It does not modify requests. The transform a `claude -p` child's
  spans need (#30) is a collector's work: an example configuration in `examples/`, for an owner
  who runs one behind the proxy.
- **It has no store of its own.** Entries are retained as long as the journal retains them.
- **It is no dashboard.**

## Why not the owner's collector alone

Examined in one virtual machine, Ubuntu 26.04.1, on 2026-12-07, without installing:

- Ubuntu's archive has no collector. Canonical publishes a snap, which in practice serves
  Ubuntu only.
- The upstream project publishes `.deb`, `.rpm` and `.apk` packages at 0.166.0, with no package
  repository, so an installed one gets no updates.
- The upstream package starts its service at install with its default settings. Those listen on
  every network interface: OTLP on 4317 and 4318, a profiler, a status page, and five Jaeger
  and Zipkin ports. They also write every span in full to the journal.

A collector is the right tool for a larger setup. It is too much to ask of every owner before
the first span is visible, and it would be a dependency from outside the archive.

## Decided

2026-12-07:

1. Telemetry works with no setup, and a larger setup is a setting.
2. The package starts the telemetry proxy at install. It is the first service the package
   starts on its own. `direction.md` has telemetry on by default; this service holds no key and
   sends nothing off the machine until the owner sets a destination.
3. This follows 0.8.2. That release is the command line and the Hermes Agent plugin, and
   neither needs it: the plugin sends to port 4318, and a collector there receives its spans.
   Until this is built, an owner with no collector sees no telemetry, as `telemetry.md` says.

2026-12-07, later, after a run against a hosted backend (`trials/honeycomb.md`) and a review
of the telemetry against observability by wide events:

4. What is stored locally is the whole span, as one journal entry. The first proposal was fixed
   fields only. It left out the values an author adds, which are the context that makes an
   event useful, and the reason for leaving them out was invalid: the same values go to the
   backend unchanged once a destination is set.
5. It is a feature of 0.8.3, with a span for the run of an agent in any language (#27) and
   the agent's name on every span (#28). `nobby telemetry export` is built before `list` and
   `show`, so that each later step is checked in a backend.
6. The harness's own clients send JSON, and a request the proxy cannot parse is counted and
   forwarded. No protobuf parser is written. The local record then holds every span the harness
   itself causes to be sent, a `claude -p` child's among them, with no parser of bytes from an
   agent in the proxy. A parser for protobuf traces can be added later behind the same
   commands, if agents that send protobuf turn out to be common.
7. A backend is a name, and the verb is `export`. The harness ships the backends it has been
   tested against, and an owner can define their own. `off` is an argument, as in `nobby telemetry
   off AGENT`, and not an option. An owner then needs no URL and no header name for a
   backend the harness defines, and loses nothing: `--address` reaches anything else.
8. The telemetry proxy reaches a backend on another machine through the egress proxy, with a
   list that holds the backend's host alone. Its unit continues to allow it no address but this
   machine's own. It reads bytes that any agent sends it, and it holds the backend's key, so
   what a fault in it could reach is limited to the one host the owner chose, by a control
   outside its own process. A backend on this machine, such as the owner's collector, needs no
   egress. The cost: forwarding depends on the egress proxy running, and the name
   `nobby-telemetry` is one no agent can have.

## Decisions still to make

| # | Question | Recommendation | Why | Other choice |
|---|---|---|---|---|
| 8 | #30 | An example collector configuration, in a later step | The transform needs a collector | Leave #30 open |
| 9 | Honeycomb's other region | A second shipped name | One address for each name keeps a backend's file to three lines | A `--region` option |
| 10 | More than one header for a backend | One, until a backend needs two | No backend tested so far needs two | A list of headers in the file |

## Build order

Each step stops for review, and each is demonstrated in the trial machine.

1. The proxy: receive, write journal entries, the unit, the package starting it, port 4318 in use. Built.
2. `nobby telemetry export`: the backend files, the settings, the secret, the queue. Built.
3. `nobby telemetry list` and `show AGENT`, and the line in `nobby check`. Built.
4. The guide, the man page and the threat model's rows. The example collector configuration
   is in [#30](https://github.com/dendrobates/nobby-agents-harness/issues/30), after 0.8.3.
   The three are written (`telemetry.md`, `nobby-telemetry(1)`, `threat-model.md`).

## Not proven

- That a hosted backend accepts Claude Code's OTLP as protobuf, forwarded unchanged with a key
  in a header.
- A whole run in which the run span, the agent's own spans and a `claude -p` child's spans
  are stored together. Claude Code 2.1.332 was shown to send its traces as JSON, and the
  proxy to store them (`docs/trials/telemetry-proxy.md`), from a run outside any agent.
- How long a failed send delays an agent when nothing listens. The code allows two seconds.
- Whether the upstream release's files are signed, and what the snap listens on.

Demonstrated before, and relied on here: an agent in the sandbox with a limited network reaches a
listener on `127.0.0.1:4318`. A mock collector received the Hermes Agent plugin's spans
that way (`trials/hermes-plugin.md`).

Honeycomb accepted the harness's OTLP as JSON, forwarded unchanged with a key in a header, from a
Python agent and from the Hermes Agent plugin (`trials/honeycomb.md`).
