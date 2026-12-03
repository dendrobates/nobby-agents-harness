# Packaging

How the harness is packaged for a distribution. The harness itself is distribution-neutral; what
is specific to one distribution lives in a folder here.

- `debian/` for Debian and Ubuntu. Two binary packages from one source:
  `python3-nobby-harness` (the library) and `nobby-agents-harness` (the sandbox, the helpers, the
  commands, and the units of the approval service, the key proxy and the way out; it creates
  the agents' user, a user for each of those three services, the groups `nobby-approvers` and
  `nobby-callers`, and the state and configuration roots).

Another distribution gets its own folder beside it.

## How code and packaging stay together

The packaging is in this repository so that one tag names both. A release is built from a tag:
the upstream source is the tag's files without this folder, and `packaging/debian/` from the same
tag is laid over it as `debian/`.

This folder is left out of the source tarball (`export-ignore` in `.gitattributes`), which is the
usual arrangement for a package in the `3.0 (quilt)` source format: the upstream tarball holds no
packaging, and the packaging travels in its own tarball beside it.

## Building, Debian and Ubuntu

With `debhelper`, `dh-python`, `devscripts` and `lintian` installed, from a clean checkout:

    bash packaging/build-deb.sh

That is a test build of HEAD, unsigned, with a version just below the release's so that the
released build replaces it. The packages land in a folder beside the checkout (`OUT=` chooses
another). Nothing an earlier build left there is deleted; it is moved into `prev/`.

The packages install nothing that runs on its own: the approval service, the key proxy and the
way out are installed and never enabled or started by the package.

## When to release

Releases are by feature, and the maintainer chooses the features. Decided by the maintainer,
2026-11-25. First the maintainer says which features a release is to hold; `docs/direction.md`
lists them under "The next release", with whether each is done. Only the maintainer adds one
there or takes one away. The release is made when every one of them is done, and not before.

Work that is finished and was not chosen waits on the main branch, unreleased, with its lines in
the changelog. Nothing is released on its own because it happens to be ready.

## Releasing to a PPA

One command, run by the maintainer, as themselves:

    bash packaging/release.sh

It does a whole release in order and stops at the first thing that fails:

1. Runs every test file.
2. Marks the changelog entry for release if it is `UNRELEASED`, commits that, and tags
   `v<upstream version>`.
3. Builds the packages from the tag.
4. Installs that build on this machine.
5. As root, with the installed build: makes an agent, has systemd start it, runs it, looks at
   what it can reach, and removes it again. Then it adopts an agent that exists, both ways it
   can run, and removes those. Then it adopts one that stays up, stops it and sees that it shut
   down, kills it and sees systemd start it again, and removes it. This is the only test that
   runs as root from the installed package, and every release gets it. Since 0.8.1 an agent
   adopted with `--yes` has a limited network (`docs/private-network.md`), so these checks
   also start the way out, and stop it again when they remove the last limited agent on the
   machine.
6. Signs the source package and uploads it, after one typed yes. It shows what changed in the
   maintainer scripts since the release before, so that they are read first.
7. Pushes the branch and the tag, and attaches the packages to a release on the code host.

Nothing is pushed and nothing is uploaded before the yes. Stopped before it, the tag is taken
back, so that the same version can be tried again once the fault is put right; the build stays
installed. An upload cannot be taken back: Launchpad never lets a version be used twice.

`bash packaging/release.sh check` runs the tests and says what a release would do, and changes
nothing.

Where it uploads, which key signs and which repository gets the release are the maintainer's
own and are in no file here. They come from the environment, or from
`~/.config/nobby-agents-harness/release.conf`: lines `PPA=`, `KEY=` and, optionally, `REPO=`.

The steps by hand, which is what the command runs: `RELEASE=1 bash packaging/build-deb.sh` from
the tag; install and test; `PPA=ppa:<owner>/<name> KEY=<fingerprint> bash
packaging/release-ppa.sh check`, then the same without `check`; then the next section.

Proven on one machine: 0.6.1 and 0.7.0 were released with it, 2026-11-25. Each time it ran the
tests, marked the changelog, tagged, built, installed the build, checked it as root, uploaded
after the yes and pushed. Not proven: the last step. Both times the packages were not attached
to a release on the code host: the checksums were signed with `gpg --batch`, which forbids a key
on a hardware token to ask for its PIN. `--batch` is gone; the step has not run since.

## A second source for the packages

A PPA is sometimes unreachable. An outage does not touch an installed harness, but it blocks an
install or an upgrade. So each release also carries its packages on the code host, which depends
on neither the PPA nor the machine that built them.

The PPA stays the supported way to install. What is attached is the build from step 2, the one
that was installed and tested in step 3, not the build the PPA made from the same source. The
PPA's archive signature does not cover it, so the checksum file is signed with the release key.

In the folder the release build is in:

    sha256sum *_<version>_*.deb > SHA256SUMS
    gpg --clearsign -u <fingerprint> SHA256SUMS
    gh release create v<upstream version> --repo <owner>/<name> --verify-tag \
        --title "<upstream version>" \
        --notes "Packages for Ubuntu. The PPA is the supported way to install." \
        *_<version>_*.deb SHA256SUMS.asc

`gh` is one way; the code host's web page does the same. `--repo` names the repository, because
the folder the build is in is not a checkout and `gh` cannot tell from it. `--verify-tag` refuses
a tag that is not already pushed, so a release cannot be made from anything but the tag.

To install from a release when the PPA cannot be reached: download the two packages and
`SHA256SUMS.asc`, then

    gpg --verify SHA256SUMS.asc && sha256sum -c SHA256SUMS.asc
    sudo apt install ./python3-nobby-harness_*.deb ./nobby-agents-harness_*.deb

`sha256sum -c` warns that the signature's lines are improperly formatted; that is expected, and
it still fails on a package that does not match.

First used for 0.3.0. Not proven yet: downloading the packages back from a release and
installing from them.

## Rules for the maintainer scripts

- Idempotent. A folder that exists keeps the owner and mode the administrator gave it.
- Purge removes what the package created and nothing an agent package owns. Users and groups
  stay, so that a reused id cannot inherit files.
- After an upgrade the package has systemd read the unit files again (`systemctl daemon-reload`).
  It starts and stops nothing.
- A running unit is never stopped by an upgrade. Read every maintainer script in the built
  package before a release, and compare the units that are active before and after an install.
