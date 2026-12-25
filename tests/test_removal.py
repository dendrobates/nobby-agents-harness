#!/usr/bin/env python3
"""Tests of what nobby check reports about names that have no agent (nobby_harness/removal.py, check()).

The owner's two files, the approvals directory and the code directories are in a temporary directory.
StopServing tests stop_serving() with a state and a clock the test gives; no unit is asked or restarted. The
other functions of the module are tested through nobby remove, nobby new and nobby adopt in
tests/test_agent_cli.py. Nothing leaves the machine. Run: python3 tests/test_removal.py
"""
import io, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from nobby_harness import paths, removal, service, service_cli

class Check(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix='nobby-removal-test-'); self.addCleanup(shutil.rmtree, self.top)
        self.etc, self.approvals, self.code = (os.path.join(self.top, d) for d in ('etc', 'approvals', 'code'))
        for d in (self.etc, self.approvals, self.code): os.makedirs(d)
        for name, value in (('ETC', self.etc), ('APPROVALS', self.approvals)):
            self.addCleanup(setattr, paths, name, getattr(paths, name)); setattr(paths, name, value)

    def put(self, name, text):
        with open(os.path.join(self.etc, name), 'w') as f: f.write(text)
    def lines(self, agents=('mail', 'news'), group=None):
        out = io.StringIO()
        self.assertEqual(removal.check(out, agents, self.code, group), 0)             # a note never counts in the exit status
        return out.getvalue().splitlines()

    def test_with_nothing_left_and_no_file_there_is_one_ok_line(self):
        self.assertEqual(self.lines(), ["ok     no shared service, rule of [standing] or approval record names an agent that is not there, and no agent's code is readable by other users"])
        self.put('services.conf', '[index]\nagents = mail news\n'); self.put('approvals.conf', '[standing]\nmail.send = approve\n')
        os.makedirs(os.path.join(self.approvals, 'mail', 'decisions')); os.makedirs(os.path.join(self.code, 'mail'), mode=0o750); os.chmod(os.path.join(self.code, 'mail'), 0o750)
        self.assertEqual([l[:6] for l in self.lines()], ['ok    '])

    def test_a_name_of_services_conf_a_line_of_standing_and_an_approvals_directory_with_no_agent_are_a_note_each_with_the_command(self):
        self.put('services.conf', '[index]\nagents = mail gone news\n[calendar]\nagents = gone\n')
        self.put('approvals.conf', '[effects]\nsend = ask\n[standing]\nmail.send = approve\ngone.send = approve\nlost.read = deny\n')
        for n in ('mail', 'gone'): os.makedirs(os.path.join(self.approvals, n, 'decisions'))
        with open(os.path.join(self.approvals, 'a-file'), 'w'): pass                  # not a directory: no agent's records
        lines = self.lines()
        self.assertEqual(len(lines), 5); self.assertTrue(all(l.startswith('note   ') for l in lines), lines)
        text = '\n'.join(lines)
        for found in (f'[calendar] of {self.etc}/services.conf names "gone"', f'[index] of {self.etc}/services.conf names "gone"',
                      f'the line gone.send of [standing] in {self.etc}/approvals.conf is a rule for "gone"', 'the line lost.read of [standing]',
                      f'{self.approvals}/gone has the approval requests and decisions of "gone"'):
            self.assertIn(found, text)
        self.assertEqual((text.count('sudo nobby remove gone'), text.count('sudo nobby remove lost'), text.count('"mail"'), text.count('news')), (4, 1, 0, 0))

    def test_the_code_of_an_agent_that_other_users_read_is_a_note_with_the_two_commands_when_the_group_is_known(self):
        for n, mode in (('mail', 0o755), ('news', 0o750), ('stray', 0o755)):
            os.makedirs(os.path.join(self.code, n)); os.chmod(os.path.join(self.code, n), mode)
        lines = self.lines(group=lambda agent: f'_nobby-agent-{agent}')
        self.assertEqual(len(lines), 1)                                                # news is closed to other users; stray has no agent unit
        self.assertIn(f'{self.code}/mail, the code of the agent "mail", has mode 0755', lines[0])
        self.assertIn(f'sudo chgrp -R _nobby-agent-mail {self.code}/mail && sudo chmod -R o= {self.code}/mail', lines[0])
        self.assertNotIn('sudo', self.lines()[0])                                      # the group is not known: no command is given

    def test_a_file_that_does_not_parse_is_left_to_the_check_of_its_feature_and_one_this_user_cannot_read_is_stated(self):
        self.put('services.conf', 'not a line of the format\n'); self.put('approvals.conf', '[standing]\ngone.send = approve\n')
        lines = self.lines()
        self.assertEqual(len(lines), 1); self.assertIn('gone.send', lines[0])
        kept = removal._text; self.addCleanup(setattr, removal, '_text', kept)
        def closed(path): raise PermissionError(13, 'Permission denied', path)
        removal._text = closed
        lines = self.lines()
        self.assertEqual(len(lines), 2); self.assertTrue(all('is not readable by this user' in l and 'sudo nobby check' in l for l in lines), lines)

class StopServing(unittest.TestCase):
    """The agent's socket at a shared service, by the unit's ActiveState before the restart and after it."""
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix='nobby-removal-test-'); self.addCleanup(shutil.rmtree, self.top)
        os.environ['NOBBY_HARNESS_SERVICES_RUN'] = self.top; self.addCleanup(os.environ.pop, 'NOBBY_HARNESS_SERVICES_RUN', None)
        self.unit, self.path = service_cli.unit('index'), paths.service('run', 'index', 'mail')
        os.makedirs(self.path)
        with open(os.path.join(self.path, service.SOCKET), 'w'): pass
        self.now, self.asked, self.states, self.on_restart = 0.0, [], [], lambda: None

    def stop(self, *states, wait=2):
        """states: what systemd answers, one for each question; the last is repeated."""
        self.states = list(states)
        def state(unit):
            self.asked.append(('state', unit))
            return self.states.pop(0) if len(self.states) > 1 else self.states[0]
        def systemctl(*argv): self.asked.append(argv); self.on_restart()
        def sleep(seconds): self.now += seconds
        return removal.stop_serving('mail', ['index'], state, systemctl, wait=wait, sleep=sleep, clock=lambda: self.now)

    def served(self): return os.path.lexists(self.path)
    def restarts(self): return [a for a in self.asked if a[0] == 'try-restart']

    def test_active_is_restarted_and_the_path_awaited(self):
        self.on_restart = lambda: shutil.rmtree(self.path)
        self.assertEqual(self.stop('active'), ([self.unit], [], [], []))
        self.assertEqual((self.restarts(), self.served()), ([('try-restart', self.unit)], False))

    def test_inactive_and_failed_have_no_process_so_the_socket_and_the_directory_are_removed_here(self):
        for now in ('inactive', 'failed'):
            os.makedirs(self.path, exist_ok=True)
            self.assertEqual(self.stop(now), ([], [], [], []), now)
            self.assertEqual((self.restarts(), self.served()), ([], False), now)

    def test_any_other_state_and_no_answer_remove_nothing_restart_nothing_and_are_returned(self):
        for now in ('activating', 'deactivating', 'reloading', 'maintenance', 'refreshing', '', None):
            self.now = 0.0
            self.assertEqual(self.stop(now), ([], [], [], [(self.unit, now, self.path)]), now)
            self.assertEqual((self.restarts(), self.served(), os.path.exists(os.path.join(self.path, service.SOCKET))), ([], True, True), now)
            self.assertGreaterEqual(self.now, 2, 'the state was awaited for the whole wait')

    def test_a_state_that_settles_within_the_wait_is_acted_on(self):
        self.on_restart = lambda: shutil.rmtree(self.path)
        self.assertEqual(self.stop('activating', 'activating', 'active'), ([self.unit], [], [], []))      # it finished starting: restarted
        self.assertFalse(self.served())
        os.makedirs(self.path); self.now = 0.0
        self.assertEqual(self.stop('deactivating', None, 'inactive'), ([], [], [], []))                    # it finished stopping: removed here
        self.assertEqual((self.restarts()[1:], self.served()), ([], False))

    def test_after_the_restart_a_unit_that_is_inactive_or_failed_is_stated_and_its_socket_removed(self):
        for after in ('inactive', 'failed'):
            os.makedirs(self.path, exist_ok=True)
            self.assertEqual(self.stop('active', after), ([self.unit], [self.unit], [], []), after)
            self.assertFalse(self.served())

    def test_after_the_restart_a_unit_still_starting_is_not_taken_for_one_that_stopped(self):
        for after in ('activating', 'deactivating', None):
            self.now = 0.0
            self.assertEqual(self.stop('active', after), ([self.unit], [], [], [(self.unit, after, self.path)]), after)
            self.assertTrue(os.path.exists(os.path.join(self.path, service.SOCKET)), after)

    def test_after_the_restart_an_active_unit_that_still_has_the_path_is_left(self):
        self.assertEqual(self.stop('active'), ([self.unit], [], [self.path], []))
        self.assertTrue(self.served())

    def test_a_service_with_no_directory_of_the_agent_is_not_asked(self):
        shutil.rmtree(self.path)
        self.assertEqual((self.stop('activating'), self.asked), (([], [], [], []), []))

    def test_the_sentence_names_the_unit_its_state_and_the_path(self):
        self.assertEqual(removal.not_settled([('a.service', 'activating', '/run/x'), ('b.service', None, '/run/y')]),
                         'a.service is activating, so it is not known whether a process of it serves the agent. Its socket there was not removed: /run/x. '
                         'b.service is in a state systemd did not report, so it is not known whether a process of it serves the agent. Its socket there was not removed: /run/y.')

if __name__ == '__main__':
    unittest.main()
