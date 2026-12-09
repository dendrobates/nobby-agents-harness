# The telemetry proxy: an OTLP/HTTP receiver that stores spans in journald and forwards them to a backend

Status: built, in 0.8.3 (unreleased). Written 2026-12-07 as a proposal for
[#23](https://github.com/dendrobates/nobby-agents-harness/issues/23). Nine decisions are made
(see "Decided") and two are open. The four steps of the build order are done. The guide is
`telemetry.md`, and the dated test runs are in `trials/telemetry-proxy.md` and
`trials/honeycomb.md`.

## The problem

Through 0.8.2, every OTLP client in the harness sent OTLP/HTTP to `http://127.0.0.1:4318`
with no authentication header, and the package installed no OTLP receiver. On a machine
where the owner had not installed an OpenTelemetry Collector, each export failed with
`ECONNREFUSED`, the client dropped the span, and nothing was logged. `telemetry.md` told
the owner to run a collector and gave no configuration for one.

## Design

The package installs and starts `nobby-telemetry-proxy.service`, the telemetry proxy. With
no configuration:

- It listens on `127.0.0.1:4318` and accepts OTLP/HTTP.
- It writes one journald entry for each span in an OTLP/JSON traces request. The entry has
  every span attribute and every resource attribute as a journal field, and the span as
  received, as JSON.
- `nobby telemetry list` and `nobby telemetry show AGENT` read those entries.
- It makes no connection to another host. It holds no API key.

With one command, `sudo nobby telemetry export BACKEND`:

- It also forwards every request it accepts to one OTLP/HTTP backend: the same path, the
  same body byte for byte, the same `Content-Type` and `Content-Encoding`, with the
  backend's API key added in one header.
- The backend is a hosted service the package has a definition for (`honeycomb`), or any
  OTLP/HTTP endpoint the owner defines with a URL, such as the owner's own OpenTelemetry
  Collector.

Neither changes an agent or an agent's unit. The telemetry proxy does not sample, aggregate,
batch or modify what it receives. Sampling, attribute processing and export to more than one
backend are done in a collector that the owner sets as the backend.

## OTLP clients

| Client | Where it runs | What it sends |
|---|---|---|
| `nobby_harness.otel` and `nobby-agent`: steps, notes, model calls. The Hermes Agent plugin | In the agent's process, inside the sandbox | Traces, OTLP/JSON |
| A `claude -p` child process started with `otel.child_env` | Inside the sandbox | Traces, logs and metrics from Claude Code's own OTLP exporter. `otel.child_env` sets `OTEL_EXPORTER_OTLP_PROTOCOL=http/json` (decision 6) |
| An OpenTelemetry SDK in the agent's own code ([#21](https://github.com/dendrobates/nobby-agents-harness/issues/21)) | Inside the sandbox | Any signal, as JSON or protobuf, as the agent configures it |
| `run-span`, a unit of the harness (`design/run-span.md`) | Outside the sandbox, UID 0 | One `invoke_agent` span for each run, OTLP/JSON, on a Unix domain socket |
| The key proxy and the egress proxy ([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13)) | Outside the sandbox | Not built |

Claude Code's exporter and an agent's own SDK are not the harness's code. An OTLP/HTTP
exporter is configured with an `http` or `https` URL. That is why the receiver for agents is
a TCP port on the loopback address, and not a Unix domain socket for each agent as
`design/services.md` specifies for other shared services. The consequence: a TCP connection
to `127.0.0.1` carries no peer credentials, so the telemetry proxy cannot identify which
agent sent a request (see "What it does not prevent").

## The service

`nobby-telemetry-proxy.service` runs `/usr/libexec/nobby-agents-harness/telemetry-proxy`, a
Python program that imports only the standard library (`nobby_harness/telemetry_proxy.py`).

- It runs as the user `nobby-telemetry` with an empty `CapabilityBoundingSet=`,
  `NoNewPrivileges=yes`, `ProtectSystem=strict` and `MemoryMax=256M`. The one path it can
  write is its `RuntimeDirectory=`, `/run/nobby-telemetry`, mode 0700.
- `IPAddressDeny=any` and `IPAddressAllow=localhost`: it can connect to loopback addresses
  only. That is the same with a backend set as without (decision 8).
- When TCP port 4318 is in use, `bind()` fails with `EADDRINUSE` and the process exits with
  status 3. `RestartPreventExitStatus=3` and `SuccessExitStatus=3` leave the unit `inactive`,
  not `failed`, and systemd does not restart it. A collector the owner already runs on that
  port keeps receiving every request. `sudo nobby check` names the program that has the
  port.
- With settings it cannot parse, it logs the error at priority `err`, stores spans, and
  exports nothing.
- It is disabled with `sudo systemctl disable --now nobby-telemetry-proxy.service`.

It also listens on the Unix domain socket `/run/nobby-telemetry/harness.sock`, where it
accepts a connection only from a peer whose UID, read with `SO_PEERCRED`, is 0. `run-span`
sends the run span there. `design/run-span.md` specifies that socket and the `nobby.source`
attribute.

## Requests on TCP port 4318

HTTP/1.1, `POST` to `/v1/traces`, `/v1/logs` or `/v1/metrics`. `Content-Type` is
`application/json` or `application/x-protobuf`. `Content-Encoding` is absent, `identity` or
`gzip`.

| Condition | Response |
|---|---|
| Another path | 404 |
| Another method | 405 |
| No `Content-Length`, or a `Transfer-Encoding` header | 411 |
| A body over 4 MiB, before or after decompression | 413 |
| Another `Content-Type` or `Content-Encoding` | 415 |
| A JSON traces body that `json.loads` rejects, or that is not an object | 400 |
| A JSON traces body with the attribute key `nobby.source` on any resource, scope, span, span event or span link | 400 |
| Anything else | 200 |

- A connection has 10 seconds to deliver a request. At most 256 connections are open at
  once, and one more is closed with no response.
- The 200 response is written before the journal entries are written and before the request
  is queued for export. A 200 means the request was received and parsed. It does not mean
  the span was stored or exported. The reason: a client must never wait for journald or for
  a backend.
- An OTLP/JSON traces request is parsed and stored. Every other accepted request is
  counted and not stored: traces as protobuf, and logs and metrics in either encoding. One
  journal entry, at most once every 60 seconds, reports the counts by signal and encoding
  (`NOBBY_TELEMETRY=not-stored`). With a backend set, those requests are forwarded.

## Storage in journald

One entry for each span, written to journald's native protocol socket,
`/run/systemd/journal/socket`.

| Field | Value |
|---|---|
| `NOBBY_TELEMETRY` | `span` |
| `NOBBY_AGENT` | The span attribute `gen_ai.agent.name`, or the resource attribute of that name when the span has none |
| `NOBBY_SERVICE` | The resource attribute `service.name` |
| `NOBBY_TRACE_ID`, `NOBBY_SPAN_ID`, `NOBBY_PARENT_SPAN_ID` | As sent |
| `NOBBY_SPAN_NAME`, `NOBBY_SPAN_KIND` | As sent. The kind is `internal`, `server`, `client`, `producer` or `consumer` |
| `NOBBY_START_NS`, `NOBBY_END_NS`, `NOBBY_DURATION_MS` | `startTimeUnixNano`, `endTimeUnixNano` and their difference |
| `NOBBY_STATUS`, `NOBBY_STATUS_MESSAGE` | `ok`, `error` or `unset`, and the status message |
| `NOBBY_SOURCE` | `harness`, for a span received on the Unix domain socket. Absent otherwise |
| `SPAN_<NAME>` | One field for each span attribute. `gen_ai.usage.input_tokens` is `SPAN_GEN_AI_USAGE_INPUT_TOKENS` |
| `RESOURCE_<NAME>` | One field for each resource attribute |
| `NOBBY_SPAN_JSON` | The resource, the scope and the span as received, as one JSON object |
| `NOBBY_TRUNCATED` | Present when anything was truncated or omitted. See below |
| `MESSAGE`, `PRIORITY` | `AGENT: SPAN NAME, DURATION ms`. Priority `warning` for status `error`, `info` otherwise |

- **Field names.** journald allows upper-case letters, digits and `_`, at most 64
  characters. Each character of an attribute key that is not an ASCII letter or digit
  becomes `_`, the key is upper-cased, and the result is truncated to 64 characters. Two
  attribute keys can map to one field name. The first is the field. Both are in
  `NOBBY_SPAN_JSON`.
- **Span events and span links** are not fields. They are in `NOBBY_SPAN_JSON`.
- **Limits.** A field value is truncated at 16,384 bytes. At most 256 span attributes and
  256 resource attributes become fields. The fields of one entry total at most 49,152
  bytes, and an attribute past that is omitted. `NOBBY_SPAN_JSON` is omitted when it is over
  65,536 bytes. `NOBBY_TRUNCATED` lists which applied: `value`, `attributes`, `size`,
  `json`.
- **A write that fails.** When `sendto()` to journald's socket fails, the entry is sent
  again without `NOBBY_SPAN_JSON`. When that fails too, the span is counted, and the
  `not-stored` entry reports the count.
- **Which entries are the telemetry proxy's.** journald sets the trusted field
  `_SYSTEMD_UNIT`, which no client can set. An entry with `NOBBY_TELEMETRY=span` and another
  `_SYSTEMD_UNIT` was not written by the telemetry proxy, and `nobby telemetry list` and
  `show` do not read it. A field value with a newline is sent length-prefixed, so an
  attribute value cannot add a field to the entry.
- **Retention** is journald's (`SystemMaxUse=`, `MaxRetentionSec=`). The harness sets
  neither.

## Export to a backend

- **Order and concurrency.** One thread sends the queued requests in the order they were
  received, one at a time. A request that is being retried delays every request after it.
- **Queue.** In memory, at most 1,024 requests and 32 MiB. When either limit is exceeded,
  the oldest request is dropped. The queue is lost when the service stops, and
  `nobby telemetry export` restarts the service.
- **Retry.** No response within 10 seconds, or status 408, 429 or 500 and above: the request
  is sent again after 1, 2, 5, 15 and then every 30 seconds, with no limit on attempts. Any
  other status of 400 and above: the request is discarded and counted by status.
- **Reporting.** One journal entry, at most once every 60 seconds, reports the requests
  dropped, the requests the backend rejected by status, and the queue length while the
  backend is not responding (`NOBBY_TELEMETRY=not-exported`).
- **No replay.** A span that was dropped or rejected is still in the journal. Nothing sends
  a span from the journal to a backend.
- **The API key** is the systemd credential `telemetry-key`, loaded by a drop-in of the unit
  (`LoadCredential=`) from `/etc/nobby-agents/private/telemetry-key`, mode 0600, owner root.
  The process reads it once at startup. It is in no agent's environment and in no log
  line. An HTTP redirect from the backend is not followed, so the key is sent to the
  backend's configured URL only.
- **Egress.** A backend on another host is reached through the egress proxy, as an HTTP
  proxy at a loopback address. `nobby telemetry export` writes an egress allowlist for the
  client name `nobby-telemetry` that has the backend's host and no other
  (`/etc/nobby-agents/hosts/nobby-telemetry.conf`). A backend on a loopback address needs no
  allowlist.

## Commands

| Command | What it does |
|---|---|
| `nobby telemetry list [--since WHEN]` | One row for each agent that has a stored span today: its traces, how many have a root span with status `error`, the sum of `gen_ai.usage.input_tokens` and of `gen_ai.usage.output_tokens` over its spans other than `invoke_agent` spans, and the end time of the last trace |
| `nobby telemetry show AGENT [--since WHEN]` | The agent's traces, latest first, and the spans of each as a tree |
| `sudo nobby telemetry export BACKEND` | Sets a defined backend. It prompts for the API key when the backend's definition names a header, and does not echo it |
| `sudo nobby telemetry export BACKEND --address URL [--header HEADER]` | Defines a backend and sets it. With `--header` it prompts for a key; without, no key is sent |
| `nobby telemetry export` | Prints the backend in use and the defined backends |
| `sudo nobby telemetry export off` | Stops the export. Spans are still stored in journald |

- The column of `list` is `TRACES`, not `RUNS`. A long-running agent sends many traces in
  one run of its unit.
- `list` and `show` have no options to group or filter. Every span is in journald with each
  attribute as a field, so any other query is a `journalctl` query, such as
  `journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout`, or a query in a backend. The
  harness adds no query language.
- `list` and `show` read the system journal: as root, or as a member of the group `adm` or
  `systemd-journal`.
- `nobby telemetry on AGENT` and `off AGENT` are unchanged. They install and remove the
  Hermes Agent plugin for one agent.

## Backend definitions

A backend definition is a file with one section:

    [backend]
    address = https://api.example.com
    header = x-example-key
    check = /auth

- `address`, required: the base URL. The telemetry proxy appends `/v1/traces`, `/v1/logs`
  or `/v1/metrics`.
- `header`, optional: the name of the header that carries the API key. Without it, no key
  is prompted for or sent.
- `check`, optional: a path that `nobby telemetry export` sends a `GET` to, with the key,
  before it restarts the service, so that a key the backend rejects is reported by the
  command. Without `check`, the command sends an OTLP/JSON traces request with no spans.
  Honeycomb answers that request with 400 for a valid key, which is why its definition has
  `check`.

The package installs a definition for each backend the harness has been run against, in
`/usr/share/nobby-agents-harness/telemetry-backends/`. Today that is `honeycomb`
(`trials/honeycomb.md`). An owner's definitions are in
`/etc/nobby-agents/telemetry-backends/`, and one of the same name as a packaged definition
takes precedence. `telemetry_proxy.py` names no backend.

The backend in use is in `/etc/nobby-agents/telemetry.conf`, section `[export]`, parsed by
`nobby_harness.config`: `backend`, and `through`, the egress proxy's listening address for
the client `nobby-telemetry`.

## What it does not prevent

- **An agent sending spans with another agent's `gen_ai.agent.name`.** Every agent can
  connect to every loopback port, and the telemetry proxy stores the name the request
  states. It is fixed by a UID for each agent
  ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)). The run span is
  the one span an agent cannot send (`design/run-span.md`).
- **An agent with an egress allowlist sending data to the backend in span attribute
  values.** With a backend set, the telemetry proxy forwards what the agent sends to a host
  that is not on the agent's allowlist. The data arrives in the owner's account at that
  backend and at no other host.
- **A reader of the system journal reading span attribute values.** root and the members of
  `adm` and `systemd-journal` can read them. `nobby_harness.otel` and the Hermes Agent
  plugin send no prompt, completion, tool argument or tool result. With content capture
  enabled ([#44](https://github.com/dendrobates/nobby-agents-harness/issues/44), not built),
  prompts and completions would be stored there.
- **One agent filling the export queue or reaching journald's rate limit.** The limits on a
  request, on connections and on the queue apply to all clients together. journald's rate
  limit applies to the unit. Neither is per agent.
- **An agent's own SDK sending message content.** The telemetry proxy forwards its requests
  unchanged.

## What it does not do

- **It does not parse protobuf.** A protobuf traces request is counted and, with a backend
  set, forwarded. It is not stored, and `nobby telemetry list` and `show` do not have it.
- **It does not store logs or metrics.**
- **It does not report a span that journald drops after accepting the datagram.** The unit
  sets no `LogRateLimitIntervalSec=` or `LogRateLimitBurst=`, so journald's defaults apply.
  An entry over that rate is dropped by journald, and the telemetry proxy's count of stored
  spans includes it
  ([#62](https://github.com/dendrobates/nobby-agents-harness/issues/62)).
- **It does not modify a request.** The transform that a `claude -p` child's spans need
  ([#30](https://github.com/dendrobates/nobby-agents-harness/issues/30)) is done in a
  collector set as the backend.
- **It has no storage of its own,** no index and no dashboard.

## Alternative considered: requiring an OpenTelemetry Collector

Examined on 2026-12-07 in one virtual machine, Ubuntu 26.04.1. Nothing was installed.

- The Ubuntu archive has no OpenTelemetry Collector package. Canonical publishes one as a
  snap. A `.deb` cannot depend on a snap, and the harness is built so that a port to another
  distribution stays possible (`direction.md`).
- The upstream project publishes `.deb`, `.rpm` and `.apk` files, at 0.166.0 on that date,
  and no APT repository. An installed package receives no updates.
- The upstream `.deb` starts its service at install with its default configuration. That
  configuration listens on every network interface: OTLP on 4317 and 4318, the `pprof` and
  `zpages` extensions, and five Jaeger and Zipkin receiver ports. Its `debug` exporter
  writes every span to the journal.

A collector is the right component for sampling, processing and more than one backend. As a
requirement for the first stored span it is a dependency from outside the archive, and its
default configuration has to be replaced before it is safe to run.

## Decided

2026-12-07:

1. Telemetry is stored with no configuration. Export to a backend is one setting.
2. The package enables and starts the telemetry proxy at install. It is the first service
   the package starts without a command from the owner. With no backend set it holds no key
   and connects to no other host.
3. Not in 0.8.2. That release is the `nobby` command and the Hermes Agent plugin. The plugin
   sends to TCP port 4318, and a collector there receives its spans.

2026-12-07, after a run against Honeycomb (`trials/honeycomb.md`) and a review of the design
against the wide-event model:

4. The journal entry has the complete span: every attribute as a field, and the span as
   JSON. The first proposal stored a fixed set of fields and omitted the attributes an
   agent's author sets. Those attributes are the high-cardinality context a query needs, and
   the reason for omitting them did not hold: the same values are forwarded to the backend
   unchanged.
5. In 0.8.3, with the run span
   ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27)).
   `nobby telemetry export` was built before `list` and `show`, so that each later step was
   checked in a backend. Amended 2026-12-08: the agent's name on the spans of an agent's own
   process ([#28](https://github.com/dendrobates/nobby-agents-harness/issues/28)) is not in
   0.8.3. It follows the design for
   [#46](https://github.com/dendrobates/nobby-agents-harness/issues/46).
6. The harness's own clients send OTLP/JSON, and `otel.child_env` sets
   `OTEL_EXPORTER_OTLP_PROTOCOL=http/json` for a `claude -p` child. A request the telemetry
   proxy does not parse is counted and forwarded. No protobuf parser is written. Every span
   the harness causes to be sent is then stored, and the only parsers applied to bytes an
   agent sends are the standard library's `json` and `zlib`. A protobuf traces parser can
   be added behind the same commands.
7. A backend has a name, and the verb is `export`. The package installs definitions for the
   backends it has been run against, and an owner can define others. `off` is an argument,
   as in `nobby telemetry off AGENT`. For a packaged backend the owner supplies no URL and
   no header name.
8. The telemetry proxy reaches a backend on another host through the egress proxy, with an
   egress allowlist of that one host. Its unit keeps `IPAddressDeny=any` and
   `IPAddressAllow=localhost`. The telemetry proxy parses bytes that any agent sends and
   holds the backend's API key. A fault in it can then reach one host, the one the owner
   chose, and that limit is enforced outside its own process. The costs: export depends on
   the egress proxy running, and `nobby-telemetry` is a reserved client name at the egress
   proxy, so no agent can have it.

2026-12-08:

9. The example collector configuration is not in 0.8.3. It is
   [#30](https://github.com/dendrobates/nobby-agents-harness/issues/30). 0.8.3 requires no
   collector.

## Open decisions

| # | Question | Recommendation | Reason | Alternative |
|---|---|---|---|---|
| 10 | Honeycomb's EU endpoint, `api.eu1.honeycomb.io` | A second packaged definition, `honeycomb-eu` | One URL for each definition keeps the file format to three keys | A `--region` option |
| 11 | More than one header for a backend | One, until a backend requires two | No backend the harness was run against requires two | A list of headers in the definition |

## Build order

Each step stopped for review and was run in the trial virtual machine.

1. The telemetry proxy: the receiver, the journal entries, the unit, the package starting
   it, and TCP port 4318 already in use. Built.
2. `nobby telemetry export`: the backend definitions, the settings, the credential, the
   queue. Built.
3. `nobby telemetry list` and `show AGENT`, and the telemetry line of `nobby check`. Built.
4. `telemetry.md`, `nobby-telemetry(1)` and the rows of `threat-model.md`. Written.

## Not proven

Shown in one virtual machine, Ubuntu 26.04.1, systemd 259 (`trials/telemetry-proxy.md`,
`trials/honeycomb.md`): the service after install, storage of spans from a Python agent and
from the Hermes Agent plugin, export to Honeycomb through the egress proxy, a rejected key,
TCP port 4318 in use, and `list` and `show`.

Not run:

- A hosted backend accepting Claude Code's OTLP as protobuf, forwarded unchanged.
- One trace that has the run span, the agent's own spans and a `claude -p` child's spans,
  stored together. Claude Code 2.1.332 was shown to send its traces as JSON, and the
  telemetry proxy to store them, in a run outside any agent.
- A full queue, a backend answering 429 or 503, and a redirect, against a real backend.
  The offline tests cover them.
- A span rate above journald's rate limit, and `list` and `show` over many days or many
  thousands of spans.
- A span large enough to be truncated, against a real journald. The offline tests cover it.
- How long an agent is delayed by a failed export when nothing listens on TCP port 4318.
  `nobby_harness.otel` sets a timeout of two seconds.
- An install on a machine that never had the harness, an upgrade from the released 0.8.2,
  and `apt purge` with a backend set.
- Ubuntu 24.04 with systemd 255, and arm64.
- Whether the upstream collector's release files are signed, and what Canonical's snap
  listens on.
