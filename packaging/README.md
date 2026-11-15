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

From a clean checkout, with `debhelper`, `dh-python` and `devscripts` installed:

    V=$(dpkg-parsechangelog -l packaging/debian/changelog -SVersion); U=${V%-*}
    git archive --format=tar.gz --prefix=nobby-agents-harness-$U/ -o ../nobby-agents-harness_$U.orig.tar.gz HEAD
    tar -C .. -xzf ../nobby-agents-harness_$U.orig.tar.gz
    cp -r packaging/debian ../nobby-agents-harness-$U/debian
    cd ../nobby-agents-harness-$U && dpkg-buildpackage -us -uc

The packages install nothing that runs on its own: the approval service is installed and never
enabled or started by the package.

## Rules for the maintainer scripts

- Idempotent. A folder that exists keeps the owner and mode the administrator gave it.
- Purge removes what the package created and nothing an agent package owns. Users and groups
  stay, so that a reused id cannot inherit files.
- A running unit is never stopped by an upgrade. Read every maintainer script in the built
  package before a release, and compare the units that are active before and after an install.
