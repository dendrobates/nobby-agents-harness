# Test record: spans from `nobby-key-proxy.service` and `nobby-host-proxy.service`

Design note: `design/proxy-spans.md`. Each run has its date, environment, commands and observed
results.

## 2026-12-19: implementation step 1, admission on `harness.sock` and the reads of each service's unit

Neither service sends a span in this state. The run shows that each service's unit can send
to `/run/nobby-telemetry/harness.sock`, that no other peer can, and what each unit can read
about an agent unit.

### Environment

The two virtual machines of `trials/desktop.md` (QEMU with KVM, 2 CPUs, 4 GiB), started from
their kept disks, with the released packages version 0.8.4-0ppa1 and the agents `sched`
(scheduled, with an egress allowlist), `failer` and `lr` (long-running).

| Machine | Ubuntu | systemd | Linux |
|---|---|---|---|
| A | 26.04.1 LTS | 259 (259.9-0ubuntu0.1) | 7.0.0-43-generic |
| B | 26.10 | 261 (261.3-0ubuntu3) | 7.3.0-11-generic |

Installed over the packaged files in each machine, as root: every module of `nobby_harness/`
of the working tree, and `units/nobby-telemetry-proxy.service`. No package was built.

### Commands, as root in each machine

    systemctl daemon-reload
    systemctl restart nobby-telemetry-proxy.service
    stat -c '%a %U:%G %n' /run/nobby-telemetry /run/nobby-telemetry/harness.sock
    systemctl start agent-sched.service

The probe is a Python program that sends one span with `nobby_harness.harness_spans.Sender`,
calls `nobby_harness.peer.invocation()` for `agent-lr.service` and `agent-sched.service`,
runs `systemctl show UNIT -p ExecStart -p InvocationID` for both, and reads both unit files.
It was run as each service's unit: with the service stopped, a drop-in in
`/run/systemd/system/UNIT.d/` replaced `ExecStart=` with the probe, set `Type=oneshot` and
cleared the unit's `Condition` settings, and `systemctl start UNIT` ran it. Every other
setting of the unit applied to the probe: `User=`, `ProtectSystem=strict`,
`ProtectControlGroups=yes`, `RestrictAddressFamilies=` and the rest. The drop-in was then
removed. For the second run of the probe, `agent-lr.service` was active and
`agent-sched.service` was running a program that sleeps for 45 s.

Other peers connected to the socket with a Python program that sends one `POST /v1/traces`
request: from a login session, from `systemd-run -p User=nobody`, from
`systemd-run -p User=nobby-keys`, from `systemd-run --unit=nobby-key-proxy-2 -p User=nobby-keys`,
from `systemd-run` as UID 0, and from `nobby exec lr`.

### Observed results, the same on both machines

| Item | Result |
|---|---|
| `/run/nobby-telemetry` | Mode 755, `nobby-telemetry:nobby-telemetry` |
| `/run/nobby-telemetry/harness.sock` | Mode 666, `nobby-telemetry:nobby-telemetry` |
| Run span of `agent-sched.service`, sent by `libexec/run-span` as UID 0 | Stored, `NOBBY_SOURCE=harness` |
| Probe as `nobby-key-proxy.service` (cgroup `/system.slice/nobby-key-proxy.service`, the user `nobby-keys`) | One span sent and answered 200. Stored with `NOBBY_SOURCE=harness`, the agent name the span states, and no `NOBBY_UNIT` |
| Probe as `nobby-host-proxy.service` (the user `nobby-hosts`) | The same |
| Login session, UID 1000 | Connection reset. Nothing stored |
| Transient unit, `User=nobody` | Connection reset. Nothing stored |
| Transient unit, `User=nobby-keys`, not the key proxy's unit | Connection reset. Nothing stored |
| Transient unit named `nobby-key-proxy-2.service`, `User=nobby-keys` | Connection reset. Nothing stored |
| Transient unit, UID 0 | HTTP 400 for a body with no span: the connection was accepted |
| `nobby exec lr`, inside the sandbox | `/run` holds `nobby-agents` and `systemd`. `connect()` returns `ENOENT` |
| journald entry when the telemetry proxy stopped | `NOBBY_TELEMETRY=not-admitted`, `NOBBY_NOT_ADMITTED_COUNT=4` |
| `nobby-host-proxy.service` after the probe | `active`, as before it |

Reads by each service's unit, with both agent units running:

| Read | `agent-lr.service` | `agent-sched.service` | Time |
|---|---|---|---|
| `peer.invocation()`, the extended attribute `user.invocation_id` of the unit's cgroup directory | Equal to `InvocationID` from `systemctl show` as root | Equal | 0.01 to 0.03 ms |
| `systemctl show UNIT -p ExecStart`, `--long-running` present | Yes | No | 3.1 to 5.9 ms |
| The unit file in `/etc/systemd/system`, `--long-running` present | Yes | No | 0.03 to 0.04 ms |

With neither agent unit running, `peer.invocation()` returned `None` and `systemctl show`
printed an empty `InvocationID`, for both units, as each service's unit. `systemctl show`
took 5.6 to 8.9 ms in that run.

### Test files

`tests/test_harness_spans.py`, 11 tests, against a mock HTTP server on a Unix domain socket.
`tests/test_telemetry_proxy.py`, two tests added, with the peer's unit set by the test.

### Not run

- A package build, lintian, and an install or upgrade of a package with these changes.
- `nobby-key-proxy.service` with its own program and a model service: the machines have no
  `/etc/nobby-agents/key-proxy.conf`.
- A span sent by either service's own program: neither sends one in this state.
- A peer in an agent unit outside its sandbox.
- A peer whose unit cannot be determined, on a machine. Tested with a mocked lookup only.
- Many connections from a peer that is not admitted, and the time the telemetry proxy takes
  to close them.

## 2026-12-19: implementation step 2, the span of `nobby-key-proxy.service`

### Environment

The two machines above, with every module of `nobby_harness/` of the working tree copied
over the packaged files. In each machine, as root:

- A mock model service: a Python HTTP server on `127.0.0.1:8099` that answers every request
  in the `anthropic-messages` format, answers 400 for a path that contains `bad`, waits 20 s
  for a path that contains `slow`, and records which headers each request had.
- `/etc/nobby-agents/models/mock.conf` with `api = anthropic-messages` and
  `url = http://127.0.0.1:8099`, and its key in `/etc/nobby-agents/private/model-mock`.
- `nobby keys add mock --cap 100`, then `systemctl restart nobby-key-proxy.service`.
- `nobby keys grant sched mock --show` and `nobby keys grant lr mock --show`.

No request left the machine, and no API key of a provider was used.

### Requests

- `agent-sched.service`, scheduled: its program replaced with one that sends five requests
  to the key proxy: `POST /v1/messages`; the same with `traceparent`, `tracestate` and
  `baggage` headers; `GET /v1/models`; `POST /v1/bad`; and a path with `%2e%2e`, which the
  key proxy refuses. Started with `systemctl start agent-sched.service`, and again with
  `nobby run sched`.
- `agent-lr.service`, long-running: the same program run with `nobby exec lr`, for two
  `POST /v1/messages`, one with the three headers, 40 refused paths in one loop, and
  `POST /v1/slow` with `systemctl stop nobby-key-proxy.service` 3 s after it began.
- `agent-lr.service` restarted with a drop-in `Environment=NOBBY_OTEL=off`, then one
  `POST /v1/messages`.

### Observed results, the same on both machines

| Case | Spans stored, all with `NOBBY_SOURCE=harness` |
|---|---|
| `agent-sched.service`, `POST /v1/messages` | `chat`, trace ID equal to the run ID, parent span ID equal to the run span's ID, status unset, `http.response.status_code=200` |
| The same, with a `traceparent` header | `chat`, the header's trace ID and parent span ID, `nobby.run_id` the run ID |
| `GET /v1/models` | `GET`, no `gen_ai.operation.name`, under the run span |
| `POST /v1/bad` | `POST`, status `ERROR`, `error.type=http_400`, no `nobby.key_proxy.refused` |
| The refused path | `POST`, status `ERROR`, `error.type=path-not-allowed`, `http.response.status_code=404`, `nobby.key_proxy.refused=true` |
| The run span of that run | `invoke_agent sched`, the root span. `nobby telemetry show sched` printed the four spans of the run's trace under it, each with `sent by the harness` |
| `nobby run sched` | The same five spans. `nobby.unit` is `agent-sched.run-ID.service`, and the trace ID and parent are those of that run |
| `agent-lr.service`, two `POST /v1/messages` | Two `chat` spans, each with a trace ID of its own, neither equal to the run ID, no parent span ID, `nobby.run_id` the run ID |
| `agent-lr.service`, with a `traceparent` header | `chat`, the header's trace ID and parent span ID |
| 40 refused paths | 16 spans. 40 journald entries of the key proxy with `refused=path-not-allowed`. One entry `agent=lr spans-not-sent=refusal-limit n=24` |
| `systemctl stop` with `POST /v1/slow` in progress | One span, `nobby.end=service-stopped`, status unset, no `http.response.status_code`. `systemctl stop` returned in 0.03 s; `Result=success`, `ExecMainStatus=0` |
| `NOBBY_OTEL=off` | The request was answered 200. No span |

The mock model service recorded, for each request the key proxy forwarded:
`Authorization: Bearer` with the service's key, and no `x-api-key`, `traceparent`,
`tracestate` or `baggage` header.

`nobby keys list` printed for `lr`: 4 answered, and 40 refused with `path-not-allowed`.

### Test files

`tests/test_key_proxy.py`, 15 tests added, with the sender replaced by a list and the unit's
`ExecStart` and `Environment` set by the test. `tests/test_harness_spans.py`, 6 tests added.

### Not run

- A hosted model service, a streamed response, and a model service in the `openai-chat`
  format.
- Hermes Agent and OpenClaw.
- `nobby run NAME -- COMMAND`, a model service that does not respond, and an agent that
  closes its connection during the response. Tested offline only.
- A package build, lintian, and an upgrade from the released packages.
- Export to a backend.

## 2026-12-19: implementation step 3, the usage fields of the response

### Response bodies from three model services

One request each, for a one-word reply, with `max_tokens` of 32 or 48. Each response body was
saved as received.

| Model service | Format | Requests |
|---|---|---|
| A model server on one machine, llama.cpp behind llama-swap, no key | `openai-chat` | Not streamed; streamed; streamed with `stream_options.include_usage` |
| A hosted service, with the key that an earlier trial placed in the trial virtual machine | `anthropic-messages` | Not streamed; streamed |
| A hosted service, with a key placed the same way | `openai-chat` | Not streamed; streamed; streamed with `stream_options.include_usage` |

The requests to the hosted services were sent from the trial virtual machine as root, by a program
that takes the address, headers and key from `nobby_harness.model`. They did not pass
through `nobby-key-proxy.service`.

`usage.Reader` was given each of the eight bodies whole and in chunks of 1 and 13 bytes. The
attributes were the same at each size.

| Body | Read |
|---|---|
| `anthropic-messages`, not streamed and streamed | Model, ID, finish reason `end_turn`, input 14, output 4, cache read 0, cache creation 0 |
| Hosted `openai-chat`, not streamed | Model, ID, finish reason `stop`, input 11, output 1, cache read 0 |
| Hosted `openai-chat`, streamed without `include_usage` | The same. This service sent `usage` in the stream without being asked |
| Hosted `openai-chat`, streamed with `include_usage` | The same |
| Model server, not streamed | ID, finish reason `length`, input 10, output 48, cache read 0. No model: the server reports the path of the file it loaded |
| Model server, streamed without `include_usage` | ID, finish reason. No token counts: the stream has no `usage`. It has a `timings` object, which is not read |
| Model server, streamed with `include_usage` | ID, finish reason, input 10, output 48, cache read 9 |

Those bodies are in `tests/test_usage.py` with the response IDs and fingerprints replaced,
and for the model server the model path replaced by another path, the reasoning text
replaced and the middle events of each stream left out.

### In the two virtual machines, with the mock model service

The mock answers in the `anthropic-messages` format with input 12 and output 3: one JSON
document, an event stream for a path that contains `stream`, and 4 MiB of text for a path
that contains `big`.

| Case | Result, the same on both machines except the times |
|---|---|
| `agent-sched.service`, a JSON response | Span `chat mock-model-1` under the run span: model, ID, finish reason `end_turn`, input 12, output 3 |
| The same, a streamed response | Span `chat mock-model-1`: the same fields, and cache read 0 |
| `GET /v1/models` | Span `GET` with none of those fields |
| `nobby telemetry show sched` | `chat mock-model-1    16 ms    12 in, 3 out    sent by the harness`, twice, under `invoke_agent sched` |
| `nobby telemetry list` | `sched`: 1 trace, 24 tokens in, 6 tokens out |
| Three responses of 4,194,509 bytes | Each relayed whole and its counts read. 29, 25 and 25 ms on machine A; 23, 18 and 18 ms on machine B. `MemoryPeak` of the service: 16 MiB on both |
| The same with `usage_off = mock` | Span `chat` with the body size and none of the response body fields. 13, 12 and 13 ms on machine A; 13, 11 and 11 ms on machine B |
| `nobby keys add mock --cap 100` with `usage_off = mock` in the file | The line is kept |
| `usage_off = other` | The service ended at start with exit status 2 and the message that `other` is not one of `services` |

### Test files

`tests/test_usage.py`, new, 22 tests. `tests/test_key_proxy.py`, 7 tests added.

### Not run

- A request of an agent to a hosted model service through `nobby-key-proxy.service`.
- A hosted service's response with tool calls, with more than one choice, or longer than a
  few hundred bytes.
- Hermes Agent and OpenClaw.
- A package build, lintian, and an upgrade from the released packages.

## 2026-12-19: implementation step 4, the egress proxy's span

In the two virtual machines, with the modules of the clone copied over the released
packages. The host is `python3 -m http.server` on the same machine at `127.0.0.1:8099`,
listed by its address in the allowlists of `sched` and `lr`. No name was resolved and no
other machine was reached. The results were the same on both machines.

| Case | Result |
|---|---|
| `agent-sched.service`: a tunnel to the listed address | Span `CONNECT`, `allowed`, 25 bytes sent, 645 received, the same counts as the journald entry |
| The same run: a plain `GET` with a path and a query | Span `GET`, `allowed`, 0 bytes sent, 645 received. The entry stored in journald has neither the path, the query nor the request's `Proxy-Authorization` value |
| The same run: `CONNECT unlisted.example:443` | Answered 403. Span `CONNECT`, `refused`, `error.type=host-not-allowed`, no byte counts |
| `nobby telemetry show sched` | The three spans under `invoke_agent sched` in the run's trace, each with `sent by the harness`; the third with `failed: host-not-allowed` |
| `agent-lr.service`, long-running: two tunnels | Two spans, each the root span of its own trace |
| The same unit: 40 refused requests | 40 answers of 403, 40 journald entries, 16 spans, and the line `agent=lr spans-not-sent=refusal-limit n=24` |
| `nobby network deny lr 127.0.0.1:8099` with a tunnel open | The tunnel was closed 5.0 s after it opened. Span with 10 bytes sent and `nobby.end=no-longer-allowed`, no error |
| `systemctl stop nobby-host-proxy.service` with a tunnel open | The stop took 0.03 s, `Result=success`. One span with 10 bytes sent and `nobby.end=service-stopped` |
| `agent-lr.service` with `Environment=NOBBY_OTEL=off` | The tunnel was served. No span |
| `NOBBY_TELEMETRY=not-admitted` entries | None |
| `MemoryPeak` of `nobby-host-proxy.service` | 13 MiB |

### Test files

`tests/test_host_proxy.py`: class `Spans`, 13 tests, which also runs the tests of
`StaysOpen` with spans sent; class `Tally`, 1 test.

### Not run

- A host on another machine, and a name that is resolved.
- The verdict `watched`, `nobby.end=silent`, and a host that does not accept the connection.
- An agent's own HTTP client or a proxy setting of an agent: the requests were written to
  the proxy's address by a test program inside the agent unit.
- Hermes Agent and OpenClaw.
- A package build, lintian, and an upgrade from the released packages.

## 2026-12-19: implementation step 5, a call counted once, and the spans in `list` and `show`

In the two virtual machines, with the modules of the clone copied over the released
packages. The mock model service gave each response an ID of its own. A test program inside
the agent unit made each model call through `nobby-key-proxy.service` with its own HTTP
client, and sent a span of its own for the call through `nobby_harness.otel.span` with the
response's ID, as `nobby_harness.model.ask` does. The results were the same on both
machines.

| Case | Result |
|---|---|
| `agent-sched.service`: two model calls, one tunnel | Four `chat` spans stored: two with `NOBBY_UNIT=agent-sched.service`, two with `NOBBY_SOURCE=harness`, in pairs with the same `SPAN_GEN_AI_RESPONSE_ID`, each with 12 tokens in |
| `nobby telemetry show sched` | One trace: `invoke_agent sched`, under it the four `chat` spans and `CONNECT 127.0.0.1:8099`, the three from the two services with `sent by the harness` |
| `agent-lr.service`, long-running: two model calls, one tunnel, one refused host | `nobby telemetry show lr` printed one trace with the agent's two `chat` spans, then the line for requests the two services served, `run RUN_ID`, and four spans: `CONNECT unlisted.example:443` with `failed: host-not-allowed`, `CONNECT 127.0.0.1:8099`, and two `chat mock-model-1` with `12 in, 3 out` |
| `nobby telemetry list` | `lr`: 1 trace, 0 failed, 24 tokens in, 6 out. `sched`: 1 trace, 0 failed, 24 in, 6 out. Each agent made two calls of 12 in and 3 out |
| `nobby telemetry show lr --json` | `traces`: 1 trace, `tokens_in` 0. `proxy_spans`: `ok`, `truncated` false, 4 spans, each with `server_address`, `server_port`, `run_id`, `trace_id` and `provenance` `harness` |
| The same as a user who cannot read the system journal | Status `partial`; `traces` and `proxy_spans` `unavailable`, `permission_denied` |

### Test files

`tests/test_telemetry_read.py`: class `ProxySpans`, 14 tests. `tests/test_model.py` and
`tests/test_hermes_plugin.py`: 1 test each.

### Not run

- `nobby_harness.model.ask` inside an agent unit: the model service's settings were not
  given to the agent. The test program called `nobby_harness.otel.span`, which `model.ask`
  calls.
- Hermes Agent: whether its `post_api_request` hook passes the response's ID.
- More than 50 such spans, and more than 500.
- A package build, lintian, and an upgrade from the released packages.

## 2026-12-19: a test build, lintian, and the upgrade from release 0.8.4.1

### Build

A test build of commit `d64b3b3` with `packaging/build-deb.sh`, on the machine that holds
the clone, Ubuntu 26.04.1, as a user who is not root: version `0.8.5-0ppa1~test202612192005`.
Both packages were built. `lintian --info --display-info --pedantic`, lintian 2.129.0,
printed no `E:` line and no `W:` line. `python3-nobby-harness` contains `usage.py` and
`harness_spans.py`.

### Upgrade

Two new virtual machines from the distributions' cloud images, Ubuntu 26.04.1 (systemd 259)
and Ubuntu 26.10 (systemd 261). The results were the same on both, except the number of
requests the mock backend received after the reboot, 16 and 15. The spans stored in journald
were the same. The count is of requests, each with one span or more; the reason for the
difference was not determined.

Before the upgrade, with the package files of release 0.8.4.1 and its commands: two agents
from `nobby new` and one unit written by hand; `nobby-key-proxy.service` with a mock model
service and a token for two agents; an egress allowlist for one agent with a host at the
machine's own address on its network interface; the shared service `echo`; telemetry
exported to a mock backend at that address. The SHA-256 of 30 files of the setup was
recorded. Each check ran every agent once.

| Check | Result |
|---|---|
| On release 0.8.4.1 | Each agent ran. One span with `NOBBY_SOURCE=harness` for each agent, the run span. `/run/nobby-telemetry` mode 0700 |
| After `apt-get install` of the test build, with no other action | Exit status 0. Each agent ran; the model call was answered 200 and the listed host was reached. 30 of 30 files unchanged. `nobby check` exit status 0, no failed unit. The package restarted `nobby-telemetry-proxy.service`: `/run/nobby-telemetry` mode 0755, `harness.sock` mode 0666. `nobby-key-proxy.service` and `nobby-host-proxy.service` were not restarted and sent no span. Neither wrote a line about spans |
| After `systemctl restart` of those two | Spans with `NOBBY_SOURCE=harness` for the agent with the allowlist: its run span, one `chat` and two `CONNECT`; for the second agent: its run span and one `chat`. The mock backend received 16 requests, 12 before |
| After a reboot | The same spans. Every service active. `nobby telemetry show` printed `chat`, `CONNECT ADDRESS:4340` and `CONNECT ADDRESS:4349` with `failed: host-not-allowed` under the run span, each with `sent by the harness` |
| `NOBBY_TELEMETRY=not-admitted` entries | None |

### Not run

- The mock model service of this run states no usage, so no span had token counts.
- The listed host is on the same machine.
- `nobby telemetry show AGENT --json` and the other `--json` commands with the installed
  test build.
- Removal and purge of the test build.

## 2026-12-19: Hermes Agent and OpenClaw through the key proxy to hosted model services

One virtual machine, Ubuntu 26.04.1, that holds Hermes Agent 0.23.5 and OpenClaw, each
adopted as a long-running agent with a token of the key proxy and an egress allowlist of
one host. The test build `0.8.5-0ppa1~test202612192005` was installed over a test build of
0.8.4, and the key proxy and the egress proxy were restarted. `nobby check`: exit status 0.
Six requests reached hosted model services.

### Hermes Agent, model service `deepseek`, one turn with one tool call

| Observation | Result |
|---|---|
| The key proxy's journald entries | Three `POST /chat/completions`, each answered 200 |
| Spans of the key proxy | Three `chat deepseek-flash`, each with a response ID, token counts, the cache-read count and the finish reason: 277 in and 12 out, `stop`; 11,155 in and 54 out, `tool_calls`; 11,237 in and 83 out, 11,008 read from the cache, `stop`. Each response was streamed |
| Spans of the plugin | `invoke_agent hermes`, two `chat deepseek-flash` with 11,155 and 54, and 11,237 and 83, and `execute_tool terminal`. No `gen_ai.response.id` on either `chat` span. The plugin sent no span for the call of 277 tokens |
| Why no ID | Hermes Agent 0.23.5 gives the hook `post_api_request` a `response` built by `_api_response_payload_for_hook` in `agent/api_request_hooks.py`: model, upstream provider, finish reason, message and usage. `api_request_id` is `TURN:api:N` |
| `nobby telemetry list`, test build | `hermes`: 45,061 tokens in, 286 out. The three calls used 22,669 and 149 |
| `nobby telemetry list`, with `telemetry_read.py` of decision 9 copied over the test build, on the same stored spans | `hermes`: 22,669 tokens in, 149 out |
| `nobby telemetry show hermes --json`, the same | The agent's trace: `tokens_in` 0. `proxy_spans`: the three `chat` spans and two `CONNECT` spans |

### The egress proxy, from inside the unit of Hermes Agent

| Request | Result |
|---|---|
| `https://example.com`, on the allowlist | Status 200. Span `CONNECT example.com:443`, 206 ms, `sent by the harness` |
| `https://example.org`, not on it | No answer from the host. Span `CONNECT example.org:443`, `failed: host-not-allowed` |

### OpenClaw, model service `anthropic`, one turn with one tool call

| Observation | Result |
|---|---|
| The key proxy's journald entries | Three `POST /v1/messages`, each answered 200 |
| Spans of the key proxy | Three `chat claude-opus-5-5` with a response ID: 27,398 in and 71 out, `tool_use`; 27,478 in and 3 out, 27,394 read from the cache, `end_turn`; 532 in and 104 out, `end_turn` |
| Trace | The three spans are in one trace: OpenClaw sends a `traceparent` request header |
| `nobby telemetry list` | `openclaw`: 55,408 tokens in, 178 out. OpenClaw sends no span of its own |

No line about spans not sent was written by either service.

### Not run

- Ubuntu 26.10.
- The count of a Hermes Agent call once with installed packages: `telemetry_read.py` was
  copied over the test build, and no new turn was made.
- A non-streamed response, and a local model server, through the key proxy.
- Whether Hermes Agent's hooks for an auxiliary call would report the call of 277 tokens.

## 2026-12-19: export to Honeycomb, and a new Hermes Agent turn with decision 9

The same virtual machine, Ubuntu 26.04.1, with the test build and `telemetry_read.py` of
decision 9 copied over it. `sudo nobby telemetry export honeycomb` took the ingest key from
a file readable by root only; the backend accepted the test request with status 200. One
turn of Hermes Agent 0.23.5 with one tool call made three requests to the model service
`deepseek`, and one request to `https://example.com` was made from inside the agent unit.
The export was turned off afterwards.

| Observation | Result |
|---|---|
| Stored `chat` spans | Three of the key proxy with a response ID: 277 in and 15 out, 11,155 and 110, 11,292 and 2. Two of the plugin with no ID: 11,155 and 110, 11,292 and 2 |
| `nobby telemetry list` | `hermes`: 1 trace, 22,724 tokens in, 127 out: the three calls once each |
| `nobby telemetry show hermes` | The agent's trace with its two `chat` spans, then under the run ID `CONNECT example.com:443` and the three `chat deepseek-flash` spans of the key proxy |
| The telemetry proxy | No `NOBBY_TELEMETRY=not-exported` entry. Three connections to `api.honeycomb.io:443` through the egress proxy |
| Honeycomb, spans of `gen_ai.agent.name` `hermes` in the 7 minutes of the run | 17 spans, all with `service.name` `agents`. With `nobby.source` `harness`: 3 `chat deepseek-flash`, 3 `CONNECT`, 6 `GET`, 1 `invoke_agent hermes`. With no `nobby.source`: 2 `chat deepseek-flash`, 1 `execute_tool terminal`, 1 `invoke_agent hermes` |
| Honeycomb, `SUM(gen_ai.usage.input_tokens)` and `SUM(gen_ai.usage.output_tokens)` | All spans: 45,171 and 239. `nobby.source = harness`: 22,724 and 127. No `nobby.source`: 22,447 and 112 |

The 6 `GET` spans and 2 of the 3 `CONNECT` spans began before the turn, when the agent
started. Which requests they are was not examined.

### Not run

- A query in Honeycomb's own views for agents: only the sums above were queried.
- Ubuntu 26.10.
- Packages built after decision 9.
