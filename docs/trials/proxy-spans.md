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
