# Working on nobby-agents-harness

For an AI assistant, and useful to any contributor. This repository is the source of truth; if
something here disagrees with a chat's memory, this wins.

## Read first

1. `README.md` for what exists.
2. `docs/direction.md` for what the project is for, what is decided and what is not.
3. The design note of whatever you are about to touch: `docs/oversight.md`,
   `docs/confinement-baseline.md`, `docs/services.md`. Where the doc of a feature is a guide,
   its decisions are in `docs/design/` and its dated test runs in `docs/trials/`:
   `docs/design/approvals.md`, `docs/design/approval-service.md`,
   `docs/design/key-proxy.md`, `docs/design/notifications.md`,
   `docs/design/private-network.md`.
4. `packaging/README.md` before a build or a release.

## Rules

- **Strangers read everything here.** No hostnames, network details, personal identifiers or
  secrets, in code, tests, docs, examples or commit messages. Use `example.com` and made-up
  ids. Record where a secret lives, never its value.
- **Mechanism, not policy.** The owner of a machine decides; the harness provides the means.
- **Modular.** The core knows no specific service. An addition is a new file with one documented
  entry point (a notification channel, an approval surface), not an edit to the core. One
  settings loader, `nobby_harness.config`.
- **Design before code.** A new shared service or a change of behaviour gets a note in `docs/`
  that the maintainer decides on, then is built in steps that each stop for review.
- **Fail safe.** Silence is never consent. A setting that does not read grants nothing. A secret
  never appears in an error or a log line.
- **Tests run offline.** Every test file runs with `python3 tests/<file>` and nothing in it
  leaves the machine; outside services are stand-ins. A test is named for the behaviour it
  proves. Run all of them before a commit.
- **Dependencies** are the Python standard library, or a package in the distribution's archive.
- **Say what is proven and what is not.** Tested against a stand-in is not tested against the
  real service; say which.
- **Plain writing.** Short, direct, no figurative phrasing, no em dashes. Use the standard
  technical term when one exists: remove, revoke, egress proxy, secret, span. Do not invent a
  phrase for a thing that has a name. Two names are fixed: "owner" for the person who runs the
  machine, and "egress proxy" for `nobby-host-proxy.service`. Docs say what a thing does and
  what it does not prevent.
- **Guides and records are separate.** A doc a user follows says what to type and what happens.
  Decision dates and dated test runs go in the design note or the commit, not in the guide.
- **Commit messages.** A commit made with an AI assistant ends with its `Co-Authored-By`
  line. No `Claude-Session` line and no other link to a private conversation: a reader
  cannot open it, and the repository is the record.

## What this repository does not hold

It produces a release. Installing that release on a machine, the machine's own settings and
tokens, and any one owner's agents belong to that owner's own records, not here.

## Release

`packaging/README.md`. Releases are by feature, and the maintainer chooses the features: the
ones a release is to hold are listed in `docs/direction.md` under "The next release", and it is
made when all of them are done. Do not propose a release for work that merely happens to be
ready. The changelog entry is written with the work and left `UNRELEASED`. The maintainer then
runs one command, `bash packaging/release.sh`: it tests, tags, builds, installs the build,
checks it as root, and uploads after one typed yes. An upload cannot be taken back, so only the
maintainer runs it.
