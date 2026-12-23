# Packaging

How the harness is packaged for a distribution. The harness itself is distribution-neutral; what
is specific to one distribution lives in a directory here.

- `debian/` for Debian and Ubuntu. Three binary packages from one source:
  `python3-nobby-harness` (the library), `nobby-agents-harness` (the sandbox, the helpers, the
  commands, and the units of the approval service, the key proxy, the egress proxy and the
  telemetry proxy; it creates the agents' user, a user for each of those four services, the group `nobby-approvers`,
  and the state and configuration roots) and `nobby-desktop` (the graphical interface, in
  `/usr/share/nobby-desktop`; optional, and no other package depends on it or recommends it).
  `packaging/release.sh` requires all three from the build and installs the first two on the
  machine that releases.

Another distribution gets its own directory beside it.

## Source and packaging in one repository

The packaging is in this repository so that one tag names both. A release is built from a tag:
the upstream source is the tag's files without this directory, and `packaging/debian/` from the same
tag is laid over it as `debian/`.

This directory is left out of the source tarball (`export-ignore` in `.gitattributes`), which is the
usual arrangement for a package in the `3.0 (quilt)` source format: the upstream tarball holds no
packaging, and the packaging travels in its own tarball beside it.

## Build: Debian and Ubuntu

With `debhelper`, `dh-python`, `devscripts` and `lintian` installed, from a clean checkout:

    bash packaging/build-deb.sh

That is a test build of HEAD, unsigned, with a version just below the release's so that the
released build replaces it. The packages are written to a directory beside the checkout (`OUT=` chooses
another). Nothing an earlier build left there is deleted; it is moved into `prev/`.

The package enables and starts one service, the telemetry proxy. The approval service, the key
proxy and the egress proxy are installed and never enabled or started by the package.

The package installs `README.md`, `NOTICE`, the `docs/` directory and the `examples/` directory under
`/usr/share/doc/nobby-agents-harness/`, as Debian Policy specifies for additional documentation. No
program reads anything there, so it may be deleted.

## Release criteria

Releases are by feature, and the maintainer chooses the features. Decided by the maintainer,
2026-11-25. First the maintainer names the features of a release; `docs/direction.md`
lists them under "The next release", with whether each is done. Only the maintainer adds one
there or removes one. The release is made when every one of them is done, and not before.

Work that is finished and was not chosen waits on the main branch, unreleased, with its lines in
the changelog. Nothing is released on its own because it happens to be ready.

## Releasing to a PPA

One command, run by the maintainer, as themselves:

    bash packaging/release.sh

It does a whole release in order and stops at the first failure:

1. Runs every test file: `bash tests/run-all`, which runs them in parallel, one process for
   each processor that `nproc` counts. `JOBS=N bash packaging/release.sh` sets another number.
   A file that fails is printed with the last 25 lines of its output, and the release stops.
2. Marks the changelog entry for release if it is `UNRELEASED`, commits that, and tags
   `v<upstream version>`.
3. Builds the packages from the tag.
4. Installs that build on this machine.
5. As root, with the installed build: creates an agent, has systemd start it, runs it, shows
   what it can reach, and removes it. Then it adopts an existing agent, in place and as a
   copy, and removes those. Then it adopts a daemon agent, stops it and checks that it shut
   down, kills it and checks that systemd restarts it, and removes it. This is the only test that
   runs as root from the installed package, and every release gets it. Since 0.8.1 an agent
   adopted with `--yes` has a limited network (`docs/private-network.md`), so these checks
   also start the egress proxy, and stop it when they remove the last limited agent on the
   machine.
6. Signs the source package and uploads it, after one typed yes. It shows what changed in the
   maintainer scripts since the release before, so that they are read first.
7. Pushes the branch and the tag, and creates a release on the code host: the notes in
   `docs/releases/<upstream version>.md`, no packages.
8. With `COPY_TO` set, prints the command that copies the release to each series `COPY_TO`
   names: `bash packaging/release.sh copy`. It copies nothing and does not wait.
   `copyPackage` with `include_binaries=true` copies binary packages that are published, and
   Launchpad publishes them after its build. Through release 0.8.6 this step ran
   `packaging/copy-ppa.py wait` and blocked until then.

Nothing is pushed and nothing is uploaded before the yes. Stopped before it, the tag is deleted,
so that the same version can be released again once the fault is fixed; the build stays
installed. An upload cannot be undone: Launchpad never allows a version to be used twice.

`bash packaging/release.sh check` runs the tests and reports what a release would do, and changes
nothing.

`bash packaging/release.sh verify` runs step 5 alone, on the build that is installed, and tags,
builds and uploads nothing. It needs neither `PPA=` nor `KEY=`, and it runs with uncommitted
changes in the checkout. Step 5 leaves four users, `_nobby-agent-rel-new`,
`_nobby-agent-rel-inplace`, `_nobby-agent-rel-copy` and `_nobby-agent-rel-long`: the names of its
four agents are fixed, and `nobby remove` never deletes a user, so every release uses the same
four.

Without `docs/releases/<upstream version>.md` neither runs: a release is not created without
its notes. Neither runs when `README.md` has no line that contains `Release <upstream version>
is packaged`: the Status section of `README.md` names the release.

`bash packaging/release.sh copy` copies the version at the top of the changelog to each series
in `COPY_TO`. It needs `PPA=` and `COPY_TO=`, and no `KEY=`. It fails when no series has
that version published with its binary packages, and skips a series that already has the
version. The copy is `copyPackage` with `include_binaries=true`: each series gets the build
Launchpad made for the upload series, under one version. The first copy prints a Launchpad URL
that authorizes an OAuth token with the access level "Change Non-Private Data". The token is
stored in `~/.config/nobby-agents-harness/launchpad.credentials`, mode 0600. The copy requires
`python3-launchpadlib`.

Where it uploads, which key signs and which repository gets the release are the maintainer's
own and are in no file here. They come from the environment, or from
`~/.config/nobby-agents-harness/release.conf`: lines `PPA=`, `KEY=` and, optionally, `REPO=` and
`COPY_TO=` (series names separated by spaces).

The steps by hand, which is what the command runs: `RELEASE=1 bash packaging/build-deb.sh` from
the tag; install and test; `PPA=ppa:<owner>/<name> KEY=<fingerprint> bash
packaging/release-ppa.sh check`, then the same without `check`; then the next section.

Proven on one machine: 0.6.1 and 0.7.0 were released with it, 2026-11-25. Each time it ran the
tests, marked the changelog, tagged, built, installed the build, checked it as root, uploaded
after the yes and pushed. Not proven: the last step as it now is. Through 0.8.1 it attached the
packages built in step 3 to the release. It now creates the release with notes only, and that has
not run.

The copy, run once: 2026-12-14, `packaging/copy-ppa.py wait` copied 0.8.4.1-0ppa1 from `resolute`
to `stonking` in the maintainer's PPA, and Launchpad published it there. 2026-12-23, step 8 of
the 0.8.6 release ran `packaging/copy-ppa.py wait` and copied 0.8.6-0ppa1 from `resolute` to
`stonking`. Not proven: step 8 as it now is, and `bash packaging/release.sh copy` after a
release.

## The release on the code host

It holds the tag, the notes and the source. It holds no packages. Decided by the maintainer,
2026-12-03.

The PPA builds the package from the uploaded source, and that build is the only one published.
The build from step 3 is installed and tested on the maintainer's machine and goes nowhere else:
it has the same name and version as the PPA's build and is a different file, and two public
packages with one name and version cannot be told apart in a report.

Releases through 0.8.1 attached the step 3 build and a signed checksum file, as a second source
for when the PPA could not be reached. That has ended. When the PPA cannot be reached, an install
or an upgrade waits for it, or the package is built from the tag with `build-deb.sh`.

By hand:

    gh release create v<upstream version> --repo <owner>/<name> --verify-tag \
        --title "<upstream version>" \
        --notes-file docs/releases/<upstream version>.md

`gh` is one way; the code host's web page does the same. `--repo` names the repository, so that
it works from any directory. `--verify-tag` refuses a tag that is not already pushed, so a release
cannot be made from anything but the tag.

## The release notes

`docs/releases/<upstream version>.md`, written with the work, as the changelog entry is. The
changelog lists every change. The notes state what a user of the release has to know, in this
order, leaving out a section that has nothing in it:

1. One or two sentences: what the release is for. No heading above them; the code host
   shows the version as the title.
2. Breaking changes, or "Read before upgrading": what stops working or behaves differently
   after the upgrade, with the old form and the new one.
3. New.
4. Security fixes, then Fixes: what was wrong before, and what happens now.
5. What it does not prevent, when a new feature has a limit an owner would not expect.
6. Install, and links to the changelog at the tag and to the comparison with the release
   before. Links are absolute URLs: the code host does not resolve a relative link in a
   release.

A release of small fixes still names each fix.

## Rules for the maintainer scripts

- Idempotent. A directory that exists keeps the owner and mode the owner gave it.
- Purge removes what the package created and nothing an agent package owns. Users and groups
  stay, so that a reused id cannot inherit files.
- After an upgrade the package has systemd reload the unit files (`systemctl daemon-reload`).
  It starts and stops nothing but the telemetry proxy, which it restarts.
- A running unit is never stopped by an upgrade. Read every maintainer script in the built
  package before a release, and compare the units that are active before and after an install.
