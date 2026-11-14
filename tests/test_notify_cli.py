#!/usr/bin/env python3
"""Tests of notify.sh and its command line (nobby_harness/notify_cli.py).

The first group calls the command line in this process. The second runs libexec/notify.sh itself,
the way an agent does. Nothing leaves this machine. Run: python3 tests/test_notify_cli.py
"""
import io, os, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_notify import Base, Server, SECRET
from nobby_harness import notify_cli

GOOD = f'[routes]\ndefault = one\n5 = one two\n[one]\nto = {SECRET}\nnote = visible\n[two]\nto = b\n'

class Cli(Base):
    def run_cli(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        return notify_cli.main(list(argv), out=self.out, err=self.err)

class Send(Cli):
    def test_title_message_priority(self):
        self.settings(GOOD)
        self.assertEqual(self.run_cli('T', 'M', '5'), 0)
        self.assertEqual(sorted(d[:4] for d in self.delivered()), [['one', 'T', 'M', 5], ['two', 'T', 'M', 5]])

    def test_priority_defaults_to_3_and_an_empty_one_means_3(self):
        self.settings(GOOD)
        self.assertEqual((self.run_cli('T', 'M'), self.run_cli('T', 'M', '')), (0, 0))
        self.assertEqual([d[3] for d in self.delivered()], [3, 3]); self.assertEqual(self.err.getvalue(), '')

    def test_message_may_be_left_out(self):
        self.settings(GOOD)
        self.assertEqual(self.run_cli('T'), 0); self.assertEqual(self.delivered()[0][2], '')

    def test_a_failed_channel_is_exit_1_with_the_reason_on_standard_error(self):
        self.settings('[routes]\ndefault = fails one\n[fails]\n[one]\nto = a\n')
        self.assertEqual(self.run_cli('T', 'M'), 1)
        self.assertEqual(self.err.getvalue(), 'notify: fails: "T": the service said no\n'); self.assertEqual(self.out.getvalue(), '')

    def test_usage(self):
        for argv in ((), ('--help',), ('a', 'b', '3', 'extra'), ('--check', 'x'), ('--test', '9'), ('--test', '3', 'x')):
            self.assertEqual(self.run_cli(*argv), 2, argv); self.assertIn('notify.sh --check', self.err.getvalue())
        self.assertEqual(self.delivered(), [])

class Check(Cli):
    def test_good_settings_are_shown_with_secrets_masked(self):
        self.settings(GOOD)
        self.assertEqual(self.run_cli('--check'), 0)
        self.assertEqual(self.out.getvalue(), 'settings: notify\n[routes]\n  default = one\n  5 = one two\n'
                         '[one]\n  to = ***\n  note = visible\n[two]\n  to = ***\nnothing wrong found\n')
        self.assertEqual(self.delivered(), [])

    def test_every_problem_is_listed_not_only_the_first(self):
        self.settings(f'[routes]\ndefault = one gone\n[one]\nnote = n\nbad = {SECRET}\n[absent]\nkey = {SECRET}\n')
        self.assertEqual(self.run_cli('--check'), 1)
        out = self.out.getvalue()
        for says in ('WRONG: notify [routes]: "default" names gone, which has no [gone] section',
                     'WRONG: notify [one]: "bad" is not a setting here',
                     'WRONG: notify [absent]: no channel file by that name is installed',
                     '3 thing(s) wrong'):
            self.assertIn(says, out)
        self.assertNotIn('hunter2', out)

    def test_a_route_key_that_is_not_a_priority(self):
        self.settings('[routes]\nurgent = one\n[one]\nto = a\n')
        self.assertEqual(self.run_cli('--check'), 1); self.assertIn('WRONG: notify [routes]: "urgent" is not a priority', self.out.getvalue())

    def test_no_routes_section(self):
        self.settings('[one]\nto = a\n')
        self.assertEqual(self.run_cli('--check'), 1); self.assertIn('WRONG: notify: no [routes] section', self.out.getvalue())

    def test_a_file_that_cannot_be_parsed(self):
        self.settings(f'[routes]\n{SECRET}\n')
        self.assertEqual(self.run_cli('--check'), 1)
        self.assertEqual(self.out.getvalue(), 'WRONG: private item "notify", line 2: not a "key = value" line\n')

    def test_no_settings(self):
        self.assertEqual(self.run_cli('--check'), 1); self.assertIn('WRONG: no settings named "notify"', self.out.getvalue())

    def test_the_older_ntfy_url_item_is_shown_as_what_it_is(self):
        self.put(self.cred, 'ntfy-url', SECRET)
        self.assertEqual(self.run_cli('--check'), 0)
        self.assertEqual(self.out.getvalue(), 'settings: private item "ntfy-url"\n[routes]\n  default = ntfy\n[ntfy]\n  url = ***\nnothing wrong found\n')

class Test(Cli):
    def test_every_configured_channel_gets_a_labeled_message_even_one_on_no_route(self):
        self.settings('[routes]\ndefault = one\n[one]\nto = a\n[two]\nto = b\n')
        self.assertEqual(self.run_cli('--test'), 0)
        self.assertEqual(self.out.getvalue(), 'one: accepted\ntwo: accepted\n')
        self.assertEqual([(d[0], d[1], d[3]) for d in self.delivered()], [('one', 'Test of the one channel', 3), ('two', 'Test of the two channel', 3)])

    def test_at_a_chosen_priority(self):
        self.settings(GOOD)
        self.run_cli('--test', '5'); self.assertEqual([d[3] for d in self.delivered()], [5, 5])

    def test_each_channels_result_and_exit_1_when_one_failed(self):
        self.settings('[routes]\ndefault = one\n[fails]\n[one]\nto = a\n')
        self.assertEqual(self.run_cli('--test'), 1)
        self.assertEqual(self.out.getvalue(), 'fails: FAILED: the service said no\none: accepted\n')

    def test_switched_off_is_said_and_is_not_a_pass(self):
        self.settings(GOOD); os.environ['NOBBY_NOTIFY'] = 'off'
        self.assertEqual(self.run_cli('--test'), 1); self.assertIn('switched off', self.out.getvalue()); self.assertEqual(self.delivered(), [])

    def test_no_channel_configured(self):
        self.settings('[routes]\n')
        self.assertEqual(self.run_cli('--test'), 1); self.assertIn('no channel is configured', self.out.getvalue())

class Script(Base):
    """libexec/notify.sh itself, started the way an agent starts it."""
    SH = os.path.join(HERE, '..', 'libexec', 'notify.sh')

    def sh(self, *argv, cwd=None):
        env = {**os.environ, 'PYTHONPATH': os.path.join(HERE, '..'), 'NOBBY_HARNESS_CHANNELS': self.added, 'NOBBY_AGENTS_ETC': os.path.join(self.tmp.name, 'etc')}
        return subprocess.run([self.SH, *argv], env=env, cwd=cwd, capture_output=True, text=True, timeout=30)

    def test_it_is_executable(self):
        self.assertTrue(os.access(self.SH, os.X_OK))

    def test_send_through_the_script(self):
        self.settings(GOOD)
        r = self.sh('Disk full', '87% used', '4')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
        self.assertEqual(self.delivered()[0][:4], ['one', 'Disk full', '87% used', 4])

    def test_the_older_ntfy_url_item_through_the_script(self):
        s = Server(); self.addCleanup(s.close)
        self.put(self.cred, 'ntfy-url', s.url + '\n')
        r = self.sh('T', 'line one\nline two', '5')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual((s.got[0]['body'], s.got[0]['headers']['Title'], s.got[0]['headers']['Priority']), (b'line one\nline two', 'T', '5'))

    def test_failure_is_exit_1_and_one_line_on_standard_error(self):
        self.settings('[routes]\ndefault = fails\n[fails]\n')
        r = self.sh('T', 'M')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, '', 'notify: fails: "T": the service said no\n'))

    def test_check_and_usage_through_the_script(self):
        self.settings(GOOD)
        r = self.sh('--check'); self.assertEqual(r.returncode, 0); self.assertIn('nothing wrong found', r.stdout); self.assertNotIn('hunter2', r.stdout)
        self.assertEqual(self.sh().returncode, 2)

    def test_a_file_in_the_agents_folder_cannot_stand_in_for_pythons_own(self):
        folder = os.path.join(self.tmp.name, 'agent'); os.mkdir(folder)
        for name in ('email.py', 'json.py', 'threading.py', 'nobby_harness.py'):
            self.put(folder, name, 'raise SystemExit("the wrong module was imported")\n')
        self.settings(GOOD)
        r = self.sh('T', 'M', cwd=folder)
        self.assertEqual((r.returncode, r.stderr), (0, ''))

if __name__ == '__main__':
    unittest.main()
