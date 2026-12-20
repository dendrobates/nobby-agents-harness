#!/usr/bin/python3
# SPDX-License-Identifier: Apache-2.0
"""packaging/copy-ppa.py: copy a published release to other series of the same Launchpad PPA.

  PPA=ppa:<owner>/<name> COPY_TO="<series> ..." python3 packaging/copy-ppa.py [check|wait]
  VER=<version> ...     another version than the one at the top of the changelog

It calls copyPackage with include_binaries=True, so each series in COPY_TO gets the source and
the binary packages Launchpad built for the upload series: one build, one version. A series
that already has the version is skipped.

  (no mode)  copy now; fail when no series has the version published with its binaries
  wait       poll every 120 s until one has, then copy. Right after an upload the PPA has no
             record of the version until Launchpad has accepted it: wait polls through that too,
             for at most 1800 s
  check      report what would be copied; no login, nothing copied

Reading the PPA is anonymous. The copy needs a Launchpad OAuth token with the access level
"Change Non-Private Data". The first copy prints the URL that authorizes one, and stores it in
~/.config/nobby-agents-harness/launchpad.credentials (mode 0600). It is in no file of this
repository. Requires python3-launchpadlib.
"""
import os
import re
import subprocess
import sys
import time

N = 'nobby-agents-harness'
APP = 'nobby-agents-harness release'
SRC = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
POLL = 120      # seconds between reads of the PPA in wait mode
CONFIRM = 900   # seconds to wait for a requested copy to appear in the target series
ACCEPT = 1800   # seconds, in wait mode, for the PPA to get its first record of the version after an upload


def fail(message):
    print(f'FAIL: {message}')
    sys.exit(1)


mode = sys.argv[1] if len(sys.argv) > 1 else 'copy'
if mode not in ('copy', 'wait', 'check'):
    fail('the mode is check, wait, or nothing')
ppa = re.fullmatch(r'ppa:([a-z0-9.+-]+)/([a-z0-9.+-]+)', os.environ.get('PPA', ''))
if not ppa:
    fail('set PPA=ppa:<owner>/<name>')
targets = os.environ.get('COPY_TO', '').split()
if not targets:
    print('COPY_TO names no series. Nothing to copy.')
    sys.exit(0)
for t in targets:
    if not re.fullmatch(r'[a-z]+', t):
        fail(f'COPY_TO: "{t}" is not a series name')
ver = os.environ.get('VER') or subprocess.run(
    ['dpkg-parsechangelog', '-l', f'{SRC}/packaging/debian/changelog', '-SVersion'],
    capture_output=True, text=True, check=True).stdout.strip()
try:
    from launchpadlib.launchpad import Launchpad
    from lazr.restfulclient.errors import HTTPError
except ImportError:
    fail('python3-launchpadlib is not installed')
reference = f'~{ppa[1]}/ubuntu/{ppa[2]}'
page = f'https://launchpad.net/~{ppa[1]}/+archive/ubuntu/{ppa[2]}/+packages'


def series(publication):
    return publication.distro_series_link.rsplit('/', 1)[1]


def publications(archive):
    """The Pending and Published source publications of the version, one for each series."""
    found = archive.getPublishedSources(source_name=N, version=ver, exact_match=True)
    return [p for p in found if p.status in ('Pending', 'Published')]


def binaries_published(publication):
    if publication.status != 'Published':
        return False
    binaries = list(publication.getPublishedBinaries())
    return bool(binaries) and all(b.status == 'Published' for b in binaries)


try:
    archive = Launchpad.login_anonymously(APP, 'production', version='devel').archives.getByReference(reference=reference)
    if archive is None:
        fail(f'Launchpad has no {ppa[0]}')
    told = said = False
    started = time.monotonic()
    while True:
        pubs = publications(archive)
        origin = next((p for p in pubs if binaries_published(p)), None)
        if origin or mode != 'wait':
            break
        if not pubs:
            # No record yet: Launchpad accepts an upload some minutes after dput has sent it.
            if time.monotonic() - started > ACCEPT:
                fail(f'after {ACCEPT} s {ppa[0]} has no record of {N} {ver}. Launchpad did not accept the upload; it reports a rejected upload by email')
            if not said:
                print(f'waiting for Launchpad to accept the upload of {N} {ver} to {ppa[0]} (Ctrl-C stops; nothing is copied)')
                said = True
        elif not told:
            print(f'waiting for {N} {ver} to be published with its binaries in {ppa[0]} (Ctrl-C stops; nothing is copied)')
            told = True
        time.sleep(POLL)
    if not pubs:
        fail(f'{N} {ver} is not in {ppa[0]}')
    have = {series(p): p.status for p in pubs}
    for name, status in sorted(have.items()):
        print(f'   {name}: {ver} {status}')
    todo = [t for t in targets if t not in have]
    if not todo:
        print(f'Nothing to copy: {ver} is already in {" ".join(targets)}.')
        sys.exit(0)
    if origin is None:
        fail(f'{ver} is not yet published with its binaries in any series. Run this again later, or with "wait".')
    if mode == 'check':
        print(f'CHECK DONE. A copy would go from {series(origin)} to {" ".join(todo)}. Nothing was copied.')
        sys.exit(0)

    config = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'nobby-agents-harness')
    os.makedirs(config, mode=0o700, exist_ok=True)
    credentials = os.path.join(config, 'launchpad.credentials')
    archive = Launchpad.login_with(APP, 'production', version='devel', credentials_file=credentials,
                                   allow_access_levels=['WRITE_PUBLIC']).archives.getByReference(reference=reference)
    os.chmod(credentials, 0o600)
    for t in todo:
        try:
            archive.copyPackage(source_name=N, version=ver, from_archive=archive, to_pocket='Release',
                                to_series=t, include_binaries=True)
        except HTTPError as e:
            fail(f'Launchpad refused the copy to {t}: HTTP {e.response.status} {e.content.decode(errors="replace").strip()}')
        print(f'   requested: {series(origin)} to {t}')
    # copyPackage queues a copy job. The job has run when the target series has the publication.
    deadline = time.monotonic() + CONFIRM
    while True:
        have = {series(p): p.status for p in publications(archive)}
        missing = [t for t in todo if t not in have]
        if not missing:
            break
        if time.monotonic() > deadline:
            fail(f'after {CONFIRM} s Launchpad shows no {ver} in {" ".join(missing)}. A failed copy job is reported on {page}')
        time.sleep(15)
    for t in todo:
        print(f'   {t}: {ver} {have[t]}')
    print(f'COPIED {N} {ver} to {" ".join(todo)}. {page}')
except KeyboardInterrupt:
    print('\nStopped.')
    sys.exit(130)
