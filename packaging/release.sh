#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# packaging/release.sh: a whole release in one command. Run it yourself, in your own terminal,
# as yourself; it asks for sudo where it needs it and for one yes before the upload.
#
#   bash packaging/release.sh          release the version at the top of the changelog
#   bash packaging/release.sh check    run the tests and report what a release would do; change nothing
#   bash packaging/release.sh verify   run step 5 alone, on the build that is installed; no test, no tag,
#                                      no build, no upload. It needs neither PPA nor KEY, and it runs
#                                      with uncommitted changes in the checkout.
#   bash packaging/release.sh copy     copy the version at the top of the changelog to the series in
#                                      COPY_TO, once Launchpad has published its build. It needs PPA and
#                                      COPY_TO, and no KEY.
#
# What it does, in order, stopping at the first failure:
#   1. runs every test file, in parallel (tests/run-all)
#   2. marks the changelog entry for release if it is UNRELEASED, commits that, and tags
#   3. builds the packages from the tag (build-deb.sh): python3-nobby-harness, nobby-agents-harness
#      and nobby-desktop
#   4. installs that build on this machine: the first two. nobby-desktop is not installed here
#   5. as root, with the installed build: creates an agent, has systemd start it, runs it, shows
#      what it can reach, and removes it; then adopts an existing agent, in place and as a
#      copy, and removes those too; then adopts a daemon, stops it and checks that it
#      shut down, kills it and checks that systemd restarts it, and removes it. Each of the four
#      runs as a Unix user of its own, _nobby-agent-NAME. The names are fixed (rel-new,
#      rel-inplace, rel-copy, rel-long): nobby remove never deletes a user, so the four users
#      stay on this machine and the next release uses them again.
#   6. signs the source package and uploads it to the PPA (release-ppa.sh), after you type yes
#   7. pushes the branch and the tag, and creates a release on the code host: the notes in
#      docs/releases/<version>.md, no packages. Without that file nothing is started.
#   8. with COPY_TO set: prints the command that copies the release to each series in COPY_TO,
#      bash packaging/release.sh copy. It copies nothing and does not wait: Launchpad copies
#      binary packages only after it has built and published them.
# Nothing is pushed and nothing is uploaded before step 6's yes. Stopped before that, the tag is
# deleted, so that the same version can be released again once the fault is fixed. The build
# from step 4 stays installed. An upload cannot be undone: Launchpad never allows a version to be
# used twice.
#
# Where it uploads, which key signs, and which repository gets the release are the maintainer's
# own, and are in no file of this repository. They come from the environment or from
#   ~/.config/nobby-agents-harness/release.conf      lines of NAME=value, parsed and never executed
#     PPA=ppa:<owner>/<name>
#     KEY=<fingerprint of the key registered with Launchpad>
#     REPO=<owner>/<name>        optional; without it step 7 creates no release
#     COPY_TO=<series> ...       optional; the series bash packaging/release.sh copy copies to
set -euo pipefail
MODE=${1:-release}
SRC=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
OUT=${OUT:-$(dirname "$SRC")/nobby-agents-harness-build}
N=nobby-agents-harness
C=packaging/debian/changelog
step(){ printf '\n== %s\n' "$*"; }
fail(){ echo "STOPPED: $*" >&2; exit 1; }
CONF=${NOBBY_RELEASE_CONF:-${XDG_CONFIG_HOME:-$HOME/.config}/nobby-agents-harness/release.conf}
cfg(){ if [ -f "$CONF" ]; then sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$CONF" | tail -1 | sed 's/[[:space:]]*$//'; fi; }
PPA=${PPA:-$(cfg PPA)}; KEY=${KEY:-$(cfg KEY)}; REPO=${REPO:-$(cfg REPO)}; COPY_TO=${COPY_TO:-$(cfg COPY_TO)}

[ "$MODE" = release ] || [ "$MODE" = check ] || [ "$MODE" = verify ] || [ "$MODE" = copy ] || fail "the mode is check, verify, copy, or nothing"
[ "$(id -u)" != 0 ] || fail "run it as yourself, not as root; it asks for sudo where it needs it"
if [ "$MODE" = copy ]; then
  [ -n "$PPA" ] && [ -n "$COPY_TO" ] || fail "set PPA and COPY_TO, in the environment or in $CONF (the top of this file says how)"
  PPA=$PPA COPY_TO=$COPY_TO exec python3 "$SRC/packaging/copy-ppa.py"
fi
[ "$MODE" = verify ] || { [ -n "$PPA" ] && [ -n "$KEY" ]; } || fail "set PPA and KEY, in the environment or in $CONF (the top of this file says how)"
cd "$SRC"
[ "$MODE" = verify ] || [ -z "$(git status --porcelain)" ] || fail "$SRC has uncommitted changes"
[ "$MODE" = verify ] || BRANCH=$(git symbolic-ref --short -q HEAD) || fail "the checkout is on no branch"
V=$(dpkg-parsechangelog -l "$C" -SVersion); U=${V%-*}; TAG="v$U"
DIST=$(dpkg-parsechangelog -l "$C" -SDistribution)
SERIES=$DIST
if [ "$DIST" = UNRELEASED ]; then
  SERIES=$(dpkg-parsechangelog -l "$C" -o1 -c1 -SDistribution 2>/dev/null) || SERIES=
  [ -n "$SERIES" ] && [ "$SERIES" != UNRELEASED ] || fail "the changelog has no earlier entry to take the series from"
fi
if [ "$MODE" = verify ]; then HAVE_TAG=0
elif git rev-parse -q --verify "$TAG^{commit}" >/dev/null; then
  [ "$(git rev-parse HEAD)" = "$(git rev-parse "$TAG^{commit}")" ] || fail "there is a tag $TAG already, on another commit: $U was released or tried. Open a new changelog entry."
  HAVE_TAG=1
else HAVE_TAG=0; fi
DEBS=("$OUT/python3-nobby-harness_${V}_all.deb" "$OUT/${N}_${V}_all.deb")
# Built and required in step 3, and not installed in step 4: nobby-desktop depends on GTK 4 and
# libadwaita, which this machine may not have, and step 5 runs no part of it.
BUILT=("${DEBS[@]}" "$OUT/nobby-desktop_${V}_all.deb")
# The notes the release on the code host shows: what a user of this version has to know.
NOTES="docs/releases/$U.md"
[ -s "$NOTES" ] || fail "there are no release notes for $U: write $NOTES and commit it (packaging/README.md says what goes in it)"
# README.md is the page a visitor to the code host reads, and the package installs it. Its Status
# section names the release: release 0.8.6 was made with a README.md that stated 0.8.5.
grep -qF "Release $U is packaged" README.md || fail "README.md does not state release $U: update its Status section and what else $U changed in it, and commit it"

log=$(mktemp); trap 'rm -f "$log"' EXIT
# verify: steps 1 to 4 are not run.
if [ "$MODE" != verify ]; then
step "1/8 the tests"
# tests/run-all runs the files in parallel, one process for each processor or JOBS, and prints each file that
# fails with the last 25 lines of its output.
bash tests/run-all > "$log" 2>&1 || { cat "$log"; fail "bash tests/run-all"; }
echo "   ok every test file passes"

if [ "$MODE" = check ]; then
  step "what a release would do"
  echo "   version     $V, tag $TAG$([ "$HAVE_TAG" = 1 ] && echo ' (exists, on this commit)')"
  echo "   changelog   $([ "$DIST" = UNRELEASED ] && echo "UNRELEASED, to be marked for $SERIES and committed" || echo "marked for $DIST")"
  echo "   branch      $BRANCH, at $(git log -1 --format=%h)"
  echo "   upload to   $PPA, signed by the key ending ${KEY: -8}"
  echo "   release on  ${REPO:-no repository is set, so no release would be created}"
  echo "   copy to     ${COPY_TO:-no series is set, so nothing would be copied}"
  echo "   notes       $NOTES, $(wc -l < "$NOTES") lines"
  echo "CHECK DONE. Nothing was changed."
  exit 0
fi

MADE_TAG=0; UPLOADED=0
finish(){
  rm -f "$log"
  if [ "$MADE_TAG" = 1 ] && [ "$UPLOADED" = 0 ]; then
    git -C "$SRC" tag -d "$TAG" >/dev/null 2>&1 || true
    echo "Nothing was uploaded and nothing was pushed. The tag $TAG was deleted, so $U can be released again." >&2
  fi
}
trap finish EXIT

step "2/8 the changelog and the tag"
if [ "$DIST" = UNRELEASED ]; then
  sed -i "1s/) UNRELEASED;/) $SERIES;/" "$C"
  line=$(grep -n '^ -- ' "$C" | head -1 | cut -d: -f1)
  sed -i "${line}s/>  .*/>  $(date -R)/" "$C"
  git commit -q -m "changelog: $U is for release" -m "Made by packaging/release.sh: the entry for $U goes from UNRELEASED to $SERIES, with today's date. Every test file passed first." "$C"
  echo "   marked for $SERIES and committed"
fi
if [ "$HAVE_TAG" = 0 ]; then git tag "$TAG"; MADE_TAG=1; fi
echo "   $TAG is $(git log -1 --format=%h)"

step "3/8 the build"
RELEASE=1 bash packaging/build-deb.sh > "$OUT.release.log" 2>&1 || { tail -30 "$OUT.release.log"; fail "the build (full log: $OUT.release.log)"; }
for d in "${BUILT[@]}"; do [ -f "$d" ] || fail "the build left no $d"; done
echo "   ok ${BUILT[*]##*/}"
# The maintainer scripts run as root on every machine that installs this. Show what changed in
# them since the release before, so that it is read before the upload.
before=$(git describe --tags --abbrev=0 "$TAG^" 2>/dev/null || true)
scripts=(packaging/debian/*.preinst packaging/debian/*.postinst packaging/debian/*.prerm packaging/debian/*.postrm)
if [ -n "$before" ] && ! git diff --quiet "$before" "$TAG" -- "${scripts[@]}" 2>/dev/null; then
  echo "   the maintainer scripts changed since $before:"
  git --no-pager diff "$before" "$TAG" -- "${scripts[@]}" | grep -E '^[+-][^+-]' | sed 's/^/     /'
else echo "   the maintainer scripts are unchanged since ${before:-the first release}"; fi

step "4/8 install the build on this machine (sudo)"
sudo apt-get install -y --reinstall "${DEBS[@]}" > "$log" 2>&1 || { tail -25 "$log"; fail "the install"; }
[ "$(dpkg-query -W -f='${Version}' "$N")" = "$V" ] || fail "$N $V is not what is installed"
echo "   ok $N $V is installed"
fi

step "5/8 the installed build, as root: an agent is made, started by systemd, run, looked at and removed"
[ "$MODE" != verify ] || echo "   installed: $N $(dpkg-query -W -f='${Version}' "$N" 2>/dev/null || echo 'not installed')"
[ "$(nobby --version)" = "nobby ${V%-*}" ] || fail "nobby --version does not say ${V%-*}"
nobby help > "$log" 2>&1 || { tail -5 "$log"; fail "nobby help"; }
nobby-agent --help > "$log" 2>&1 || { tail -5 "$log"; fail "nobby-agent --help"; }
echo "   ok nobby --version, nobby help and nobby-agent --help, as an ordinary user"
# The names are fixed, and each is removed first: a run that was stopped may have left one.
a="rel-new"
gone(){ sudo nobby remove "$a" --purge --yes > /dev/null 2>&1 || true; }
gone
sudo nobby new "$a" || { gone; fail "nobby new"; }
[ "$(systemctl show "agent-$a.service" -p User --value)" = "_nobby-agent-$a" ] || { gone; fail "the unit of the new agent does not have User=_nobby-agent-$a"; }
sudo systemctl start "agent-$a.service" || { sudo journalctl -u "agent-$a.service" -o cat -n 15 --no-pager || true; gone; fail "systemd could not start the agent's own unit"; }
echo "   ok systemd started agent-$a.service; its last lines:"
sudo journalctl -u "agent-$a.service" -o cat -n 3 --no-pager | sed 's/^/     /' || true
# Telemetry (docs/telemetry.md): the run span of that run. With the telemetry proxy running it is
# stored in the journal. With another program on TCP port 4318, such as an OpenTelemetry
# Collector, run-span sends it to that program, and this check cannot see that it arrived.
bad=$(systemctl list-units --failed --no-legend --plain 'nobby-*' "agent-$a*" | awk '{print $1}' | tr '\n' ' ')
[ -z "$bad" ] || { gone; fail "units in the failed state: $bad"; }
ran=0; for _ in $(seq 20); do
  if sudo journalctl -q -o cat --no-pager --since -5min -u "nobby-run-span-success@agent-$a.service.service" | grep -q "^Finished .*Run span for agent-$a.service"; then ran=1; break; fi
  sleep 0.5
done
[ "$ran" = 1 ] || { gone; fail "the run span's unit did not run to its end after agent-$a.service"; }
if [ "$(systemctl is-active nobby-telemetry-proxy.service 2>/dev/null || true)" = active ]; then
  kept=0; for _ in $(seq 20); do
    if [ -n "$(sudo journalctl -q -o json --no-pager --since -5min _SYSTEMD_UNIT=nobby-telemetry-proxy.service NOBBY_SOURCE=harness "NOBBY_AGENT=$a" | head -c 1)" ]; then kept=1; break; fi
    sleep 0.5
  done
  [ "$kept" = 1 ] || { gone; fail "the telemetry proxy is running and the journal has no run span for $a"; }
  sudo nobby telemetry list > "$log" 2>&1 && grep -q "^$a " "$log" || { tail -8 "$log"; gone; fail "nobby telemetry list does not name $a"; }
  echo "   ok telemetry: the run span is in the journal, sent by the harness, and nobby telemetry list names the agent"
else
  held=$(sudo ss -ltnpH 'sport = :4318' | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | head -1)
  [ -n "$held" ] || { gone; fail "the telemetry proxy is not running and no program has TCP port 4318, so telemetry was not checked: sudo systemctl start nobby-telemetry-proxy.service"; }
  said=$(sudo journalctl -q -o cat --no-pager --since -5min -u "nobby-run-span-success@agent-$a.service.service" | grep 'run-span:' || true)
  [ -z "$said" ] || { gone; fail "the program on TCP port 4318 ($held) did not accept the run span: $said"; }
  echo "   ok telemetry: TCP port 4318 belongs to $held, the telemetry proxy is inactive and not failed, and $held answered the run span with HTTP 2xx"
  echo "      not checked: that $held stored or forwarded it. This machine stores no span."
fi
sudo nobby run "$a" > "$log" 2>&1 || { tail -15 "$log"; gone; fail "nobby run"; }
sudo nobby show "$a" > "$log" 2>&1 || { tail -15 "$log"; gone; fail "nobby show"; }
echo "   ok run and show; show printed $(wc -l < "$log") lines"
sudo nobby remove "$a" --purge --yes > "$log" 2>&1 || { tail -15 "$log"; fail "nobby remove"; }
for p in "/etc/systemd/system/agent-$a.service" "/etc/systemd/system/agent-$a.timer" "/usr/local/share/nobby-agents/$a" "/etc/nobby-agents/$a" "/var/lib/nobby-agents/$a"; do
  ! sudo test -e "$p" || fail "nobby remove --purge left $p"
done
echo "   ok removed, and nothing of it remains"

# An existing agent, adopted in place and as a copy. It lives under the home directory, as a real one does,
# so that the sandbox hides it until the unit adds it back.
work=$(mktemp -d "$HOME/.nobby-release-check.XXXXXX"); mkdir "$work/state"
me=$(id -un); b="rel-inplace"; c="rel-copy"
gone(){ for x in "$b" "$c"; do sudo nobby remove "$x" --purge --yes > /dev/null 2>&1 || true; done; rm -rf "$work"; }
for x in "$b" "$c"; do sudo nobby remove "$x" --purge --yes > /dev/null 2>&1 || true; done
printf '#!/bin/sh\nn=$(cat "%s/state/runs" 2>/dev/null || echo 0)\necho $((n + 1)) > "%s/state/runs"\necho "the agent that was here already ran as $(id -un)"\n' "$work" "$work" > "$work/run.sh"
printf '#!/bin/sh\necho "the copied agent ran as $(id -un) from $(dirname "$0")"\n' > "$work/say.sh"
# In place: it runs as a user of its own, with the person's directory mounted for it with the owner
# mapped (docs/design/agent-identity.md). It keeps its file between runs, and on disk the file
# belongs to the person.
sudo nobby adopt "$b" --in-place --rw "$work/state" --no-model --yes -- /bin/sh "$work/run.sh" > "$log" 2>&1 || { tail -20 "$log"; gone; fail "nobby adopt --in-place"; }
grep -q "ran as _nobby-agent-$b\$" "$log" || { tail -20 "$log"; gone; fail "the agent adopted in place did not run as _nobby-agent-$b"; }
sudo systemctl start "agent-$b.service" || { sudo journalctl -u "agent-$b.service" -o cat -n 15 --no-pager || true; gone; fail "systemd could not start the unit of the agent adopted in place"; }
[ "$(cat "$work/state/runs")" = 2 ] || { gone; fail "the agent adopted in place did not keep its file between its two runs"; }
[ "$(stat -c %U "$work/state/runs")" = "$me" ] || { gone; fail "the file of the agent adopted in place does not belong to $me on disk"; }
echo "   ok adopted in place: it ran as _nobby-agent-$b, systemd started its unit, it kept its file, and the file belongs to $me on disk"
# Copied: it runs as a user of its own from a copy that belongs to the person.
sudo nobby adopt "$c" --copy --code "$work" --no-model --yes -- /bin/sh "$work/say.sh" > "$log" 2>&1 || { tail -20 "$log"; gone; fail "nobby adopt --copy"; }
grep -q "ran as _nobby-agent-$c from /usr/local/share/nobby-agents/$c\$" "$log" || { tail -20 "$log"; gone; fail "the copied agent did not run as _nobby-agent-$c from its copy"; }
[ "$(stat -c %U "/usr/local/share/nobby-agents/$c/say.sh")" = "$me" ] || { gone; fail "the copy does not belong to $me"; }
echo "   ok adopted as a copy: it ran as _nobby-agent-$c, and the copy belongs to $me"
for x in "$b" "$c"; do sudo nobby remove "$x" --purge --yes > "$log" 2>&1 || { tail -15 "$log"; gone; fail "nobby remove $x"; }; done
[ -f "$work/run.sh" ] && [ -f "$work/say.sh" ] || fail "removing the adopted agents touched the directory the first one was left in"
! sudo test -e "/usr/local/share/nobby-agents/$c" || fail "nobby remove left the copy"
rm -rf "$work"
echo "   ok both removed; the agent's original directory was not touched"

# A daemon agent (docs/daemon-agents.md), adopted in place. The mock takes a
# second to shut down and leaves a file when it has, and writes a line each time it starts.
work=$(mktemp -d "$HOME/.nobby-release-check.XXXXXX"); mkdir "$work/state"
d="rel-long"
gone(){ sudo nobby remove "$d" --purge --yes > /dev/null 2>&1 || true; rm -rf "$work"; }
sudo nobby remove "$d" --purge --yes > /dev/null 2>&1 || true
cat > "$work/stay.py" <<'PY'
import os, signal, sys, time
state = sys.argv[1]
def stop(*_):
    time.sleep(1)
    open(os.path.join(state, 'finished'), 'w').write('x')
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
open(os.path.join(state, 'starts'), 'a').write(f'{os.getuid()}\n')
while True: time.sleep(0.2)
PY
sudo nobby adopt "$d" --in-place --daemon --memory 256M --rw "$work/state" --no-model --yes -- /usr/bin/python3 "$work/stay.py" "$work/state" > "$log" 2>&1 || { tail -20 "$log"; gone; fail "nobby adopt --daemon"; }
grep -q 'It is still running' "$log" || { tail -20 "$log"; gone; fail "adopt did not say the daemon agent was running"; }
[ "$(sudo systemctl is-active "agent-$d.service")" = active ] || { gone; fail "the daemon agent is not running under systemd"; }
[ "$(head -1 "$work/state/starts")" = "$(id -u "_nobby-agent-$d")" ] || { gone; fail "the daemon agent did not run as _nobby-agent-$d"; }
[ ! -e "/etc/systemd/system/agent-$d.timer" ] || { gone; fail "a daemon agent was given a timer"; }
echo "   ok adopted as a daemon: systemd started it, it runs as _nobby-agent-$d, and it has no timer"
sudo systemctl stop "agent-$d.service" || { gone; fail "systemd could not stop the daemon agent"; }
[ -e "$work/state/finished" ] || { gone; fail "a stop killed the daemon agent before it had shut down"; }
echo "   ok a stop let it shut down"
sudo systemctl start "agent-$d.service" || { gone; fail "systemd could not start the daemon agent a second time"; }
sleep 1
sudo pkill -KILL -f "^/usr/bin/python3 $work/stay.py" || { gone; fail "the daemon agent was not there to be killed"; }
again=0; for _ in $(seq 40); do sleep 0.5; if [ "$(wc -l < "$work/state/starts")" -ge 3 ]; then again=1; break; fi; done
[ "$again" = 1 ] && [ "$(sudo systemctl is-active "agent-$d.service")" = active ] || { gone; fail "systemd did not restart the daemon agent after it was killed"; }
echo "   ok killed, systemd restarted it"
sudo nobby remove "$d" --purge --yes > "$log" 2>&1 || { tail -15 "$log"; gone; fail "nobby remove of the daemon agent"; }
[ "$(sudo systemctl is-active "agent-$d.service" 2>/dev/null || true)" != active ] || { gone; fail "nobby remove left the daemon agent running"; }
! sudo test -e "/etc/systemd/system/agent-$d.service" || fail "nobby remove left the unit of the daemon agent"
[ -f "$work/stay.py" ] || fail "removing the daemon agent touched the directory it was left in"
rm -rf "$work"
echo "   ok removed; it is not running, and the directory it was in was not touched"
echo "   left on this machine, because the harness never deletes a user: $(getent passwd "_nobby-agent-$a" "_nobby-agent-$b" "_nobby-agent-$c" "_nobby-agent-$d" | cut -d: -f1 | tr '\n' ' ')"
if [ "$MODE" = verify ]; then echo "VERIFY DONE. Step 5 passed on the installed build. Nothing was tagged, built or uploaded."; exit 0; fi

step "6/8 sign and upload to $PPA"
PPA=$PPA KEY=$KEY OUT=$OUT bash packaging/release-ppa.sh || fail "release-ppa.sh"
[ -f "$OUT/${N}_${V}_source.ppa.upload" ] || fail "not uploaded"
UPLOADED=1

step "7/8 push, and the release on the code host"
git push -q origin "$BRANCH" "$TAG" && echo "   ok pushed $BRANCH and $TAG" || echo "   COULD NOT PUSH: the upload is done; push $BRANCH and $TAG by hand"
if [ -n "$REPO" ] && command -v gh >/dev/null; then
  # No packages are attached. The PPA builds the package from the uploaded source, and that
  # build is the only one published: a second build under the same version is a different file.
  gh release create "$TAG" --repo "$REPO" --verify-tag --title "$U" \
     --notes-file "$NOTES" \
    && echo "   ok the release $TAG is created on the code host, with the notes in $NOTES and no packages" \
    || echo "   COULD NOT CREATE the release on the code host. The upload is done; this can be done later."
else echo "   no release on the code host: ${REPO:+gh is not installed}${REPO:-no repository is set}"; fi
echo
echo "RELEASED $N $V. The PPA builds and publishes it later."
if [ -n "$COPY_TO" ]; then
  step "8/8 the copy to $COPY_TO is a separate command"
  echo "   Launchpad copies binary packages only after it has built and published them."
  echo "   Once $PPA has $V published with its binary packages: bash packaging/release.sh copy"
else step "8/8 no copy to another series: COPY_TO is not set"; fi
