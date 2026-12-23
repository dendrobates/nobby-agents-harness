# Telemetry proxy: OTLP/HTTP receiver, journald storage, export

Status: built, released in 0.8.3. Amended 2026-12-11 and 2026-12-12 by
`design/agent-identity.md`, implementation steps 5, 6 and 8, released in 0.8.4: the check of `gen_ai.agent.name` against the sender's unit, the reader of
OTLP/protobuf, and the test request the service sends for `nobby telemetry export`. Proposal for
[#23](https://github.com/dendrobates/nobby-agents-harness/issues/23), 2026-12-07. Decisions 1
to 9 are final; 10 and 11 are unresolved. Guide: `telemetry.md`. Test records:
`trials/telemetry-proxy.md`, `trials/honeycomb.md`.

## Defect in 0.8.2: no OTLP receiver on port 4318

In release 0.8.2, `nobby_harness.otel`, `nobby-agent` and the Hermes Agent plugin
send `POST http://127.0.0.1:4318/v1/traces`. The `nobby-agents-harness` package installs no
process that listens on TCP port 4318. On a host with no OpenTelemetry Collector on that
port, `connect()` returns `ECONNREFUSED`, `nobby_harness.otel._send()` returns `False`, and
the span is discarded. Nothing is logged.

## Default behavior

The `nobby-agents-harness` package enables and starts `nobby-telemetry-proxy.service` at
install (`dh_installsystemd`). With no configuration file present, the service:

- accepts OTLP/HTTP on `127.0.0.1:4318`;
- writes one journald entry for each span in an OTLP/JSON `POST /v1/traces` request;
- opens no connection except to `/run/systemd/journal/socket`;
- holds no API key.

`nobby telemetry list` and `nobby telemetry show AGENT` read those journald entries.

## Behavior with an export backend set

A backend is one OTLP/HTTP endpoint, described by a backend definition file.
`sudo nobby telemetry export BACKEND` selects it. The service then also forwards every
request it answers with 200 to `<address><path>`: the request path, the body bytes, and the
`Content-Type` and `Content-Encoding` headers are unchanged, and the header named by the
definition's `header` key is added with the API key as its value.

The service does not sample, aggregate, batch or modify requests. An owner who needs those
sets an OpenTelemetry Collector as the backend.

## OTLP clients

"Sandbox" is the bubblewrap sandbox that `libexec/sandbox` starts an agent in.

| Client | Process | Signals and encoding | Transport |
|---|---|---|---|
| `nobby_harness.otel` (Python library), imported by an agent | The agent, in the sandbox | Traces, OTLP/JSON | TCP `127.0.0.1:4318` |
| `nobby-agent step`, `nobby-agent note` (commands), run by an agent | A child of the agent, in the sandbox | Traces, OTLP/JSON | TCP `127.0.0.1:4318` |
| The Hermes Agent plugin `nobby` | Hermes Agent, in the sandbox | Traces, OTLP/JSON | TCP `127.0.0.1:4318` |
| Claude Code (`claude -p`), started by an agent with the environment from `nobby_harness.otel.child_env()` | A child of the agent, in the sandbox | Traces, logs, metrics. OTLP/JSON, because `child_env()` sets `OTEL_EXPORTER_OTLP_PROTOCOL=http/json` (decision 6) | TCP `127.0.0.1:4318` |
| An OpenTelemetry SDK that the agent's author added ([#21](https://github.com/dendrobates/nobby-agents-harness/issues/21)) | The agent, in the sandbox | Any signal, OTLP/JSON or OTLP/protobuf | TCP `127.0.0.1:4318` |
| `libexec/run-span`, started by `nobby-run-span-success@.service` or `nobby-run-span-failure@.service` (`design/run-span.md`) | UID 0, outside the sandbox | One `invoke_agent` span per run of an agent unit, OTLP/JSON | Unix domain socket `/run/nobby-telemetry/harness.sock` |
| `nobby-key-proxy.service`, `nobby-host-proxy.service` ([#13](https://github.com/dendrobates/nobby-agents-harness/issues/13), `design/proxy-spans.md`) | Outside the sandbox | No span yet. Both units are accepted on the socket (implementation step 1 of that note) | Unix domain socket `/run/nobby-telemetry/harness.sock` |

Agents reach the receiver over loopback TCP, not over a Unix domain socket per agent as
`design/services.md` specifies for other services, because Claude Code's exporter and an
OpenTelemetry SDK accept only an `http` or `https` endpoint URL. A loopback TCP connection
carries no peer credentials, so the service cannot determine which agent sent a request on
port 4318 ([#46](https://github.com/dendrobates/nobby-agents-harness/issues/46)).

## systemd unit: `nobby-telemetry-proxy.service`

`ExecStart=/usr/libexec/nobby-agents-harness/telemetry-proxy`
(`nobby_harness/telemetry_proxy.py`, Python standard library only).

| Setting | Value |
|---|---|
| `User=`, `Group=` | `nobby-telemetry` |
| `CapabilityBoundingSet=` | Empty |
| `NoNewPrivileges=`, `PrivateDevices=`, `RestrictNamespaces=`, `LockPersonality=` | `yes` |
| `ProtectSystem=` | `strict`, with `ReadOnlyPaths=/run` and read-only `TemporaryFileSystem=` on `/tmp`, `/var/tmp`, `/dev/shm`, `/dev/mqueue` |
| `RuntimeDirectory=` | `nobby-telemetry`, mode 0755. The only writable path |
| `RestrictAddressFamilies=` | `AF_INET AF_INET6 AF_UNIX AF_NETLINK`. `AF_NETLINK` is for the lookup of a sender's unit (`design/agent-identity.md`). `AF_INET6` is for a backend at `[::1]`, which `nobby telemetry export` sets with no egress proxy |
| `IPAddressDeny=`, `IPAddressAllow=` | `any`, `localhost`. Unchanged when a backend is set (decision 8) |
| `MemoryMax=` | `256M` |
| `Restart=`, `RestartSec=` | `on-failure`, `30` |
| `RestartPreventExitStatus=` | `3 4` |
| `SuccessExitStatus=` | `3` |

- `EADDRINUSE` on port 4318: exit status 3. The unit ends `inactive`, is not restarted, and
  the existing listener keeps the port. `nobby check` names that process.
- The lookup of the unit of one connection of its own fails at start: exit status 4. The
  unit ends `failed` and is not restarted (`design/agent-identity.md`).
- Unparseable settings: logged at priority `err`. Spans are stored. Nothing is exported.

## OTLP/HTTP receiver on TCP 127.0.0.1:4318

HTTP/1.1. `POST /v1/traces`, `/v1/logs`, `/v1/metrics`. `Content-Type: application/json` or
`application/x-protobuf`. `Content-Encoding`: none, `identity`, `gzip`.

| Condition | Status |
|---|---|
| Other path | 404 |
| Other method | 405 |
| No `Content-Length`, two different `Content-Length` values, a `Content-Length` that is not ASCII digits, or a `Transfer-Encoding` header with any value or none | 411 |
| Body over 4 MiB, compressed or decompressed | 413 |
| A traces body with more than 10,000 spans, in either encoding | 413 |
| The bytes of the request do not fit in the bytes held at one time, for 10 s | 503 |
| Other `Content-Type` or `Content-Encoding` | 415 |
| A JSON body that does not parse, or is not an object; a protobuf body that `otlp_protobuf.py` cannot read | 400 |
| A gzip body that is not one complete gzip member: it ends early, or has bytes after the member's end | 400 |
| A JSON body with a key twice in one object, or with an object key that has an underscore, such as `resource_spans` | 400 |
| A body with attribute key `nobby.source` on any attribute list, or a key that is written to the same journal field, such as `nobby_source` | 400 |
| A check of the request fails with an error in the telemetry proxy | 503. Nothing is stored or forwarded. Counted with the rejected requests, `NOBBY_REJECTED_KEY=check` |
| The sender's unit cannot be determined | 503 |
| A body with a `gen_ai.agent.name` that the sender's unit may not state (`design/agent-identity.md`, "Verification of `gen_ai.agent.name` on TCP port 4318") | 400 |
| Otherwise | 200 |

| Limit | Value |
|---|---|
| Request body | 4 MiB |
| Spans in one traces request | 10,000: every element of every `spans` array. An OpenTelemetry SDK sends at most 512 by default |
| Request bodies read, parsed and handled at one time, all connections of port 4318 together | 4 MiB. A gzip body counts as 4 MiB |
| Time to receive the headers of a request, between two reads; idle connection | 10 s |
| Time to receive the body of a request, in total | 10 s, from when the request has its bytes of the row above. Then the request is ended and the connection closed |
| Concurrent connections on port 4318 | 256. Further connections are closed without a response |
| On `harness.sock`: request body, as sent and after gzip decompression; bodies at one time; concurrent connections | 1 MiB; 1 MiB; 64. Counted apart from port 4318 |
| `listen()` backlog | 128 |

- The 200 is written before the journald write and before the request is queued for export.
  It acknowledges receipt, not storage and not export.
- Memory ([#97](https://github.com/dendrobates/nobby-agents-harness/issues/97)). The unit has `MemoryMax=256M`. A body parsed as JSON takes up to 25
  times its size, about 100 MB for 4 MiB of small tokens. Through release 0.8.5 each
  connection could read and parse a body at the same moment, and a journal entry was built
  for every span of a request, about 600 bytes each, in a list, before one was written: one
  request of 4 MiB of empty spans, which holds 1.4 million, took 888 MB.
  - A handler takes the bytes of its request before it reads the body and gives them back
    when the request is handled (`telemetry_proxy.Budget`). A request that waits 10 s for
    them is answered 503, which an OTLP sender sends again, and is counted in the
    `not-stored` entry as `NOBBY_NOT_STORED_BUSY`.
  - A traces request with more than 10,000 spans is answered 413 after it is parsed and
    before an entry is made. Nothing of it is stored or forwarded. It is counted with the
    rejected requests, `NOBBY_REJECTED_KEY=spans`. The whole request is rejected, as for
    every other rejection: no part of a request is stored.
  - The entries are made one at a time as they are written (`each_entry()`).
  - Measured on the functions of the commit that made this change: two requests of 4 MiB of
    empty spans at once, 413 for both, peak allocation 112 MB, 7.4 s.
  - `harness.sock` has its own bytes and its own connections. The first form of this
    change, commit `7986805`, had one count of bytes and one of connections for the port and
    the socket. A request on the port with `Content-Encoding: gzip` took all 4 MiB when its
    headers arrived, and the 10 s were a limit for one read of its body, not for the body: a
    sender of one byte at a time held them for as long as it sent. The program that sends
    the run span waits 2 s and does not send again, so one agent could keep the harness's
    record of a run from being stored. Found by an outside review of commit `082294b`. The
    bodies at one time are now at most 4 MiB for the port and 1 MiB for the socket, 5 MiB
    in all. The harness sends at most 64 spans in a request (`harness_spans.py`).
- Not enforced: one sender on port 4318 can hold its 4 MiB for up to 10 s with each request
  by sending a body slowly, and can send such requests one after another; the other senders
  on the port then wait and are answered 503. A slow sender of headers holds one of the 256
  connections for as long as it sends. Neither takes anything from `harness.sock`. Delivery
  of the harness's spans is not guaranteed: a request there that waits 10 s for the 1 MiB is
  answered 503 as well. A request of 10,000 spans writes 10,000 journal entries, which
  journald's own rate limit may drop. The queue of requests for export has its own limit
  ("Export to an OTLP/HTTP backend").
- Stored: OTLP/JSON traces. Not stored: protobuf traces, and logs and metrics in either
  encoding. Those are counted per signal and encoding, reported in one entry at most every
  60 s (`NOBBY_TELEMETRY=not-stored`), and forwarded when a backend is set.
- What is checked is what is forwarded. The body of a request is forwarded as received, or
  with attributes added, and a backend reads it with its own parser. Three forms were checked
  here as one thing and read by another parser as another, found by an outside review of
  commit `f2be888`; each is now answered 400, and nothing of the request is stored or
  forwarded.
  - A gzip body of several members (RFC 1952). `zlib.decompressobj` stops at the end of the
    first, and a reader of the whole file decompresses each: `gzip(b"") + gzip(REQUEST)` was
    checked as an empty request and forwarded with REQUEST in it.
  - An object with one key twice. `json.loads` keeps the last value, and a parser that takes
    each member as it reads it takes both: `{"resourceSpans": [SPANS], "resourceSpans": []}`
    was checked as no span.
  - An object key with an underscore. The OTLP specification gives the keys of OTLP/JSON in
    lowerCamelCase and states that the names of the `.proto` files, such as
    `resource_spans`, are not valid; this module reads the lowerCamelCase names, and some
    backends read both. An attribute's key is the value of a member `key` and may have any
    character.
  - A key such as `" gen_ai.agent.name "`, with whitespace around it, is the key
    `gen_ai.agent.name`: `span_context.add_json()` compared keys without it and added no
    name beside it, while the check of the name compared them with it.
  - Cost, measured with `json.loads` on the functions of this change: 4 MiB of empty spans
    0.88 s before and 1.75 s after; 10,000 spans in 2.9 MB 0.23 s before and 0.36 s after;
    the same peak allocation.
  - Not enforced: any other difference between Python's `json` module or `otlp_protobuf.py`
    and a backend's parser. A number that Python reads as infinity and a protobuf field
    number above 32 bits are two that were not examined.
- Every body is read for `nobby.source` and `gen_ai.agent.name`: JSON with the standard
  library's `json`, protobuf with `nobby_harness/otlp_protobuf.py`
  (`design/agent-identity.md`, decision 10). A gzip body is decompressed for that, to at most
  4 MiB. The body as received is what is forwarded;
  from release 0.8.6 see `span-context.md`.

## OTLP/HTTP receiver on the Unix domain socket `/run/nobby-telemetry/harness.sock`

Specified in `design/run-span.md` and `design/proxy-spans.md`. The socket has mode 0666. A
peer is accepted when its UID from `SO_PEERCRED` is 0, or when its systemd unit, from
`nobby_harness/peer.py`, is `nobby-key-proxy.service` or `nobby-host-proxy.service`. Any
other connection is closed before a request is read and counted in a journald entry
(`NOBBY_TELEMETRY=not-admitted`, `NOBBY_NOT_ADMITTED_COUNT`), written at most every 60 s
and when the service stops. OTLP/JSON traces
only, and every span must have `nobby.source=harness`. A request whose
`(traceId, spanId)` pairs were all seen before is answered 200 and discarded; the last 4,096
pairs are remembered. Accepted requests are stored and forwarded as on the TCP port.

## journald entry format

One per span, sent to `/run/systemd/journal/socket` in the native protocol.

| Field | Value |
|---|---|
| `NOBBY_TELEMETRY` | `span` |
| `NOBBY_AGENT` | NAME when the sender's unit is that of the agent NAME. Otherwise the span attribute `gen_ai.agent.name`; if absent, the resource attribute |
| `NOBBY_UNIT` | The sender's unit when it is an agent's: `agent-NAME.service`, or the transient unit of `nobby run NAME`. Absent otherwise |
| `NOBBY_RUN_ID` | From release 0.8.6: the invocation ID of the sender's unit when it is an agent's and the kernel reports one. Absent otherwise. Written from no attribute (`span-context.md`) |
| `NOBBY_SERVICE` | Resource attribute `service.name` |
| `NOBBY_TRACE_ID`, `NOBBY_SPAN_ID`, `NOBBY_PARENT_SPAN_ID` | As received |
| `NOBBY_SPAN_NAME` | As received |
| `NOBBY_SPAN_KIND` | `internal`, `server`, `client`, `producer`, `consumer` |
| `NOBBY_START_NS`, `NOBBY_END_NS` | `startTimeUnixNano`, `endTimeUnixNano` |
| `NOBBY_DURATION_MS` | `(end - start) / 1e6`, 3 decimal places, minimum 0 |
| `NOBBY_STATUS` | `ok`, `error`, `unset` |
| `NOBBY_STATUS_MESSAGE` | `status.message` |
| `NOBBY_SOURCE` | `harness` for a span received on the Unix domain socket; otherwise absent |
| `SPAN_<KEY>` | One per span attribute |
| `RESOURCE_<KEY>` | One per resource attribute |
| `NOBBY_SPAN_JSON` | `{"resource":…,"scope":…,"span":…}` as received |
| `NOBBY_TRUNCATED` | Space-separated subset of `attributes`, `json`, `size`, `value` |
| `MESSAGE` | `AGENT: NAME, DURATION ms`, with `, failed: MESSAGE` for status `error` |
| `PRIORITY` | 4 for status `error`, otherwise 6 |
| `SYSLOG_IDENTIFIER` | `nobby-telemetry` |

Attribute key to field name: each character outside `[A-Za-z0-9]` becomes `_`, the result is
upper-cased, prefixed, and truncated to 64 characters. `gen_ai.usage.input_tokens` is
`SPAN_GEN_AI_USAGE_INPUT_TOKENS`. On a collision the first attribute is the field; both remain
in `NOBBY_SPAN_JSON`.

Attribute values: string as is, bool as `true` or `false`, int and double as decimal text,
array and kvlist as compact JSON. Span events and span links are in `NOBBY_SPAN_JSON` only.

| Limit | Value | `NOBBY_TRUNCATED` |
|---|---|---|
| One field value | 16,384 bytes, then truncated | `value` |
| Span attributes as fields; resource attributes as fields | 256 each | `attributes` |
| All fields of one entry, excluding `NOBBY_SPAN_JSON` | 49,152 bytes; later attributes are omitted | `size` |
| `NOBBY_SPAN_JSON` | 65,536 bytes, else omitted | `json` |

- `sendto()` failure: one retry without `NOBBY_SPAN_JSON`. A second failure is counted and
  reported in the `not-stored` entry as `NOBBY_NOT_STORED_SPANS`.
- `nobby telemetry list` and `show` read only entries with
  `_SYSTEMD_UNIT=nobby-telemetry-proxy.service`.
- Retention is journald's. The harness sets no `SystemMaxUse=` or `MaxRetentionSec=`.
- Rate limiting is journald's default for the unit. The unit sets no
  `LogRateLimitIntervalSec=` or `LogRateLimitBurst=`. An entry the rate limit suppresses is not
  stored, and the service still counts it as stored, because `sendto()` succeeded.
  `nobby telemetry list`, `show` and `nobby check` print the sum of `N_DROPPED` over
  journald's own entries for the unit: `MESSAGE_ID=a596d6fe7bfa4994828e72309e95d61e`,
  `_SYSTEMD_UNIT=systemd-journald.service` ([#62](https://github.com/dendrobates/nobby-agents-harness/issues/62)).

## Export to an OTLP/HTTP backend

| Parameter | Value |
|---|---|
| Sender | One thread, FIFO, one request in flight. A request under retry blocks the queue |
| Queue | In memory. 1,024 requests or 32 MiB; on overflow the oldest is dropped |
| Send timeout | 10 s |
| Retried | No response, 408, 429, 5xx. Backoff 1, 2, 5, 15, 30 s, then 30 s. No attempt limit |
| Not retried | Any other status of 400 or above. Discarded, counted per status |
| Redirects | Not followed |
| HTTP proxy | The address in `through`, section `[export]` of `/etc/nobby-agents/telemetry.conf`. `http_proxy` and `https_proxy` in the environment are ignored |
| Reporting | One entry at most every 60 s (`NOBBY_TELEMETRY=not-exported`): `NOBBY_NOT_EXPORTED_DROPPED`, `NOBBY_NOT_EXPORTED_REFUSED`, `NOBBY_NOT_EXPORTED_WAITING` |

- The queue does not survive a restart of the service. `nobby telemetry export` restarts it.
- There is no replay from journald to a backend.
- API key: systemd credential `telemetry-key`, `LoadCredential=` in the drop-in
  `20-export.conf`, source `/etc/nobby-agents/private/telemetry-key` (root, 0600). Read once
  at startup. Sent only to the backend's configured URL.
- A backend on another host is reached through the egress proxy
  (`nobby-host-proxy.service`), which keeps one egress allowlist per client name. The
  telemetry proxy's client name is `nobby-telemetry`, and its allowlist,
  `/etc/nobby-agents/hosts/nobby-telemetry.conf`, has the backend's host only. A backend on
  a loopback address uses no egress proxy and has no allowlist.

## `nobby telemetry` subcommands

| Command | Effect |
|---|---|
| `nobby telemetry list [--since WHEN]` | Per agent: `TRACES`, `FAILED`, `TOKENS IN`, `TOKENS OUT`, `LAST` |
| `nobby telemetry show AGENT [--since WHEN]` | The agent's traces, latest first, each as a span tree |
| `sudo nobby telemetry export BACKEND` | Selects BACKEND, which must have a definition file. Prompts for the API key, without echo, if the definition has `header`. Writes `telemetry.conf`, the key file, the drop-in and the egress allowlist, restarts the service, and prints the result of the test request the service sends when it starts (journal entry `NOBBY_TELEMETRY=export-check`) |
| `sudo nobby telemetry export BACKEND --address URL [--header HEADER]` | Writes `/etc/nobby-agents/telemetry-backends/BACKEND.conf`, then does the same |
| `nobby telemetry export` | Prints the selected backend and every definition file found |
| `sudo nobby telemetry export off` | Removes the `[export]` settings, the key, the drop-in and the allowlist. Storage is unaffected |

| `list` column | Definition |
|---|---|
| `TRACES` | Distinct `NOBBY_TRACE_ID`. One run of a scheduled agent is one trace; a daemon agent has many per run |
| `FAILED` | Traces with a root span of status `error` |
| `TOKENS IN`, `TOKENS OUT` | Sum of `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` over spans whose `gen_ai.operation.name` is not `invoke_agent` |
| `LAST` | Latest span end time |

- `--since` takes a `journalctl --since` value. Default `today`.
- Reading requires root, `adm` or `systemd-journal`. Otherwise exit status 1, not an empty
  table.
- No grouping or filtering options. Other queries use `journalctl` field matches
  (`journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout`) or the backend.
- `nobby telemetry on AGENT` and `off AGENT` (the Hermes Agent plugin) are unchanged.

## Backend definition file

    [backend]
    address = https://api.example.com
    header = x-example-key
    check = /auth

| Key | Required | Meaning |
|---|---|---|
| `address` | Yes | Base URL, `http` or `https`, no userinfo, query or fragment. The signal path is appended |
| `header` | No | Name of the header that carries the API key. Absent: no key |
| `check` | No | Path for a `GET` with the key, sent by `nobby telemetry export` before the restart. Absent: a `POST /v1/traces` with `{"resourceSpans":[]}` |

- Name: `[a-z0-9][a-z0-9-]{0,62}`, not `off`.
- Search order: `/etc/nobby-agents/telemetry-backends/NAME.conf`, then
  `/usr/share/nobby-agents-harness/telemetry-backends/NAME.conf`.
- Packaged: `honeycomb` (`trials/honeycomb.md`). It sets `check` because Honeycomb answers
  the empty traces request with 400 for a valid key.
- In use: `/etc/nobby-agents/telemetry.conf`, `[export]`, keys `backend` and `through`
  (`127.x.x.x:PORT`, the egress proxy's listener for `nobby-telemetry`).

## Threats not mitigated

- Another agent's `gen_ai.agent.name` in a protobuf field that `otlp_protobuf.py` does not
  inspect: one added by a version of OTLP later than 1.44.0. Every other `gen_ai.agent.name`
  is verified against the sender's unit (`design/agent-identity.md`). Only the run span is
  attributable to the harness (`design/run-span.md`).
- With a backend set: an agent with an egress allowlist exfiltrating data to the owner's
  backend account in attribute values.
- Readers of the system journal (root, `adm`, `systemd-journal`) reading attribute values.
  The harness's own clients send no prompt, completion, tool argument or tool result.
  Content capture is [#44](https://github.com/dendrobates/nobby-agents-harness/issues/44),
  not built.
- One agent exhausting the connection limit, the export queue or journald's rate limit for
  all agents. No limit is per agent.
- A third-party SDK in an agent sending message content. It is forwarded unchanged.

## Not implemented

- Decode a protobuf request into messages, or encode one. `otlp_protobuf.py` reads two
  attribute keys and their string values.
- Store protobuf traces, or logs or metrics.
- Modify a request. The transform for a `claude -p` child's spans is
  [#30](https://github.com/dendrobates/nobby-agents-harness/issues/30), in a collector.
- Keep storage, an index or a dashboard of its own.

## Rejected alternative: OpenTelemetry Collector as a package dependency

Examined 2026-12-07, Ubuntu 26.04.1, nothing installed.

- No collector package in the Ubuntu archive. Canonical's is a snap; a `.deb` cannot depend
  on a snap.
- Upstream ships `.deb`, `.rpm` and `.apk` files (0.166.0) and no APT repository.
- The upstream `.deb` starts its service at install with a default configuration that binds
  `0.0.0.0`: OTLP on 4317 and 4318, `pprof`, `zpages`, and five Jaeger and Zipkin receiver
  ports. Its `debug` exporter writes every span to the journal.

Rejected as a requirement: a dependency outside the archive, and a default configuration
that must be replaced before first use. Supported as a backend.

## Design decisions

2026-12-07:

1. Spans are stored with no configuration by the owner. Export is enabled by one command.
2. The package enables and starts `nobby-telemetry-proxy.service` at install. It is the only
   unit the package starts; the others are installed with `--no-enable --no-start`.
3. The telemetry proxy is excluded from release 0.8.2, which contains the `nobby` command and
   the Hermes Agent plugin.
4. The entry holds the complete span: every attribute as a field, plus the span as JSON. A
   fixed field set was rejected: it dropped the author's attributes, and those are forwarded
   to a backend unchanged in any case.
5. In 0.8.3 with the run span
   ([#27](https://github.com/dendrobates/nobby-agents-harness/issues/27)). Amended
   2026-12-08: [#28](https://github.com/dendrobates/nobby-agents-harness/issues/28) is not
   in 0.8.3; it follows
   [#46](https://github.com/dendrobates/nobby-agents-harness/issues/46). It is built on
   `main` with implementation steps 5 and 6 of `design/agent-identity.md`.
6. No protobuf parser. The harness's clients send OTLP/JSON, and `otel.child_env` sets
   `OTEL_EXPORTER_OTLP_PROTOCOL=http/json` for a `claude -p` child. Unparsed requests are
   counted and forwarded. The parsers exposed to agent-supplied bytes are the standard
   library's `json` and `zlib`. Amended 2026-12-12 by decision 10 of
   `design/agent-identity.md`: `nobby_harness/otlp_protobuf.py` reads attribute keys from a
   protobuf body, and is a third such parser.
7. A backend is addressed by name. The verb is `export`. `off` is an argument.
8. Egress to a backend goes through the egress proxy with a one-host allowlist; the unit's
   `IPAddressDeny=any` stays. The process parses agent-supplied bytes and holds the API key,
   so its reach is bounded outside the process. Costs: export depends on the egress proxy,
   and `nobby-telemetry` is a reserved client name there. Amended 2026-12-12: the egress
   proxy serves that list to `nobby-telemetry-proxy.service` only. So the service sends the
   test request to a backend when it starts with one set, and writes the result to the
   journal (`NOBBY_TELEMETRY=export-check`); `nobby telemetry export` restarts the service
   and prints that result. The request then also uses the key as systemd loaded it into the
   unit. Cost: one request to the backend at every start of the service.

2026-12-08:

9. No example collector configuration in 0.8.3
   ([#30](https://github.com/dendrobates/nobby-agents-harness/issues/30)).

2026-12-22, by the maintainer:

10. A traces request has at most 10,000 spans. One with more is answered 413 and nothing of
    it is stored ([#97](https://github.com/dendrobates/nobby-agents-harness/issues/97)). The
    alternatives were to store the first 10,000 and answer 200 with the `partial_success` of
    OTLP, which stores part of a request, as nothing else here does; and no limit on spans
    with the memory corrected only, which leaves one request able to write 1.4 million
    journal entries.

## Unresolved design decisions

| # | Question | Recommendation | Alternative |
|---|---|---|---|
| 10 | Honeycomb EU, `api.eu1.honeycomb.io` | A second packaged definition, `honeycomb-eu` | A `--region` option |
| 11 | More than one header per backend | One, until a backend requires two | A list of headers in the definition |

## Implementation steps

1. Receiver, journald entries, unit, package start, port in use. Built.
2. `nobby telemetry export`: definitions, settings, credential, queue. Built.
3. `nobby telemetry list`, `show`, the `nobby check` line. Built.
4. `telemetry.md`, `nobby-telemetry(1)`, `threat-model.md`. Written.

## Test coverage

Run on one virtual machine, Ubuntu 26.04.1, systemd 259, amd64 (`trials/telemetry-proxy.md`,
`trials/honeycomb.md`): install and start, storage from a Python agent and the Hermes Agent
plugin, export to Honeycomb through the egress proxy, a rejected key, port 4318 in use,
`list`, `show`. A burst of 50,000 spans in 10 requests: journald suppressed 7,500 entries, and
`list` and `nobby check` reported 7,500.

Covered by offline tests only (`tests/test_telemetry_proxy.py`, `tests/test_telemetry_export.py`): queue overflow, 429 and 5xx retry, redirects, truncation, a journald
write failure.

Not tested:

- Protobuf from Claude Code forwarded to a hosted backend.
- One stored trace with the run span, the agent's spans and a `claude -p` child's spans.
- `list` and `show` over more than one day, or over thousands of spans.
- Agent delay when nothing listens on 4318. `nobby_harness.otel` uses a 2 s timeout.
- Install on a machine that never had the harness; upgrade from released 0.8.2.
- On Ubuntu 26.10 (systemd 261): export to Honeycomb and the Hermes Agent plugin.
- arm64.

Run on 2026-12-11 and 2026-12-12 in two virtual machines, Ubuntu 26.04.1 and Ubuntu 26.10
(`trials/agent-identity.md`): the check of `gen_ai.agent.name` in OTLP/JSON and
OTLP/protobuf, with the OpenTelemetry SDK that Ubuntu packages; storage and export to a mock
backend through the egress proxy; the test request sent by the service, with a backend that
accepts, one that refuses the key and one that is stopped; the upgrade from the released
0.8.3 package with a backend set; and `apt purge` with a backend set, which leaves
`hosts/nobby-telemetry.conf` ([#74](https://github.com/dendrobates/nobby-agents-harness/issues/74)).
