#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# packaging/build-deb.sh: a local, unsigned build of the Debian and Ubuntu packages.
# No root, no upload.
#
#   bash packaging/build-deb.sh              a test build of HEAD
#   RELEASE=1 bash packaging/build-deb.sh    the changelog's version unchanged, for a release
#   OUT=/some/directory bash packaging/build-deb.sh
#
# Source: this checkout at HEAD, without packaging/ (it is left out of the source tarball).
# Packaging: packaging/debian from the same checkout. The checkout must be clean, so that what is
# built is what the commit holds.
# Output: $OUT, by default a directory named nobby-agents-harness-build beside the checkout. What an
# earlier build left there is moved into $OUT/prev/<time>, never deleted.
# Needs: debhelper, dh-python, devscripts, lintian.
set -euo pipefail
SRC=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
OUT=${OUT:-$(dirname "$SRC")/nobby-agents-harness-build}
N=nobby-agents-harness
V=$(dpkg-parsechangelog -l "$SRC/packaging/debian/changelog" -SVersion); U=${V%-*}
T="$OUT/$N-$U"
command -v dh_python3 >/dev/null || { echo "dh-python is not installed"; exit 1; }
[ -z "$(git -C "$SRC" status --porcelain)" ] || { echo "uncommitted changes in $SRC; commit first so the build matches a commit"; exit 1; }
mkdir -p "$OUT"
old=$(find "$OUT" -maxdepth 1 -type f \( -name '*.deb' -o -name '*.buildinfo' -o -name '*.changes' -o -name '*.dsc' -o -name '*.debian.tar.*' -o -name '*.orig.tar.gz' -o -name '*.sha256' \))
if [ -n "$old" ]; then keep="$OUT/prev/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$keep"; echo "$old" | xargs -d '\n' mv -t "$keep"; echo "the earlier build's files are in $keep"; fi
rm -rf "$T"
git -C "$SRC" archive --format=tar.gz --prefix="$N-$U/" -o "$OUT/${N}_$U.orig.tar.gz" HEAD
tar -C "$OUT" -xzf "$OUT/${N}_$U.orig.tar.gz"
cp -r "$SRC/packaging/debian" "$T/debian"
cd "$T"
# A test build gets a version below the release (1.2.3-0ppa1~test...), so the released build of
# the same version replaces it on upgrade. RELEASE=1 builds the changelog version unchanged.
if [ -z "${RELEASE:-}" ]; then
  V="$V~test$(date +%Y%m%d%H%M)"
  sed -i "1s/(.*)/($V)/" debian/changelog
fi
echo "building $V from $(git -C "$SRC" log -1 --format=%h)"
dpkg-buildpackage -us -uc > "$OUT/build.log" 2>&1 || { tail -30 "$OUT/build.log"; echo "BUILD FAILED (full log: $OUT/build.log)"; exit 1; }
# The build leaves working files in debian/. release-ppa.sh compares that directory with the tag's,
# so the tree is cleaned here. The packages are already in $OUT and are not touched.
make -f debian/rules clean >> "$OUT/build.log" 2>&1 || echo "could not clean $T: run 'make -f debian/rules clean' there before release-ppa.sh"
cd "$OUT"; ls -1 ./*.deb
# What a release upload has to match: the commit and the upstream tarball of this build.
if [ -n "${RELEASE:-}" ]; then
  { echo "commit $(git -C "$SRC" rev-parse HEAD)"; sha256sum "${N}_$U.orig.tar.gz"; } > "release-$V.sha256"
  echo "recorded in $OUT/release-$V.sha256"
fi
echo "--- lintian"
lintian --info --display-info --pedantic ./*.changes 2>&1 | grep -vE "^N:" | head -40 || true
for d in ./*.deb; do echo "--- $d"; dpkg-deb -c "$d" | awk '{print $1, $2, $6}' | grep -v '/$'; done
echo "--- maintainer scripts (read them before a release)"
for d in ./*.deb; do dpkg-deb -I "$d" | grep -E '^ +[0-9]+ bytes.*(preinst|postinst|prerm|postrm)' | sed "s|^|$d: |" || true; done
