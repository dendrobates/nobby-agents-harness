#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# packaging/release-ppa.sh: sign the source package of a release and upload it to a Launchpad PPA.
# Run it yourself, in your own terminal, without root. It asks before it uploads.
#
#   PPA=ppa:<owner>/<name> KEY=<gpg key fingerprint> bash packaging/release-ppa.sh [check]
#   OUT=/some/directory ...       where build-deb.sh put the release build (same default as there)
#
# "check" runs the checks and stops: nothing is signed, nothing is uploaded.
#
# Before this: tag the release (v<upstream version>), check the tag out, and build it with
#   RELEASE=1 bash packaging/build-deb.sh
# then install and test those packages. This script uploads that build's source and no other:
# it refuses unless the checkout is the tag, the build tree matches the tag, and the upstream
# tarball is the one the build recorded.
#
# An upload cannot be undone: Launchpad never allows a version string to be reused. The signer's
# name and address are the maintainer line of the changelog.
set -u
MODE=${1:-upload}
SRC=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
OUT=${OUT:-$(dirname "$SRC")/nobby-agents-harness-build}
N=nobby-agents-harness
fail(){ echo "FAIL: $*"; exit 1; }
[ -n "${PPA:-}" ] && [[ "$PPA" =~ ^ppa:([a-z0-9.+-]+)/([a-z0-9.+-]+)$ ]] || fail "set PPA=ppa:<owner>/<name>"
OWNER=${BASH_REMATCH[1]}; ARCHIVE=${BASH_REMATCH[2]}
[ -n "${KEY:-}" ] || fail "set KEY=<the fingerprint of the key Launchpad knows>"
VER=$(dpkg-parsechangelog -l "$SRC/packaging/debian/changelog" -SVersion); U=${VER%-*}; TAG="v$U"; T="$OUT/$N-$U"
M=$(dpkg-parsechangelog -l "$SRC/packaging/debian/changelog" -SMaintainer)
export DEBFULLNAME="${M%% <*}" DEBEMAIL="$(echo "$M" | sed 's/.*<\(.*\)>.*/\1/')" DEBSIGN_KEYID=$KEY

echo "== 1/4 checks for $N $VER"
[ -n "$DEBFULLNAME" ] && [ -n "$DEBEMAIL" ] || fail "no maintainer in the changelog"
[ -z "$(git -C "$SRC" status --porcelain)" ] || fail "$SRC has uncommitted changes"
git -C "$SRC" rev-parse -q --verify "$TAG^{commit}" >/dev/null || fail "there is no tag $TAG"
[ "$(git -C "$SRC" rev-parse HEAD)" = "$(git -C "$SRC" rev-parse "$TAG^{commit}")" ] || fail "the checkout is not at tag $TAG"
[ -d "$T/debian" ] || fail "no release build in $OUT (RELEASE=1 bash packaging/build-deb.sh)"
[ "$(dpkg-parsechangelog -l "$T/debian/changelog" -SVersion)" = "$VER" ] || fail "the build in $OUT is not $VER (was it built with RELEASE=1?)"
REC="$OUT/release-$VER.sha256"
[ -f "$REC" ] || fail "$REC is missing (was the build made with RELEASE=1?)"
grep -qx "commit $(git -C "$SRC" rev-parse HEAD)" "$REC" || fail "the release build was not made from this commit"
( cd "$OUT" && grep -v '^commit ' "$REC" | sha256sum -c --quiet ) || fail "the upstream tarball is not the one the release build recorded"
# The build tree must be the tag: its packaging, and every upstream file.
diff -r "$SRC/packaging/debian" "$T/debian" >/dev/null || fail "$T/debian is not the tag's packaging/debian"
git -C "$SRC" archive "$TAG" | tar -t | grep -v '/$' | while read -r f; do
  git -C "$SRC" show "$TAG:$f" | cmp -s - "$T/$f" || { echo "differs from the tag: $f"; exit 9; }; done || fail "$T does not match tag $TAG"
pub=$(curl -fsS -m 30 "https://api.launchpad.net/1.0/~$OWNER/+archive/ubuntu/$ARCHIVE?ws.op=getPublishedSources&source_name=$N&exact_match=true") || fail "cannot read the PPA from Launchpad"
echo "$pub" | python3 -c "import json,sys; sys.exit(any(e['source_package_version']==sys.argv[1] for e in json.load(sys.stdin)['entries']))" "$VER" || fail "$N $VER is already in the PPA"
echo "   ok tag $TAG ($(git -C "$SRC" rev-parse --short HEAD)), the build matches it, $VER is not in $PPA"
[ "$MODE" = check ] && { echo "CHECK DONE. Nothing signed, nothing uploaded."; exit 0; }
[ "$MODE" = upload ] || fail "the mode is upload (default) or check"

echo "== 2/4 the signed source package"
cd "$T" || fail "no build tree"
debuild -S -sa -d -k"$KEY" > "$OUT/source-$VER.log" 2>&1 || { tail -30 "$OUT/source-$VER.log"; fail "the source build"; }
cd "$OUT"
gpg --verify "${N}_${VER}_source.changes" 2>&1 | grep -q 'Good signature' || fail "the .changes is not signed by the key"
gpg --verify "${N}_${VER}.dsc" 2>&1 | grep -q 'Good signature' || fail "the .dsc is not signed by the key"
grep -v '^commit ' "$REC" | sha256sum -c --quiet || fail "the upstream tarball changed during the source build"
echo "   ok signed"

echo "== 3/4 what goes to $PPA (public)"
sed -n '/^Files:/,/^$/p' "${N}_${VER}_source.changes" | awk 'NF==5{print "   " $5, $2 " bytes"}'
read -r -p "Upload? This cannot be undone. Type yes: " a; [ "$a" = yes ] || { echo "Stopped. Signed, not uploaded."; exit 0; }

echo "== 4/4 dput"
dput "$PPA" "${N}_${VER}_source.changes" || fail "dput"
echo "UPLOADED. https://launchpad.net/~$OWNER/+archive/ubuntu/$ARCHIVE/+packages"
