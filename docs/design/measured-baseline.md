# Measured baseline (0.5.0): `sandbox-probe` listener lines, hidden roots, unit drop-ins, IP address filter test

Status: decided by the maintainer 2026-11-23. Stage 0 is implemented and merged into `main`,
and tagged `v0.5.0`: steps 1 to 6 of the build order are built, and each change has run on a
real machine. "Test results" says what was shown in a container and what on a real machine; "Not tested" says what was not.

Stage 0 changes what the harness can show about an agent, and closes one default that fails
open. It adds no new control. After it, an owner can run one command per agent and see which
local listeners that agent reaches, whether it sees other agents' state, and whether a manual
run matches the real unit.

It has four changes and one document:

1. `threat-model.md`, decided 2026-11-20.
2. `nobby-run-agent` reads a unit together with its drop-ins.
3. The probe reports local listeners and other agents' directories.
4. The sandbox hides the state and configuration roots when a unit does not name them.
5. One test, run as root, shows whether systemd's address filter applies to loopback traffic.

Since this was written: the project stopped numbering its work in stages. "Stage 0" is the name
this work had; nothing later is called a stage.

## State before Stage 0

Read from `main` after the shared-service contract was merged.

| Fact | Where | What follows |
|---|---|---|
| The sandbox hides the state and configuration roots only when `$NOBBY_AGENTS_STATE` and `$NOBBY_AGENTS_ETC` are set and name a directory | `libexec/sandbox` | A unit that sets neither sees every agent's state and all of `/etc/nobby-agents`. The library falls back to the packaged locations when the variables are unset (`paths.py`), so such a unit works and is open. |
| The probe walks the same roots by the same rule, and inspects nothing on the network | `libexec/sandbox-probe` | With the variables unset the probe does not walk the packaged roots, so it does not show the open view either. It has no line for a local port. |
| `nobby-run-agent` reads the unit file alone | `bin/nobby-run-agent` | A grant or a limit written in a drop-in is missing from a manual run, and from a probe run through it. |
| Agents share the machine's network namespace | `libexec/sandbox` passes no network option to bwrap | Every local port is reachable from every agent. `threat-model.md` marks this open. |

The agents' own units were not examined for this note. They are not in this repository.

## Changes

Each change states what it does, what it does not do, and how it is proven. None adds a file to
the library or a new command.

### 1. `nobby-run-agent` reads the unit with its drop-ins

- **Behavior.** It reads what `systemctl cat` prints for the unit: the unit file, then every
  drop-in, prefix drop-ins such as `agent-.service.d` included, in the order systemd applies
  them. It takes the `[Service]` lines from all of them. A later line replaces an earlier one
  where systemd would, and an empty assignment (`ExecStart=`) clears what came before it. The
  sandbox options come from the `ExecStart` that remains.
- **Rationale.** `nobby-service check` already reads units through `systemctl cat`.
  `systemctl show` prints the merged result, but many properties are not printed in a form
  `systemd-run -p` accepts, so the text of the files is the safer source.
- **Not implemented.** It does not parse `[Unit]` or `[Install]`, as today. It does not promise that
  every `[Service]` line is one a transient unit accepts. That limit exists today and is
  unchanged.
- **Tests.** Offline: tests with mocks for `systemctl` and `systemd-run` on the path, which
  show the command it would run for a unit, a drop-in that adds a grant, and a drop-in that
  replaces `ExecStart`. On a real machine: case 5 of change 4.

### 2. The probe reports local listeners and other agents' directories

New lines, after the ones it prints today. The lines it prints today do not change.

| Line | Meaning |
|---|---|
| `listen ADDRESS PORT reachable` | A TCP listener the kernel lists for this network namespace, and a connection to it was accepted |
| `listen ADDRESS PORT refused` | Listed, and the connection was refused |
| `listen ADDRESS PORT no-answer` | Listed, and no response arrived within one second. When the connection failed immediately with an error other than a refusal, the error's name follows: `no-answer EPERM`. How a denied address appears is one of the things change 4 determines. |
| `listen none` | The kernel's TCP tables were read and hold no listener |
| `listen not-measured TABLE` | A table under `/proc/net` could not be read, so what it holds is not known: `tcp`, `tcp6`, or the table that lists the machine's addresses (`fib_trie`, `if_inet6`) when a listener on the wildcard address needed it. `listen none` is then never printed, and what the other tables hold is still reported. |
| `abstract NAME` | An abstract Unix socket visible to the agent. Listed, not connected to. `abstract none` when the table was read and holds none; `abstract not-measured` when it could not be read. |
| `NETWORK DATA SUBSTITUTED: ...` | The `listen` and `abstract` lines were read from a directory a test supplied, not from the kernel. Printed first, and only then. |
| `state-directories N: NAMES` | The directories directly under the state root that the agent can read: the root the unit's variable names, and the packaged one when it names none. A directory is named when the agent can read it or anything added back below it. |
| `approval-requests N` | How many agents' approval request directories the agent can read |

- **Listener discovery.** From `/proc/net/tcp` and `/proc/net/tcp6`, the sockets in the
  listening state. A listener on the wildcard address is tried on `127.0.0.1` and on each of
  the machine's own addresses. No new dependency.
- **Connection attempt.** The probe opens a TCP connection and closes it. It sends
  nothing. It connects only to addresses of the machine it runs on. A service that logs
  connections will log one.
- **Not implemented.** It does not test UDP. It does not test any outside host: that needs a target
  this repository may not name, and it is a later stage. It does not report which program owns a
  port: inside its own PID namespace the agent cannot see that. A listener that starts or stops
  between two runs makes two outputs differ.
- **Output.** It holds the machine's addresses and port numbers. The
  baseline for a real machine is stored by its owner, outside this repository.
- **Test input.** `$NOBBY_PROBE_NET` names a directory the probe reads in place of
  `/proc/net`. A test writes there the tables the probe is to read as the kernel's, so it does not depend
  on what happens to listen on the machine it runs on. It is not a setting for an owner. A run
  that uses it prints `NETWORK DATA SUBSTITUTED` before anything it reports from that directory,
  so its output cannot be mistaken for a measurement.
- **An unreadable table.** A table the probe could not read is reported as not measured, each
  table on its own. A kernel without IPv6 has no IPv6 tables; their absence there is known to
  mean none, and is the one case in which a missing table is not reported.
- **The probe is a diagnostic.** It runs as the agent it reports on, and an agent could print
  anything in its place. Its output is evidence when the owner runs it, as `nobby-run-agent`
  does, not when an agent reports that it ran.
- **Tests.** Offline, against listeners the test opens itself on loopback addresses, with the
  kernel's list written by the test: a listener is `reachable`, a listed port nothing listens
  on is `refused`, a listener listed on the wildcard address is tried on each address and
  each gets its own result, and the listener receives nothing. One test reads the kernel's own
  list. Through the real sandbox: a listener and an abstract socket created outside are reported
  from inside. The directory lines are tested with directories the test creates. No test produces
  `no-answer`: nothing offline drops a connection without responding. Tables that are empty,
  missing, or unreadable one at a time are each tested, and so is the line a run on
  substituted data prints.

### 3. The sandbox hides the roots when a unit does not name them

- **Behavior.** The sandbox always hides the packaged state root, `/var/lib/nobby-agents`, and the
  packaged configuration root, `/etc/nobby-agents`, when they exist. When a variable names a
  different directory, that directory is hidden as well. The probe walks the same set. A unit adds
  back what the agent needs, as units that set the variables do today.
- **Effect on existing units.** A unit that set neither variable loses its view of both roots
  at its next run. The probe run before and after shows exactly what it lost. The fix is a
  grant in the unit, which the owner writes.
- **Not implemented.** It does not hide the approvals root. Every agent can still read every agent's
  pending requests. The `approval-requests` line measures that gap; closing it changes how
  requests are filed and gets its own note. It does not make the sandbox refuse to run when a
  root is missing: a root that does not exist has nothing to hide.
- **Tests.** Two kinds of test, because the two paths are hard-coded and no test may write to the
  real `/var/lib` or `/etc`. One checks the options the sandbox passes to bwrap, by running a
  copy of the sandbox script in which only bwrap's path is replaced. The other inspects the view from
  inside the real sandbox. Where a packaged root exists on the machine, both prove it is hidden
  with neither variable set; where none is, they report that and prove it only for a root a
  variable names.
- **Change to `threat-model.md`.** Two rows name this default as an exception: "An agent
  reaches only the files it was granted" and "A control that fails grants nothing". The commit
  that closes the default removes those two exceptions.

### 4. One root test: does the address filter apply to loopback

Later stages rest on `IPAddressDeny=` and `IPAddressAllow=` working for traffic that never
leaves the machine. Nothing in this project has demonstrated that. This test does, or shows that it
does not.

1. A transient unit that denies one loopback address cannot connect to a listener on that
   address.
2. The same unit with one allow line for that address can.
3. A listener on the wildcard address is reached through a different, allowed address. The
   filter is on addresses, not ports.
4. What the denied connection looks like to the caller, an error or no response, is printed, so
   the probe's `no-answer` line can be read correctly.
5. A manual run through `nobby-run-agent`, of a unit whose deny line is in a drop-in, gets the
   same result as the unit itself.
6. The form later stages plan to use: every loopback address denied and one allowed. The
   allowed address is reached and another is not.

The test is `packaging/debian/tests/address-filter`. It prints one line for each of ten
attempts, with the result and the result a working filter gives.

- **Location.** `packaging/debian/tests/`, in the form Debian's package tests use, so it
  can also be run by hand as root.
- **Side effects.** It starts transient units, opens listeners on loopback addresses, and
  for case 5 writes one unit and one drop-in under `/run/systemd/system`, which it removes.
  Nothing leaves the machine.
- **When it cannot run.** Without root, without systemd, or where the kernel does not support
  the filter, it prints that nothing was proven and reports a skip. It does not pass.
- **If the filter does not apply to loopback traffic.** The stages that need the filter use a firewall rule by cgroup
  instead, and that decision is reopened. That is a result, not a failure of this stage.

## Not implemented in Stage 0

- It restricts no network access. The probe measures what is reachable; later stages restrict
  it.
- It does not give each agent its own user.
- It does not hide approval requests from other agents. It counts them.
- It changes nothing in shared services. The start-up interval recorded in `services.md` stays
  as recorded.
- It changes no agent's unit and installs nothing on any machine. Both belong to the owner.

## Design decisions

2026-11-23:

1. The sandbox always hides the packaged state and configuration roots, and a root a variable
   names as well. Hiding only the named one would leave the packaged root open to a unit that
   points the variable elsewhere.
2. The probe opens connections to local listeners. Listing alone shows that a port exists, not
   that the agent reaches it. It sends nothing and stays on the machine.
3. The probe lists abstract sockets by name and does not connect to them.
4. `threat-model.md` goes in as decided 2026-11-20, with its wording brought in line with the
   shared-service contract being on `main`. No change of meaning.
5. The offline test of the closed default runs a copy of the sandbox script in which only
   bwrap's path is replaced. The sandbox gets no setting for bwrap's path, because that would
   be one more way to disable confinement.
6. A table the probe could not read is reported as not measured, never as empty. Failure to
   observe something is not evidence that it is absent.
7. A probe run on substituted data states that in its output.

## Implementation steps

Each step passes every test on its own and stops for review.

1. The documents: `threat-model.md` and this note. No code.
2. `nobby-run-agent` and its tests. It comes before the probe on purpose: a baseline taken
   through a command that ignores drop-ins would be wrong for any unit that has one.
3. The probe's new lines and their tests. Then the owner runs the probe for each agent, with
   the sandbox as it is, and saves the output. That is the baseline.
4. The closed default, in the sandbox and the probe, with its tests and the two threat-model
   rows. Then the owner runs the probe again. The difference between the two outputs is the
   list of units that relied on the open view.
5. The root test. The owner runs it as root on a real machine. The result is reviewed before
   the next stage is planned.
6. What changed, in the changelog, `README.md` and the weaknesses section of `direction.md`.

| File | Step | Change |
|---|---|---|
| `docs/threat-model.md` (new) | 1, 4 | The decided note; two rows updated in step 4 |
| `docs/measured-baseline.md` (new) | 1, 5 | This note; "Test results" filled from what a real machine showed |
| `bin/nobby-run-agent`, `packaging/debian/nobby-run-agent.1` | 2 | The unit with its drop-ins |
| `tests/test_run_agent.py` (new) | 2 | With mocks for `systemctl` and `systemd-run` |
| `libexec/sandbox-probe`, `tests/test_sandbox_probe.py` | 3, 4 | The new lines; then the same roots as the sandbox |
| `libexec/sandbox`, `tests/test_sandbox.py` | 4 | The closed default |
| `packaging/debian/tests/` (new) | 5 | The root test |
| `packaging/debian/changelog`, `README.md`, `docs/direction.md` | 6 | What changed |

## Test results

In a container, Ubuntu 24.04, no systemd and no AppArmor, 2026-11-23, through the real sandbox:

- A sandboxed process reads `/proc/net/tcp` and `/proc/net/unix`, sees a listener on a
  loopback address and an abstract socket created outside the sandbox, and connects to that
  listener. So the probe can find listeners with no new dependency.

- Step 2: every test of `nobby-run-agent`, as root and as an unprivileged user.
- Step 3: every test of the probe's new lines, as root and as an unprivileged user, the IPv6
  one excepted: the container has no IPv6.

On a real machine, Ubuntu 26.04 with AppArmor and systemd, 2026-11-23:

- Step 2: for a unit whose sandbox grant exists only in a drop-in, a probe run through the
  `nobby-run-agent` installed before this change shows nothing of the granted directory, and a
  probe run through the changed one shows it.

- Step 3, with the sandbox as it was: the probe ran for each of nine agents and none printed
  `not-measured`, so `/proc/net` is readable inside the sandbox with AppArmor. Every agent got the
  same results from every local listener: nothing separates an agent from a local port. A unit
  that names neither root, and a unit that does not use the sandbox, each saw every agent's
  state directory. The seven units that name both roots saw only what their units add back. One
  agent has an approval requests directory, and every agent could read it.
- Before step 4: of those nine units, seven name both roots, one names neither and uses the
  sandbox, and one names neither and does not use the sandbox. So the closed default changes
  the view of one unit there.

In a container with both packaged roots created by hand, 2026-11-23:

- Step 4: with neither variable set, the sandbox as it was shows what is in both roots, and
  the changed one shows both empty. A directory added back is visible and nothing else is. Every
  test passes as root and as an unprivileged user.

On the same real machine, 2026-11-23, with the changed sandbox installed:

- Step 4: the unit that names neither root and uses the sandbox now sees both roots empty. It
  had been able to read the model sign-in that every agent uses, which is under the state
  root; it no longer can. The seven units that name both roots show no difference but the name
  of the run's own directory for secrets, which is new on every run. The unit that does not
  use the sandbox is unchanged, as it must be: the probe now lists what it sees under both
  roots, about 1,500 paths, which the probe could not show before.

- Step 5: the root test ran as root and all ten attempts produced the results of a working
  filter. A denied loopback address is not reached, on a listener bound to it and on one bound
  to the wildcard address. An allow line for an address overrides a deny line that covers it,
  in the form later stages plan: every loopback address denied and one allowed. With one
  address denied, a listener on the wildcard address is still reached through another address:
  the filter is on addresses, not ports. A manual run through `nobby-run-agent` gets the unit's
  result when the rule is only in a drop-in. A denied connection appears to the caller as
  no response, not as an error, so a `no-answer` line of the probe is how a denied address
  appears. The test left nothing behind.

Before that run the test had run only against mocks for systemd, which showed that it
reports a filter that works and one that does nothing correctly.

In a container, Ubuntu 24.04, no systemd, no AppArmor and no IPv6, 2026-11-23, after the merge:

- Decisions 6 and 7: every test passes as root and as an unprivileged user. Read from the
  kernel, the probe prints what it printed before. The tests on a real machine were not run
  again for this change.

## Not tested

- The address filter on any machine but the one above, and on Ubuntu 24.04.
- An IPv6 listener, and the address filter for IPv6 addresses.
- That a missing IPv6 table is reported as not measured on a machine that has IPv6. The test
  for it is skipped where there is no IPv6, as in the container.
- Decisions 6 and 7 on a real machine.
- A `no-answer` line from the probe itself. The root test produced the result with its own
  connection attempt, not through the probe.
- That the order `systemctl cat` prints is the order systemd applies in every case. The root
  test covers one drop-in, not every arrangement.
- That the root test runs under Debian's package test runner. The plan is a run by hand as
  root.
