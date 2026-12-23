# Contribution rules for nobby-agents-harness

These rules apply to every change in this repository, by a human contributor or an AI coding
assistant. Where this file conflicts with context an assistant has stored from an earlier
session, this file takes precedence.

## Required reading, in order

1. `README.md`: the components and commands that exist.
2. `docs/direction.md`: project scope, final decisions, unresolved decisions, and the features
   of the next release.
3. The documents of the feature being changed:

   | Document | Path | Content |
   |---|---|---|
   | Design note | `docs/design/<feature>.md` | Specification, design decisions, test coverage |
   | Guide | `docs/<feature>.md` | Commands and the behavior that results |
   | Test record | `docs/trials/<feature>.md` | Dated test runs |

4. `packaging/README.md`, before a package build or a release.

## Rules

### 1. No host-specific data, personal data or secrets

The repository is public. This rule covers source, tests, documents, examples, commit
messages, issues and issue comments.

- No real hostname, IP address or URL of a private host. Use `example.com`.
- No person's name, email address, username or account ID, except the copyright line of a
  license header and the maintainer line of `packaging/debian/changelog`.
- No secret value: API key, token, password. State the path where a secret is stored, never
  its value. Use invented IDs in examples.

### 2. Mechanism, not policy

A feature provides a mechanism and a setting. It does not hard-code a choice that belongs to
the owner: which hosts an agent may reach, which actions require approval, which backend
receives telemetry, who is notified. Those are read from the owner's settings under
`/etc/nobby-agents`.

### 3. Modularity

- No module in `nobby_harness` that other modules import names a specific external service,
  such as Slack or Honeycomb.
- An addition is a new file with one documented entry point: a notification channel in
  `nobby_harness/channels/`, an approval frontend in `nobby_harness/frontends/`, a telemetry
  backend definition file. It requires no edit to an existing module.
- Every settings file is parsed by `nobby_harness.config`. No module has its own parser.

### 4. Design note before code

A new shared service, or a change to existing behavior, starts with
`docs/design/<feature>.md`. The maintainer decides each numbered design decision.
Implementation follows in numbered steps. Each step ends with the maintainer's review before
the next step starts.

### 5. Fail closed

- An approval request with no response is denied.
- A settings file that does not parse grants no permission.
- A secret value never appears in an exception message, a log entry or command output.

### 6. Tests

- Each test file runs standalone: `python3 tests/<file>`.
- No test connects to another host. External services are mocks.
- A test's name states the behavior it verifies.
- Run every test file before each commit. `tests/run-all` runs them in parallel, one process
  for each processor (`JOBS=N` sets another number), and prints each file that fails with the
  last 25 lines of its output:

      tests/run-all

### 7. Dependencies

The Python standard library, or a package in the Ubuntu archive.

### 8. State the evidence for each claim

A statement that something works names how it was tested: an offline test against a mock, a
run in a virtual machine (with the Ubuntu and systemd versions), or a run against the real
external service. A behavior tested only against a mock is described as tested against a
mock.

### 9. Documents are specifications

The reader is an engineer who knows Linux, systemd, HTTP and OpenTelemetry and has not read
this repository. `docs/design/telemetry-delivery.md` is the reference example for a design
note.

Each kind of document has its own reader:

| Document | Reader | Content |
|---|---|---|
| `README.md` | A visitor deciding whether to use the project or contribute to it | What the project is, why it exists, how to install it and run the first command. Full sentences, with reasons stated |
| Guide | An owner operating an agent | Commands and the behavior that results |
| Design note | A reviewer or contributor | Specification, design decisions, test coverage |
| Test record | A reader checking the evidence | Date, environment, commands, observed results |

The points below apply to all four, except that `README.md` explains the project's
reasoning: a visitor knows Linux and does not know this project.

- **State behavior, interfaces, limits, defaults and failure modes,** with the numbers in the
  code: "at most 1,024 requests and 32 MiB", not "a bounded queue".
- **Name each component by its identifier:** the module, command, unit, file path, field or
  attribute key. Write `nobby-telemetry-proxy.service`, `nobby_harness.otel` or
  `nobby-agent step`, not "the proxy", "the library" or "every client".
- **Define a project term at its first use in each document:** owner, agent unit, sandbox,
  backend.
- **Use the standard technical term:** directory, secret, systemd credential, restart,
  revoke, retry, parse, forward, truncate, OOM kill, span attribute. Do not substitute an
  everyday word or an invented phrase for one.
- **Do not explain what the reader knows:** what a systemd directive does, what a journald
  trusted field is, how HTTP or OTLP works. Before a commit, delete every sentence from which
  a maintainer of systemd or of the OpenTelemetry Collector would learn nothing.
- **Put fields, statuses, limits and commands in tables.**
- **A heading names its content:** "Design decisions", "Unresolved design decisions", "Test
  coverage", "Default behavior". Not "Decided", "Open", "Tested" or "Design".
- **Rationale** is in the "Design decisions" section of a design note, one clause per
  decision.
- **State what is not enforced and what is not implemented,** in sections with those names.
- **Format:** commands, paths, unit names and identifiers in code formatting. A GitHub issue
  is a link, never a bare number. No em dashes. No marketing language and no figurative
  phrasing.
- **Two fixed terms:** "owner" is the person who administers the host. "Egress proxy" is
  `nobby-host-proxy.service`.

The same rules apply to strings a program prints, comments, docstrings, commit messages and
issues.

`tests/test_terminology.py` fails when a file gains a phrase it has a rule for. Correct the
text. Never add a line to `tests/terminology_baseline.txt` and never raise a count in it. A
phrase with no rule is corrected where it is found.

### 10. Guides, design notes and test records are separate documents

- A guide has no decision dates and no test runs.
- A design note has the specification, the dated design decisions and a summary of test
  coverage.
- A test record has, for each run: the date, the environment, the commands and the observed
  results. Observed results and quoted program output in a test record are never changed.

### 11. Commit messages

A commit made with an AI coding assistant ends with the assistant's `Co-Authored-By`
trailer. It has no `Claude-Session` trailer and no other link to a private conversation.

## Not in this repository

The repository produces releases of the `nobby-agents-harness` package. It does not contain
any host's files under `/etc/nobby-agents`, any secret, or any owner's agents.

## Releases

Procedure: `packaging/README.md`.

- A release is defined by its features. The maintainer lists them in `docs/direction.md`,
  section "The next release". The release is made when all of them are complete. Do not
  propose a release because other work is complete.
- Each change adds its entry to `packaging/debian/changelog` under the `UNRELEASED` version,
  and to `docs/releases/<version>.md`, the release notes: what a user of the release must
  know, breaking changes first.
- Each release updates `README.md` wherever the release changed what it states: the
  features, the commands, the table of mechanisms and the Status section.
  `packaging/release.sh` stops when the Status section does not name the release.
- `bash packaging/release.sh` runs the tests, tags, builds, installs the build, verifies it
  as root, and uploads after the maintainer types `yes`. An upload cannot be reverted. Only
  the maintainer runs this command.
