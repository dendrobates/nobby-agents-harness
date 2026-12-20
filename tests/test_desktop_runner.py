# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""client.Runner of nobby-desktop (desktop/nobby_desktop/client.py): processes started with
Gio.Subprocess under a GLib main loop, with no display. In place of /usr/bin/nobby each test
runs a shell script it writes in a temporary directory, and the timeout, the limit and the
time before SIGKILL are set to small values. So these test that a process is read, ended and
replaced as the design note says, not what nobby prints and not the window. Skipped where
PyGObject is not installed."""
import json, os, shutil, sys, tempfile, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'desktop'))
from nobby_desktop import client
try:
    from gi.repository import GLib
except Exception: GLib = None

DOC = {'schema': 1, 'nobby': '0.8.5', 'command': 'list', 'generated': '2026-12-20T03:20:02Z', 'status': 'ok', 'agents': {'status': 'ok', 'agents': []}}

@unittest.skipIf(GLib is None, 'PyGObject is not installed')
class Runs(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix='nobby-desktop-test-'); self.addCleanup(shutil.rmtree, self.top, True)
        was = (client.NOBBY, dict(client.TIMEOUT), client.LIMIT, client.KILL)
        def back(): client.NOBBY, client.LIMIT, client.KILL = was[0], was[2], was[3]; client.TIMEOUT.clear(); client.TIMEOUT.update(was[1])
        self.addCleanup(back)
        self.runner, self.got, self.loop = client.Runner(), [], GLib.MainLoop()

    def script(self, name, body):
        path = os.path.join(self.top, name)
        with open(path, 'w') as f: f.write('#!/bin/sh\n' + body + '\n')
        os.chmod(path, 0o755)
        return path

    def request(self, path, command='list', agent=None):
        client.NOBBY = path
        return client.request(command, agent)

    def wait(self, results=1, seconds=10):
        """Run the main loop until that many results were given, or the time is over."""
        end = time.monotonic() + seconds
        def check():
            if len(self.got) >= results or time.monotonic() > end: self.loop.quit(); return False
            return True
        GLib.timeout_add(20, check); self.loop.run()
        return self.got

    def alive(self, mark):
        """Whether a process whose command line has this word is running."""
        for pid in os.listdir('/proc'):
            if not pid.isdigit(): continue
            try:
                with open(f'/proc/{pid}/cmdline', 'rb') as f:
                    if mark.encode() in f.read(): return True
            except OSError: pass
        return False

    def test_the_document_a_process_prints_is_given_to_done_with_its_request(self):
        req = self.request(self.script('prints', f"echo '{json.dumps(DOC)}'"))
        self.runner.run('agents', req, self.got.append)
        r, = self.wait()
        self.assertEqual((r.failure, r.document, r.request.argv), (None, DOC, [client.NOBBY, 'list', '--json']))
        self.assertFalse(self.runner.busy('agents'))

    def test_the_process_is_given_the_argument_vector_and_no_shell_reads_it(self):
        out = os.path.join(self.top, 'argv')
        req = self.request(self.script('writes', f'for a in "$@"; do echo "$a" >> {out}; done; echo \'{json.dumps({**DOC, "command": "telemetry show"})}\''), 'telemetry show', 'mail')
        req = req._replace(argv=req.argv[:3] + ['mail', '--since', '2 days ago; touch ' + os.path.join(self.top, 'made'), '--json'])
        self.runner.run('activity', req, self.got.append); self.wait()
        with open(out) as f: self.assertEqual(f.read().splitlines(), ['telemetry', 'show', 'mail', '--since', '2 days ago; touch ' + os.path.join(self.top, 'made'), '--json'])
        self.assertFalse(os.path.exists(os.path.join(self.top, 'made')))

    def test_an_executable_that_is_not_there_is_the_failure_not_installed(self):
        self.runner.run('agents', self.request(os.path.join(self.top, 'absent')), self.got.append)
        r, = self.wait()
        self.assertEqual(r.failure.code, 'not_installed'); self.assertIn(' is not installed, and nobby-desktop reads agents with the command "nobby list".', r.failure.message)

    def test_a_process_that_does_not_finish_in_time_is_ended_and_the_failure_says_so(self):
        client.TIMEOUT['list'] = 1
        req = self.request(self.script('slow', 'exec sleep 30.0417'))
        t = time.monotonic(); self.runner.run('agents', req, self.got.append)
        r, = self.wait()
        self.assertEqual(r.failure.code, 'timeout'); self.assertLess(time.monotonic() - t, 4); self.assertFalse(self.alive('30.0417'))

    def test_a_process_that_ignores_sigterm_is_killed_after_the_time_given(self):
        client.TIMEOUT['list'], client.KILL = 1, 1
        req = self.request(self.script('deaf', "trap '' TERM; while :; do sleep 0.0519; done"))
        t = time.monotonic(); self.runner.run('agents', req, self.got.append)
        r, = self.wait()
        self.assertEqual(r.failure.code, 'timeout'); self.assertLess(time.monotonic() - t, 5); self.assertGreater(time.monotonic() - t, 1.5)
        self.assertFalse(self.alive(self.script('deaf', '')))

    def test_output_past_the_limit_ends_the_process_and_the_read_fails(self):
        client.LIMIT = 4096
        req = self.request(self.script('much', 'while :; do echo 0123456789012345678901234567890123456789; done'))
        self.runner.run('agents', req, self.got.append)
        r, = self.wait()
        self.assertEqual((r.failure.code, r.document), ('too_large', None))

    def test_a_newer_request_for_a_view_ends_the_one_in_progress_and_only_its_result_is_given(self):
        slow = self.request(self.script('slow', 'exec sleep 30.0623'))
        self.runner.run('agents', slow, self.got.append)
        fast = self.request(self.script('prints', f"echo '{json.dumps(DOC)}'"))
        self.runner.run('agents', fast, self.got.append)
        self.wait(results=2, seconds=3)
        self.assertEqual([(r.failure, r.request.argv[0]) for r in self.got], [(None, fast.argv[0])])
        self.assertFalse(self.alive('30.0623'))

    def test_two_views_each_have_their_own_request_in_progress(self):
        a = self.request(self.script('a', f"sleep 0.3; echo '{json.dumps(DOC)}'"))
        b = self.request(self.script('b', f"echo '{json.dumps(DOC)}'"))
        self.runner.run('agents', a, self.got.append); self.runner.run('permissions', b, self.got.append)
        self.assertEqual(sorted(r.request.argv[0] for r in self.wait(results=2)), sorted([a.argv[0], b.argv[0]]))

    def test_a_process_that_prints_no_document_and_exits_with_a_status_is_the_failure_not_json_with_that_status(self):
        self.runner.run('agents', self.request(self.script('fails', 'echo "Traceback (most recent call last):" >&2; exit 3')), self.got.append)
        r, = self.wait()
        self.assertEqual((r.failure.code, r.failure.message), ('not_json', 'The command "nobby list" did not print one JSON document of nobby (exit status 3).'))

if __name__ == '__main__':
    unittest.main(warnings='ignore')            # PyGObject's own deprecation warnings
