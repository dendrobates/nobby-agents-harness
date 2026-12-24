#!/usr/bin/env python3
"""Tests of the reader of an agent's configuration (nobby_harness/agent_config.py,
docs/design/agent-configuration.md).

The unit files are in a temporary directory. `systemctl show` and `busctl` are mocks; one test puts a
shell script it writes in the place of systemctl. The answer of busctl in BUSCTL is the one systemd 259.9 and systemd 261.3 gave
for the unit in the docstring of Commands. Nothing leaves the machine.
Run: python3 tests/test_agent_config.py
"""
import os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from nobby_harness import agent_config as ac

SANDBOX = '/usr/libexec/nobby-agents-harness/sandbox'
BUSCTL = ('{"type":"a(sasbttttuii)","data":[["/bin/echo",["/bin/echo","two words","agent-rdq","${WHO}","$WHO","a b"],false,0,0,0,0,0,0,0],'
          '["/bin/true",["/bin/true","second"],true,0,0,0,0,0,0,0]]}')


def shown(**changed):
    got = {'LoadState': 'loaded', 'ActiveState': 'inactive', 'TriggeredBy': '', 'Restart': 'no', 'NeedDaemonReload': 'no',
           'ExecMainStartTimestamp': '', 'User': '_nobby-agent-mail', 'Group': '_nobby-agent-mail', 'MemoryMax': 'infinity',
           'IPAddressDeny': '', 'Environment': ''}
    got.update(changed)
    return {k: v for k, v in got.items() if v is not None}


class Reader(unittest.TestCase):
    def setUp(self):
        self.units = tempfile.mkdtemp(prefix='nobby-agent-config-test-'); self.addCleanup(shutil.rmtree, self.units)
        self.asked = []

    def put(self, name, text='[Service]\n', at=None):
        path = os.path.join(self.units, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f: f.write(text)
        if at is not None: os.utime(path, (at, at))
        return path

    def read(self, commands=((SANDBOX, '--ro', '/srv', '--', '/usr/bin/python3', 'run.py'),), agent='mail', **changed):
        def show(unit, properties): self.asked.append((unit, tuple(properties))); return shown(**changed)
        return ac.read(agent, self.units, show=show, commands=lambda unit: None if commands is None else [list(c) for c in commands])


class Commands(Reader):
    """ExecStart=/bin/echo "two words" %N ${WHO} $WHO a\\x20b, then ExecStart=-/bin/true second, in agent-rdq.service."""

    def test_an_argument_with_a_space_is_one_argument_and_a_variable_is_not_expanded(self):
        self.assertEqual(ac.parse_commands(BUSCTL), [['/bin/echo', 'two words', 'agent-rdq', '${WHO}', '$WHO', 'a b'], ['/bin/true', 'second']])

    def test_an_answer_of_another_shape_is_not_known(self):
        for text in ('', 'x', '{}', '{"data":5}', '{"data":[5]}', '{"data":[["/bin/true"]]}', '{"data":[["/bin/true","second"]]}', '{"data":[["/bin/true",[5]]]}'):
            with self.subTest(text=text): self.assertIsNone(ac.parse_commands(text))
        self.assertEqual(ac.parse_commands('{"data":[]}'), [])

    def test_the_object_path_of_a_unit_is_the_one_systemd_gave(self):
        self.assertEqual(ac.object_path('agent-rdq.service'), '/org/freedesktop/systemd1/unit/agent_2drdq_2eservice')
        self.assertEqual(ac.object_path('agent-a_b.c@d:e.service'), '/org/freedesktop/systemd1/unit/agent_2da_5fb_2ec_40d_3ae_2eservice')

    def test_the_sandbox_options_end_at_the_two_hyphens_and_the_command_follows(self):
        c = self.read()
        self.assertEqual((c.sandboxed, c.options, c.command), (True, ['--ro', '/srv'], ['/usr/bin/python3', 'run.py']))
        self.assertEqual(ac.sandbox_of([[SANDBOX, '--daemon']]), (['--daemon'], []))
        self.assertEqual(ac.sandbox_of([['/bin/true'], ['/opt/x/sandbox', '--', 'a b']]), ([], ['a b']))

    def test_a_unit_that_runs_no_sandbox_has_no_options_and_its_last_command_is_its_own(self):
        c = self.read(commands=(('/bin/true',), ('/usr/bin/program', '--option', 'two words')))
        self.assertEqual((c.sandboxed, c.options, c.command), (False, None, ['/usr/bin/program', '--option', 'two words']))
        self.assertEqual(self.read(commands=(('/usr/bin/sandboxed', '--daemon'),)).sandboxed, False)       # the program's name, not a part of it


class Mode(Reader):
    def mode(self, **given):
        c = self.read(**given)
        return c.mode, c.stays

    def test_a_timer_starts_it_scheduled(self):
        self.assertEqual(self.mode(TriggeredBy='agent-mail.timer'), ('scheduled', False))
        self.assertEqual(self.mode(TriggeredBy='agent-mail.timer agent-mail.path'), ('scheduled', False))
        self.assertEqual(self.read(TriggeredBy='agent-mail.timer agent-mail.path').triggers, ['agent-mail.timer', 'agent-mail.path'])

    def test_a_path_unit_and_no_timer_starts_it_triggered(self):
        self.assertEqual(self.mode(TriggeredBy='agent-mail.path'), ('triggered', False))
        self.assertEqual(self.mode(TriggeredBy='agent-mail.socket', Restart='on-failure'), ('triggered', False))

    def test_nothing_starts_it_and_it_does_not_restart_manual(self):
        self.assertEqual(self.mode(), ('manual', False))

    def test_a_unit_with_no_sandbox_that_nothing_starts_and_that_restarts_is_a_daemon(self):        # issue 119
        for restart in ('always', 'on-failure', 'on-abnormal'):
            with self.subTest(restart=restart):
                self.assertEqual(self.mode(commands=(('/usr/bin/some-program', '--options'),), Restart=restart), ('daemon', True))

    def test_the_sandbox_option_makes_a_daemon_under_each_name_it_had_and_before_a_timer(self):
        for option in ac.DAEMON:
            with self.subTest(option=option):
                self.assertEqual(self.mode(commands=((SANDBOX, option, '--', '/bin/x'),)), ('daemon', True))
                self.assertEqual(self.mode(commands=((SANDBOX, option, '--', '/bin/x'),), TriggeredBy='agent-mail.timer'), ('daemon', True))
        self.assertEqual(self.mode(commands=((SANDBOX, '--', '/bin/x', '--daemon'),)), ('manual', False))    # the agent's own argument is not the sandbox's

    def test_without_the_commands_or_without_a_property_the_mode_is_not_known(self):
        for given in ({'commands': None}, {'TriggeredBy': None}, {'Restart': None}, {'Restart': ''}):
            with self.subTest(given=given): self.assertEqual(self.mode(**given), (None, None))
        self.assertEqual(self.read(commands=None, TriggeredBy='agent-mail.timer').triggers, ['agent-mail.timer'])      # what was answered is still reported

    def test_a_timer_file_that_starts_nothing_is_named(self):
        timer = self.put('agent-mail.timer', '[Timer]\nOnCalendar=hourly\n')
        c = self.read()
        self.assertEqual((c.mode, c.timer_not_started), ('manual', timer))
        self.assertIsNone(self.read(TriggeredBy='agent-mail.timer').timer_not_started)
        self.assertEqual(self.read(TriggeredBy='agent-mail.path').timer_not_started, timer)
        self.assertIsNone(self.read(agent='news').timer_not_started)


class Answers(Reader):
    def test_when_systemd_does_not_answer_every_fact_from_it_is_not_known(self):
        file = self.put('agent-mail.service')
        for show in (lambda unit, properties: None, lambda unit, properties: {}, lambda unit, properties: 1 / 0):
            c = ac.read('mail', self.units, show=show, commands=lambda unit: self.fail('asked for the commands'))
            got = c.as_dict()
            self.assertEqual((got.pop('agent'), got.pop('unit'), got.pop('file'), got.pop('packaged')), ('mail', 'agent-mail.service', file, None))
            self.assertEqual(set(got.values()), {None})

    def test_a_unit_systemd_has_not_loaded_has_its_state_and_nothing_else(self):
        for state in ('not-found', 'masked', 'error', 'bad-setting'):
            c = ac.read('mail', self.units, show=lambda unit, properties: shown(LoadState=state), commands=lambda unit: self.fail('asked for the commands'))
            self.assertEqual((c.loaded, c.state, c.mode, c.commands, c.differences), (False, state, None, None, None))

    def test_the_unit_asked_for_is_the_agents_and_commands_that_raise_are_not_known(self):
        c = ac.read('mail', self.units, show=lambda unit, properties: shown(TriggeredBy='agent-mail.timer'), commands=lambda unit: 1 / 0)
        self.assertEqual((c.loaded, c.commands, c.sandboxed, c.mode), (True, None, None, None))
        self.read()
        self.assertEqual(self.asked, [('agent-mail.service', ac.SHOWN)])

    def test_the_file_and_a_packaged_unit(self):
        etc, lib = os.path.join(self.units, 'etc'), os.path.join(self.units, 'lib')
        for d in (etc, lib): os.makedirs(d)
        with open(os.path.join(lib, 'agent-mail.service'), 'w') as f: f.write('[Service]\n')
        c = ac.read('mail', (etc, lib), show=lambda unit, properties: shown(), commands=lambda unit: [])
        self.assertEqual((c.file, c.packaged), (os.path.join(lib, 'agent-mail.service'),) * 2)
        self.assertEqual((c.commands, c.sandboxed, c.command), ([], False, []))

    def test_only_the_named_settings_of_the_environment_are_returned(self):
        c = self.read(Environment='NOBBY_AGENT=mail SECRET=hunter2 NOBBY_OTEL=off "NOBBY_OTEL_SERVICE=two words" NOBBY_OTHER=1 NOBBY_AGENT_KIND=hermes')
        self.assertEqual(c.settings, {'NOBBY_AGENT': 'mail', 'NOBBY_OTEL': 'off', 'NOBBY_OTEL_SERVICE': 'two words', 'NOBBY_AGENT_KIND': 'hermes'})
        self.assertNotIn('hunter2', repr(c.as_dict()))
        self.assertEqual(self.read().settings, {})
        self.assertIsNone(self.read(Environment=None).settings)

    def test_the_user_the_limits_and_whether_it_runs(self):
        c = self.read(ActiveState='active', MemoryMax='1073741824', IPAddressDeny='::/0 0.0.0.0/0')
        self.assertEqual((c.user, c.group, c.memory_max, c.ip_address_deny, c.active), ('_nobby-agent-mail', '_nobby-agent-mail', '1073741824', '::/0 0.0.0.0/0', True))
        self.assertEqual([self.read(ActiveState=s).active for s in ('reloading', 'inactive', 'failed', 'activating', None)], [True, False, False, False, None])


class Differences(Reader):
    def test_files_that_changed_and_were_not_loaded(self):
        self.assertEqual(self.read(NeedDaemonReload='yes').differences, [ac.NOT_LOADED])
        self.assertEqual(self.read(NeedDaemonReload='yes', ActiveState='active', ExecMainStartTimestamp='@1000').differences, [ac.NOT_LOADED])
        self.assertEqual(self.read().differences, [])

    def test_a_running_unit_whose_file_or_drop_in_changed_after_it_started(self):
        running = {'ActiveState': 'active', 'ExecMainStartTimestamp': '@1000'}
        file = self.put('agent-mail.service', at=900)
        self.assertEqual(self.read(**running).differences, [])
        os.utime(file, (1000.9, 1000.9))
        self.assertEqual(self.read(**running).differences, [])                                  # the same second as the start
        os.utime(file, (1001, 1001))
        self.assertEqual(self.read(**running).differences, [ac.STARTED_BEFORE_CHANGE])
        os.utime(file, (900, 900)); dropin = self.put('agent-mail.service.d/20-hosts.conf', at=2000)
        self.assertEqual(self.read(**running).differences, [ac.STARTED_BEFORE_CHANGE])
        self.assertEqual(self.read(ActiveState='inactive', ExecMainStartTimestamp='@1000').differences, [])     # nothing runs with earlier settings
        self.assertEqual(self.read(ActiveState='active', ExecMainStartTimestamp='').differences, [])            # no start time: not tested
        os.utime(dropin, (900, 900))
        self.assertEqual(self.read(**running).differences, [])

    def test_without_the_property_the_differences_are_not_known(self):
        for value in (None, '', 'maybe'):
            with self.subTest(value=value): self.assertIsNone(self.read(NeedDaemonReload=value).differences)


class Programs(unittest.TestCase):
    """show() and commands() with a program that does not exist, and the parsing of what systemctl prints."""

    def test_a_program_that_cannot_be_started_is_no_answer(self):
        was = ac.SYSTEMCTL, ac.BUSCTL
        self.addCleanup(lambda: (setattr(ac, 'SYSTEMCTL', was[0]), setattr(ac, 'BUSCTL', was[1])))
        ac.SYSTEMCTL = ac.BUSCTL = '/nonexistent/program'
        self.assertIsNone(ac.show('agent-mail.service'))
        self.assertIsNone(ac.commands('agent-mail.service'))

    def test_show_keeps_the_properties_asked_for_and_a_value_with_an_equals_sign(self):
        script = tempfile.NamedTemporaryFile('w', suffix='.sh', delete=False); self.addCleanup(os.unlink, script.name)
        script.write('#!/bin/sh\nprintf "%s\\n" "Restart=no" "Environment=A=b C=d" "Other=1" "TriggeredBy= agent-x.timer " "$*"\n'); script.close()
        os.chmod(script.name, 0o755)
        was = ac.SYSTEMCTL; self.addCleanup(setattr, ac, 'SYSTEMCTL', was); ac.SYSTEMCTL = script.name
        self.assertEqual(ac.show('agent-x.service', ('Restart', 'Environment', 'TriggeredBy')),
                         {'Restart': 'no', 'Environment': 'A=b C=d', 'TriggeredBy': 'agent-x.timer'})


if __name__ == '__main__':
    unittest.main()
