# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""packaging/copy-ppa.py with a module in place of launchpadlib. The script is run as a process; PYTHONPATH names a
directory with launchpadlib/launchpad.py and lazr/restfulclient/errors.py written by this test. That module answers
getPublishedSources from a list of states, one for each read of the PPA, and replaces time.sleep and time.monotonic
so that a sleep takes no time and advances the clock by its seconds. So these test what the script does with each
state of the PPA over time. Not tested: Launchpad, launchpadlib, a login, and copyPackage."""
import json, os, subprocess, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, 'packaging', 'copy-ppa.py')

FAKE = r"""
import json, os, time
clock = [1000.0]
slept = []
def sleep(seconds): slept.append(seconds); clock[0] += seconds
time.sleep, time.monotonic = sleep, lambda: clock[0]
STATES = json.load(open(os.environ['FAKE_PPA_STATES']))      # one list of [series, status, binaries] for each read; the last repeats

class Binary:
    def __init__(self, status): self.status = status
class Publication:
    def __init__(self, series, status, binaries):
        self.distro_series_link, self.status, self.binaries = 'https://api.example/ubuntu/' + series, status, binaries
    def getPublishedBinaries(self): return [Binary(b) for b in self.binaries]
class Archive:
    reads = 0
    def getPublishedSources(self, source_name, version, exact_match):
        state = STATES[min(Archive.reads, len(STATES) - 1)]; Archive.reads += 1
        with open(os.environ['FAKE_PPA_LOG'], 'w') as f: json.dump({'reads': Archive.reads, 'slept': slept}, f)
        return [Publication(*p) for p in state]
class Archives:
    def getByReference(self, reference): return Archive()
class Launchpad:
    archives = Archives()
    @classmethod
    def login_anonymously(cls, *a, **k): return cls()
"""

class CopyPpa(unittest.TestCase):
    def run_script(self, mode, states, targets='stonking'):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'launchpadlib')); os.makedirs(os.path.join(d, 'lazr', 'restfulclient'))
            for package in ('launchpadlib', 'lazr', os.path.join('lazr', 'restfulclient')): open(os.path.join(d, package, '__init__.py'), 'w').close()
            with open(os.path.join(d, 'launchpadlib', 'launchpad.py'), 'w') as f: f.write(FAKE)
            with open(os.path.join(d, 'lazr', 'restfulclient', 'errors.py'), 'w') as f: f.write('class HTTPError(Exception): pass\n')
            with open(os.path.join(d, 'states.json'), 'w') as f: json.dump(states, f)
            env = {'PATH': os.environ['PATH'], 'PYTHONPATH': d, 'PPA': 'ppa:owner/name', 'COPY_TO': targets, 'VER': '1.2.3-0ppa1', 'HOME': d,
                   'FAKE_PPA_STATES': os.path.join(d, 'states.json'), 'FAKE_PPA_LOG': os.path.join(d, 'log.json')}
            ran = subprocess.run([sys.executable, SCRIPT] + ([mode] if mode else []), capture_output=True, text=True, env=env, timeout=60)
            with open(os.path.join(d, 'log.json')) as f: log = json.load(f)
        return ran.returncode, ran.stdout, log

    PENDING, BUILT = [['resolute', 'Pending', []]], [['resolute', 'Published', ['Published', 'Published', 'Published']]]

    def test_wait_polls_while_the_ppa_has_no_record_of_the_version_then_while_it_is_pending(self):
        both = self.BUILT + [['stonking', 'Published', ['Published']]]
        status, out, log = self.run_script('wait', [[], [], self.PENDING, self.PENDING, both])
        self.assertEqual((status, log['reads'], log['slept']), (0, 5, [120, 120, 120, 120]), out)
        lines = out.splitlines()
        self.assertEqual(lines[0], 'waiting for Launchpad to accept the upload of nobby-agents-harness 1.2.3-0ppa1 to ppa:owner/name (Ctrl-C stops; nothing is copied)')
        self.assertEqual(lines[1], 'waiting for nobby-agents-harness 1.2.3-0ppa1 to be published with its binaries in ppa:owner/name (Ctrl-C stops; nothing is copied)')
        self.assertEqual(lines[2:], ['   resolute: 1.2.3-0ppa1 Published', '   stonking: 1.2.3-0ppa1 Published', 'Nothing to copy: 1.2.3-0ppa1 is already in stonking.'])

    def test_wait_fails_when_the_ppa_has_no_record_after_1800_seconds(self):
        status, out, log = self.run_script('wait', [[]])
        self.assertEqual(status, 1, out)
        self.assertEqual(sum(log['slept']), 1920)                    # the read after 1800 s is the last
        self.assertIn('FAIL: after 1800 s ppa:owner/name has no record of nobby-agents-harness 1.2.3-0ppa1. Launchpad did not accept the upload', out)

    def test_wait_does_not_stop_at_1800_seconds_once_the_version_is_pending(self):
        states = [[]] * 3 + [self.PENDING] * 20 + [self.BUILT + [['stonking', 'Published', ['Published']]]]
        status, out, log = self.run_script('wait', states)
        self.assertEqual((status, sum(log['slept'])), (0, 23 * 120), out)

    def test_wait_keeps_polling_while_a_binary_package_of_the_build_is_not_published(self):
        partly = [['resolute', 'Published', ['Published', 'Pending', 'Published']]]
        status, out, log = self.run_script('wait', [partly, partly, self.BUILT + [['stonking', 'Published', ['Published']]]])
        self.assertEqual((status, log['slept']), (0, [120, 120]), out)

    def test_without_wait_a_version_the_ppa_has_no_record_of_fails_at_once(self):
        for mode in ('', 'check'):
            status, out, log = self.run_script(mode, [[]])
            self.assertEqual((status, log['reads'], log['slept']), (1, 1, []), out)
            self.assertEqual(out.strip(), 'FAIL: nobby-agents-harness 1.2.3-0ppa1 is not in ppa:owner/name')

    def test_without_wait_a_pending_version_fails_at_once_and_names_wait(self):
        status, out, log = self.run_script('', [self.PENDING])
        self.assertEqual((status, log['slept']), (1, []), out)
        self.assertIn('is not yet published with its binaries in any series. Run this again later, or with "wait".', out)

    def test_check_reports_the_copy_and_copies_nothing(self):
        status, out, log = self.run_script('check', [self.BUILT])
        self.assertEqual(status, 0, out)
        self.assertIn('CHECK DONE. A copy would go from resolute to stonking. Nothing was copied.', out)

if __name__ == '__main__': unittest.main()
