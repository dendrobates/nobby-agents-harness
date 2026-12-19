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
