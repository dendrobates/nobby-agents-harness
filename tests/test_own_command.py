#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Tests of a command the harness runs for its own purpose (nobby_harness/own_command.py) and of
libexec/command-from-pipe, which reads that command from a pipe and becomes it
(docs/design/agent-configuration.md, decision 16).

libexec/command-from-pipe is run here for real, as the user who runs the tests. libexec/run-agent is
a script made here that writes down its own arguments and then runs the program it was given, with
the same standard input: no transient unit is started, and no sandbox. So these prove what the pipe
carries, what the helper does with it, and that the command and its input are not among the arguments
of the helper. They do not prove what systemd records of a transient unit, or the environment a
unit gives the command. Run: python3 tests/test_own_command.py
"""
import json, os, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import own_command
PIPE = os.path.join(REPO, 'libexec', 'command-from-pipe')


class FromPipe(unittest.TestCase):
    def given(self, data):
        r = subprocess.run([PIPE], input=data, capture_output=True, timeout=30)
        return r.returncode, r.stdout, r.stderr.decode()

    def test_it_is_executable_and_runs_python_isolated(self):
        self.assertTrue(os.access(PIPE, os.X_OK))
        with open(PIPE) as f: self.assertIn('exec /usr/bin/python3 -I -c', f.read())

    def test_it_becomes_the_command_with_its_arguments_and_the_command_reads_the_rest_as_its_input(self):
        status, out, err = self.given(own_command.framed(['/bin/sh', '-c', 'printf "%s|" "$0" "$@"; cat; exit 7', 'one', 'two words', 'é', '--api-key', 'sk-TOKEN'], 'first line\nsecond\n'))
        self.assertEqual((status, out.decode(), err), (7, 'one|two words|é|--api-key|sk-TOKEN|first line\nsecond\n', ''))

    def test_no_byte_of_the_input_is_lost_or_read_ahead_whatever_its_size(self):
        text = ''.join(f'{i:07d}\n' for i in range(40000))                                   # 320,000 bytes, more than a pipe holds
        status, out, err = self.given(own_command.framed(['/bin/cat'], text))
        self.assertEqual((status, err, out.decode() == text), (0, '', True))
        self.assertEqual(self.given(own_command.framed(['/bin/cat']))[:2], (0, b''), 'no input: the command reads the end of the pipe')

    def test_a_command_found_through_path_and_one_that_cannot_be_started(self):
        self.assertEqual(self.given(own_command.framed(['true']))[0], 0)
        status, out, err = self.given(own_command.framed(['/no/such/program', 'x']))
        self.assertEqual((status, out, err), (127, b'', 'nobby: /no/such/program: No such file or directory\n'))

    def test_what_is_not_the_form_is_exit_125_and_nothing_is_run(self):
        made = os.path.join(tempfile.mkdtemp(), 'made')
        body = json.dumps(['/usr/bin/touch', made]).encode()
        for data in (b'', b'x\n' + body, b'12', b'9999999999\n' + body, str(len(body) + 5).encode() + b'\n' + body, b'2\n[]', b'4\n"ab"', b'3\n[1]', b'4\n[""]',
                     b'7\nnot json', str(len(body)).encode() + b' \n' + body, b'-1\n' + body):
            status, out, err = self.given(data)
            self.assertEqual((status, out), (125, b''), data); self.assertTrue(err.startswith('nobby: the command to run '), err)
        self.assertFalse(os.path.exists(made))
        self.assertEqual(self.given(str(len(body)).encode() + b'\n' + body)[0], 0); self.assertTrue(os.path.exists(made))     # the same words in the form: run


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.argv = os.path.join(self.tmp.name, 'argv')
        self.helper = os.path.join(self.tmp.name, 'run-agent')
        # In place of libexec/run-agent --max-seconds N AGENT -- PROGRAM: its arguments are written down, and PROGRAM is run with the same input.
        with open(self.helper, 'w') as f: f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.argv}"\nshift 4\nexec "$@"\n')
        os.chmod(self.helper, 0o755)
        for name, value in (('RUN_AGENT', self.helper), ('FROM_PIPE', PIPE)):
            self.addCleanup(setattr, own_command, name, getattr(own_command, name)); setattr(own_command, name, value)

    def test_the_packaged_paths(self):
        self.doCleanups()
        self.assertEqual((own_command.RUN_AGENT, own_command.FROM_PIPE), ('/usr/libexec/nobby-agents-harness/run-agent', '/usr/libexec/nobby-agents-harness/command-from-pipe'))
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.install')) as f:
            self.assertIn('libexec/command-from-pipe usr/libexec/nobby-agents-harness/\n', f.read())

    def test_the_command_and_its_input_reach_the_program_and_neither_is_an_argument_of_the_helper(self):
        status, said = own_command.run('mail', ['/bin/sh', '-c', 'echo "got $1"; cat; echo to-stderr >&2; exit 3', 'sh', 'sk-ant-SECRET-TOKEN'], 'input-SECRET\n')
        self.assertEqual((status, said), (3, 'got sk-ant-SECRET-TOKEN\ninput-SECRET\nto-stderr\n'))
        with open(self.argv) as f: argv = f.read()
        self.assertEqual(argv, f'--max-seconds\n300\nmail\n--\n{PIPE}\n', 'the helper is given the bound, the agent and command-from-pipe, and nothing else')
        self.assertNotIn('SECRET', argv)

    def test_the_form_of_what_the_pipe_carries(self):
        self.assertEqual(own_command.framed(['a', 'b c'], 'in'), b'12\n["a", "b c"]in')
        self.assertEqual(own_command.framed(['é']), b'10\n["\\u00e9"]')
        self.assertEqual(own_command.framed([1, 'x'], None), b'10\n["1", "x"]')

    def test_a_helper_that_is_not_there_and_a_command_that_does_not_end_are_status_1_with_the_reason(self):
        own_command.RUN_AGENT = os.path.join(self.tmp.name, 'absent')
        self.assertEqual(own_command.run('mail', ['/bin/true']), (1, f'{own_command.RUN_AGENT} could not be run (No such file or directory)'))
        own_command.RUN_AGENT = self.helper
        self.bound(1, 1)
        self.assertEqual(own_command.run('mail', ['/bin/sleep', '30']),
                         (1, 'the command did not end within 2 seconds, and its transient unit may still be there: systemctl list-units "agent-mail.cmd-*"'))

    def bound(self, seconds, grace):
        for name, value in (('MAX', seconds), ('GRACE', grace)):
            self.addCleanup(setattr, own_command, name, getattr(own_command, name)); setattr(own_command, name, value)

    def test_the_bound_is_300_seconds_and_this_process_waits_longer_than_systemd_takes_to_kill_the_unit(self):
        self.assertEqual(own_command.MAX, 300); self.assertGreater(own_command.GRACE, 10)       # TimeoutStopSec=10 in libexec/run-agent
        with open(os.path.join(REPO, 'libexec', 'run-agent')) as f: self.assertIn('props+=(-p "RuntimeMaxSec=$max" -p TimeoutStopSec=10)', f.read())

    def test_a_command_that_failed_at_or_after_the_bound_is_said_to_have_been_stopped_by_systemd(self):
        self.bound(1, 20)
        said = 'the command did not end within 1 seconds, and systemd stopped its unit (RuntimeMaxSec=1)'
        self.assertEqual(own_command.run('mail', ['/bin/sh', '-c', 'sleep 1.3; exit 143']), (143, said))
        self.assertEqual(own_command.run('mail', ['/bin/sh', '-c', 'echo partly; sleep 1.3; exit 1']), (1, 'partly\n' + said))
        self.assertEqual(own_command.run('mail', ['/bin/sh', '-c', 'printf no-newline; sleep 1.3; exit 1']), (1, 'no-newline\n' + said))
        with open(self.argv) as f: self.assertEqual(f.read().split('\n')[:2], ['--max-seconds', '1'])

    def test_a_command_that_failed_before_the_bound_or_succeeded_after_it_has_no_such_sentence(self):
        self.bound(1, 20)
        self.assertEqual(own_command.run('mail', ['/bin/sh', '-c', 'echo no; exit 4']), (4, 'no\n'))
        self.assertEqual(own_command.run('mail', ['/bin/sh', '-c', 'sleep 1.3; echo done']), (0, 'done\n'))

    def test_output_that_is_not_utf_8_is_returned_and_the_status_of_the_helper_is_passed_on(self):
        status, said = own_command.run('mail', ['/bin/sh', '-c', 'printf "a\\377b"'])
        self.assertEqual((status, said), (0, 'a\ufffdb'))
        with open(self.helper, 'w') as f: f.write('#!/bin/sh\necho "nobby run: no unit agent-mail.service" >&2\nexit 2\n')
        self.assertEqual(own_command.run('mail', ['/bin/true']), (2, 'nobby run: no unit agent-mail.service\n'))


if __name__ == '__main__':
    unittest.main()
