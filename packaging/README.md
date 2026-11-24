# Packaging

How the harness is packaged for a distribution. The harness itself is distribution-neutral; what
is specific to one distribution lives in a folder here.

- `debian/` for Debian and Ubuntu. Two binary packages from one source:
  `python3-nobby-harness` (the library) and `nobby-agents-harness` (the sandbox, the helpers, the
  commands, the approval service's unit; it creates the service users, the group
  `nobby-approvers` and the state and configuration roots).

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

The packages install nothing that runs on its own: the approval service is installed and never
enabled or started by the package.

## Releasing to a PPA

1. Add the changelog entry, commit, tag `v<upstream version>`, and check the tag out.
2. `RELEASE=1 bash packaging/build-deb.sh`. It records the commit and the upstream tarball.
3. Install those packages somewhere real and test them. Read every maintainer script.
4. `PPA=ppa:<owner>/<name> KEY=<fingerprint> bash packaging/release-ppa.sh check`, then the
   same without `check`. It uploads only the build from step 2, only from the tag, and asks
   before it uploads. An upload cannot be taken back.
5. Once the PPA has published the build, attach the packages from step 2 to a release on the
   code host, made from the same tag (next section).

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
- A running unit is never stopped by an upgrade. Read every maintainer script in the built
  package before a release, and compare the units that are active before and after an install.
