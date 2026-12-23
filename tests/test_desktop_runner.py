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

RESULT = {'schema': 1, 'nobby': '0.8.6', 'command': 'adopt', 'generated': '2026-12-21T03:20:02Z', 'status': 'ok',
          'result': {'status': 'ok', 'exit_status': 0, 'steps': [{'step': 'write_unit', 'status': 'done', 'message': None}], 'output': []}}

@unittest.skipIf(GLib is None, 'PyGObject is not installed')
class Applies(Runs):
    """A privileged request. In place of /usr/bin/pkexec a script runs the rest of its arguments, or
    exits as pkexec does; in place of /usr/bin/nobby a script prints a document."""
    def setUp(self):
        super().setUp()
        was = client.PKEXEC, client.GRACE
        def back(): client.PKEXEC, client.GRACE = was
        self.addCleanup(back)
        client.PKEXEC = self.script('pkexec', '[ "$1" = --disable-internal-agent ] || exit 99; shift; exec "$@"')     # as pkexec: its option, then the program

    def write(self, body, pkexec=None):
        client.NOBBY = self.script('nobby', body)
        if pkexec is not None: client.PKEXEC = self.script('pkexec', pkexec)
        return client.adopt('bot', ['/usr/bin/true'], {}, 'c' * 64)

    def test_the_result_document_and_what_was_printed_on_standard_error_are_given_to_done(self):
        req = self.write(f"echo 'from the agent' >&2; echo '{json.dumps(RESULT)}'")
        self.assertTrue(self.runner.apply(req, self.got.append))
        r, = self.wait()
        self.assertEqual((r.failure, r.document, r.stderr), (None, RESULT, 'from the agent\n'))
        self.assertEqual(r.request.argv[:5], [client.PKEXEC, '--disable-internal-agent', client.NOBBY, 'adopt', 'bot'])
        self.assertIsNone(self.runner.applying)

    def test_one_runs_at_a_time_and_neither_a_timeout_nor_cancel_ends_it(self):
        client.TIMEOUT['adopt'] = 1
        req = self.write(f"sleep 2; echo '{json.dumps(RESULT)}'")
        self.assertTrue(self.runner.apply(req, self.got.append))
        self.assertFalse(self.runner.apply(req, self.got.append))                 # the second is not started
        self.runner.cancel('adopt')
        r, = self.wait()
        self.assertEqual((r.failure, r.document), (None, RESULT)); self.assertEqual(len(self.got), 1)
        self.assertTrue(self.runner.apply(self.write(f"echo '{json.dumps(RESULT)}'"), self.got.append))      # after it, the next starts
        self.assertEqual(len(self.wait(results=2)), 2)

    def test_run_refuses_a_privileged_request_and_apply_one_that_is_not(self):
        self.assertRaises(ValueError, self.runner.run, 'adopt', self.write('true'), self.got.append)
        self.assertRaises(ValueError, self.runner.apply, client.adopt('bot', ['/usr/bin/true']), self.got.append)

    def test_the_exit_statuses_of_pkexec_with_no_document_are_the_two_failures(self):
        for status, code in ((126, 'not_authorized'), (127, 'no_authorization')):
            self.got.clear()
            self.runner.apply(self.write('true', f'echo "Error executing command as another user" >&2; exit {status}'), self.got.append)
            r, = self.wait()
            self.assertEqual((r.failure.code, r.document), (code, None)); self.assertIn('Error executing', r.stderr)

    def test_pkexec_that_is_not_installed_is_the_failure_not_installed_and_nothing_is_started(self):
        req = self.write('true')
        os.unlink(client.PKEXEC)
        self.runner.apply(req, self.got.append)
        r, = self.wait()
        self.assertEqual(r.failure.code, 'not_installed'); self.assertIsNone(self.runner.applying)

    def test_systemctl_runs_without_pkexec_and_its_failure_has_the_first_line_it_printed(self):
        was = client.SYSTEMCTL; self.addCleanup(setattr, client, 'SYSTEMCTL', was)
        client.SYSTEMCTL = self.script('systemctl', 'echo "$@" > "$0.args"; echo "Failed to start: Access denied" >&2; echo "See the logs" >&2; exit 4')
        req = client.systemctl('enable', 'agent-bot.timer')
        self.assertTrue(self.runner.apply(req, self.got.append))
        r, = self.wait()
        self.assertEqual(open(client.SYSTEMCTL + '.args').read(), 'enable --now agent-bot.timer\n')
        self.assertEqual(r.failure.code, 'failed'); self.assertTrue(r.failure.message.endswith('(exit status 4). Failed to start: Access denied'))
        client.SYSTEMCTL = self.script('systemctl', 'exit 0')
        self.runner.apply(client.systemctl('start', 'agent-bot.service'), self.got.append)
        self.assertEqual([(r.failure, r.status) for r in self.wait(results=2)][-1], (None, 0))

    def test_nobby_run_gives_its_exit_status_and_output_and_more_output_than_the_limit_does_not_stop_it(self):
        client.NOBBY = self.script('nobby', "head -c 300000 /dev/zero | tr '\\0' a; echo; echo 'status 3, 0.1 seconds'; exit 3")
        client.LIMIT = 65536
        self.runner.apply(client.run_once('bot'), self.got.append)
        r, = self.wait()
        self.assertEqual((r.failure, r.status), (None, 3)); self.assertTrue(r.output.endswith('status 3, 0.1 seconds\n')); self.assertLessEqual(len(r.output), 65536)

    def test_only_the_last_bytes_of_standard_error_are_kept(self):
        req = self.write(f"head -c 200000 /dev/zero | tr '\\0' a >&2; echo the-end >&2; echo '{json.dumps(RESULT)}'")
        self.runner.apply(req, self.got.append)
        r, = self.wait()
        self.assertEqual(r.document, RESULT); self.assertEqual(len(r.stderr), client.ERR); self.assertTrue(r.stderr.endswith('the-end\n'))

    def test_a_process_it_started_that_keeps_the_pipes_open_does_not_keep_the_result_back(self):
        client.GRACE = 1
        req = self.write(f"sleep 30 & echo '{json.dumps(RESULT)}'")               # the sleep inherits both pipes
        started = time.monotonic()
        self.runner.apply(req, self.got.append)
        r, = self.wait()
        self.assertEqual(r.document, RESULT); self.assertLess(time.monotonic() - started, 8)


if __name__ == '__main__':
    unittest.main(warnings='ignore')            # PyGObject's own deprecation warnings
