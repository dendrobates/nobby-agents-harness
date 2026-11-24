#!/usr/bin/env python3
"""Tests of nobby-agent (docs/new-agent.md): what `new` makes, that the agent it makes runs as it
is, and what `run` and `see` start.

Every folder `new` writes in is one made here. systemctl and nobby-run-agent are stand-ins, first
on the path: each writes down what it was asked and runs nothing. So these prove what would be
written and what systemd would be asked. They do not prove that systemd accepts the unit or
that the agent runs under it: no systemd runs here. Nothing leaves this machine.
Run: python3 tests/test_agent_cli.py
"""
import io, os, shutil, stat, subprocess, sys, tempfile, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
TOP = tempfile.mkdtemp(prefix='nobby-agent-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
os.environ['NOBBY_AGENTS_STATE'] = os.path.join(TOP, 'state')
for v in ('NOBBY_MODEL', 'CREDENTIALS_DIRECTORY', 'SUDO_UID', 'SUDO_GID'): os.environ.pop(v, None)
sys.path.insert(0, REPO)
from nobby_harness import agent_cli

ETC = os.environ['NOBBY_AGENTS_ETC']
DASH_P = subprocess.run(['/usr/bin/python3', '-P', '-c', 'pass'], capture_output=True).returncode == 0 if os.path.exists('/usr/bin/python3') else False

class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TOP, ignore_errors=True)
        self.units, self.code, self.bin = (os.path.join(TOP, d) for d in ('units', 'code', 'bin'))
        for d in (self.units, self.code, self.bin, os.path.join(ETC, 'models'), os.path.join(ETC, 'private')): os.makedirs(d)
        self.was = (agent_cli.UNITS, agent_cli.CODE, agent_cli.STARTERS, os.environ['PATH'])
        agent_cli.UNITS, agent_cli.CODE, agent_cli.STARTERS = self.units, self.code, os.path.join(REPO, 'starters')
        os.environ['PATH'] = self.bin + os.pathsep + self.was[3]
        self.asked, self.ran = os.path.join(TOP, 'asked'), os.path.join(TOP, 'ran')
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\n')
        self.script('nobby-run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 0\n')

    def tearDown(self):
        agent_cli.UNITS, agent_cli.CODE, agent_cli.STARTERS, os.environ['PATH'] = self.was

    def script(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, 'w') as f: f.write('#!/bin/sh\n' + body)
        os.chmod(path, 0o755)

    def service(self, name, key=None):
        with open(os.path.join(ETC, 'models', name + '.conf'), 'w') as f:
            f.write('[service]\nform = openai-chat\nurl = http://127.0.0.1:9/v1\nmodel = m\n' + (f'key = {key}\n' if key else ''))

    def agent(self, *argv, typed=''):
        out, err = io.StringIO(), io.StringIO()
        return agent_cli.main(list(argv), out=out, err=err, stdin=io.StringIO(typed)), out.getvalue(), err.getvalue()

    def read(self, *p):
        with open(os.path.join(*p)) as f: return f.read()

    def lines(self, path):
        try: return self.read(path).splitlines()
        except FileNotFoundError: return []

class New(Base):
    def test_it_makes_the_code_the_unit_a_timer_and_the_settings_folder_and_says_where(self):
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (0, ''))
        program, unit = os.path.join(self.code, 'digest', 'agent.py'), os.path.join(self.units, 'agent-digest.service')
        for path in (program, unit, os.path.join(self.units, 'agent-digest.timer')):
            self.assertTrue(os.path.isfile(path), path); self.assertIn(path, out)
        self.assertTrue(os.path.isdir(os.path.join(ETC, 'digest')))
        self.assertTrue(os.stat(program).st_mode & stat.S_IXUSR)
        self.assertEqual(os.stat(unit).st_mode & 0o777, 0o644)
        self.assertNotIn('@NAME@', self.read(program)); self.assertIn("paths.state('digest')", self.read(program))

    def test_the_unit_runs_the_agent_as_the_service_user_in_the_sandbox_with_its_own_two_folders_and_no_more(self):
        self.agent('new', 'digest')
        unit = self.read(self.units, 'agent-digest.service')
        for line in ('User=nobby-agents', 'Environment=NOBBY_AGENT=digest', 'StateDirectory=nobby-agents/digest', 'NoNewPrivileges=yes',
                     f'ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n    --ro {ETC}/digest \\\n    --rw {TOP}/state/digest \\\n'
                     f'    -- {self.code}/digest/agent.py'):
            self.assertIn(line, unit)
        active = [l for l in unit.splitlines() if l.startswith(('LoadCredential', '    --'))]
        self.assertEqual(len(active), 3, active)

    def test_the_timer_is_made_and_not_enabled_and_systemd_is_told_of_the_unit(self):
        self.agent('new', 'digest')
        self.assertIn('OnCalendar=hourly', self.read(self.units, 'agent-digest.timer'))
        self.assertEqual(self.lines(self.asked), ['daemon-reload'])

    def test_it_runs_the_agent_once_through_nobby_run_agent_and_its_status_is_the_agents(self):
        self.script('nobby-run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 7\n')
        status, out, _ = self.agent('new', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (7, ['digest'])); self.assertIn('status 7,', out)

    def test_no_run_makes_it_and_starts_nothing(self):
        status, out, _ = self.agent('new', '--no-run', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (0, [])); self.assertNotIn('Ran it once', out)

    def test_shell_makes_a_shell_script_in_place_of_the_python_one(self):
        self.agent('new', 'digest', '--shell')
        program = os.path.join(self.code, 'digest', 'agent.sh')
        self.assertTrue(self.read(program).startswith('#!/bin/sh')); self.assertIn(f'-- {program}', self.read(self.units, 'agent-digest.service'))
        self.assertFalse(os.path.exists(os.path.join(self.code, 'digest', 'agent.py')))

class TheModel(Base):
    def unit(self): return self.read(self.units, 'agent-digest.service')

    def test_with_no_model_service_the_agent_is_made_without_one_and_is_told_how_to_add_one(self):
        _, out, _ = self.agent('new', 'digest')
        self.assertNotIn('    --model', self.unit()); self.assertIn('none: sudo nobby-model setup', out)

    def test_a_service_that_is_set_up_is_named_to_the_sandbox_and_its_key_is_granted(self):
        self.service('hosted', key='model-hosted')
        _, out, _ = self.agent('new', 'digest')
        self.assertIn('    --model hosted \\\n', self.unit())
        self.assertIn(f'\nLoadCredential=model-hosted:{ETC}/private/model-hosted\n', self.unit()); self.assertIn('model     hosted', out)

    def test_a_service_without_a_key_grants_no_private_item(self):
        self.service('local')
        self.agent('new', 'digest')
        self.assertIn('    --model local \\\n', self.unit())
        self.assertEqual([l for l in self.unit().splitlines() if l.startswith('LoadCredential')], [])

    def test_model_picks_the_service_when_there_are_several(self):
        self.service('alpha'); self.service('beta')
        self.agent('new', 'digest', '--model', 'beta')
        self.assertIn('    --model beta \\\n', self.unit()); self.assertNotIn('alpha', self.unit())

    def test_a_service_that_is_not_there_is_refused_and_nothing_is_made(self):
        status, _, err = self.agent('new', 'digest', '--model=nowhere')
        self.assertEqual(status, 1); self.assertIn('No model service named "nowhere"', err)
        self.assertEqual((os.listdir(self.units), os.listdir(self.code)), ([], []))

class Refused(Base):
    def test_a_name_that_is_taken_is_refused_and_what_is_there_is_not_touched(self):
        self.agent('new', 'digest')
        program = os.path.join(self.code, 'digest', 'agent.py')
        with open(program, 'w') as f: f.write('# my work\n')
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, out), (1, '')); self.assertIn('there is an agent "digest" already', err)
        self.assertEqual(self.read(program), '# my work\n'); self.assertEqual(self.lines(self.ran), ['digest'])

    def test_a_unit_someone_else_made_under_that_name_is_in_the_way_too(self):
        with open(os.path.join(self.units, 'agent-digest.service'), 'w') as f: f.write('[Service]\n')
        self.assertEqual(self.agent('new', 'digest')[0], 1)
        self.assertEqual(os.listdir(self.code), [])

    def test_a_name_no_unit_could_have_and_a_wrong_command_line_are_2(self):
        for argv in (['new', 'Digest'], ['new', '../x'], ['new', '-x'], ['new'], ['new', 'a', 'b'], ['new', 'a', '--model'], ['run'],
                     ['run', 'a', 'b'], ['run', 'a', '--all'], ['see', '../x'], ['see', '--all'], ['see', 'a', '--every'], ['remove'], ['remove', 'a', '--force'], ['remove', '../x'], ['remove', 'a', 'b'], ['rename', 'a'], []):
            self.assertEqual(self.agent(*argv)[0], 2, argv)
        self.assertEqual((os.listdir(self.units), os.listdir(self.code)), ([], []))

    def test_when_systemd_cannot_be_told_it_says_so_and_does_not_run_the_agent(self):
        self.script('systemctl', 'exit 1\n')
        status, out, _ = self.agent('new', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (1, [])); self.assertIn('systemctl daemon-reload', out)

    @unittest.skipIf(os.getuid() == 0, 'root can write anywhere, so being refused cannot be shown')
    def test_without_leave_to_write_it_says_to_run_as_root_and_makes_nothing(self):
        os.chmod(self.units, 0o500)
        try: status, out, err = self.agent('new', 'digest')
        finally: os.chmod(self.units, 0o700)
        self.assertEqual((status, out), (1, '')); self.assertIn('Run it as root', err)
        self.assertEqual((os.listdir(self.units), os.listdir(self.code)), ([], []))

class RunAndSee(Base):
    def test_run_starts_the_units_own_command_and_gives_its_status_and_how_long_it_took(self):
        self.script('nobby-run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 3\n')
        status, out, _ = self.agent('run', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (3, ['digest'])); self.assertRegex(out, r'^status 3, \d+\.\d seconds\n$')

    PROBE = ['d r /etc/nobby-agents', 'd r /etc/nobby-agents/digest', 'd rw /var/lib/nobby-agents/digest', 'user nobby-agents groups nobby-agents',
             'credentials', 'system-bus not reachable', 'code read-only /usr/local/share/nobby-agents',
             'listen 127.0.0.1 22 reachable', 'listen 127.0.0.1 3389 no-answer', 'listen ::1 22 reachable', 'listen 127.0.0.1 8080 reachable',
             'listen 127.0.0.1 81 refused', 'abstract @one', 'abstract @two', 'state-folders 1: digest', 'approval-requests 0']

    def probe(self, lines, status=0):
        body = ''.join(f'echo "{l}"\n' for l in lines)
        self.script('nobby-run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\n{body}exit {status}\n')

    def test_see_starts_the_probe_the_way_the_unit_would_run_it(self):
        self.probe(self.PROBE)
        status, _, _ = self.agent('see', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (0, ['digest -- /usr/libexec/nobby-agents-harness/sandbox-probe']))

    def test_see_prints_the_folders_and_grants_as_they_are_and_counts_the_listeners_and_sockets(self):
        self.probe(self.PROBE)
        _, out, _ = self.agent('see', 'digest')
        self.assertEqual(out.splitlines(), self.PROBE[:7] + [
            'listen 3 reachable, 1 no-answer, 1 refused, on 4 ports of this machine; nobby-agent see digest --all lists them',
            'abstract 2 sockets visible; nobby-agent see digest --all lists them'] + self.PROBE[14:])

    def test_see_keeps_a_line_that_says_there_are_none_or_that_a_table_was_not_measured_and_any_it_does_not_know(self):
        lines = ['NETWORK DATA SUBSTITUTED: x', 'd r /run', 'listen none', 'listen not-measured tcp6', 'abstract not-measured', 'a new line']
        self.probe(lines)
        self.assertEqual(self.agent('see', 'digest')[1].splitlines(), lines)

    def test_see_all_prints_every_line_and_the_status_is_the_probes_either_way(self):
        self.probe(self.PROBE, status=4)
        self.assertEqual(self.agent('see', 'digest')[0], 4)
        env = dict(os.environ, PYTHONPATH=REPO)
        r = subprocess.run([sys.executable, '-c', 'import sys; from nobby_harness import agent_cli; sys.exit(agent_cli.main(sys.argv[1:]))',
                            'see', '--all', 'digest'], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (4, self.PROBE))

class Remove(Base):
    def setUp(self):
        super().setUp()
        self.service('hosted', key='model-hosted')
        self.agent('new', 'digest', '--no-run')
        self.state = os.path.join(TOP, 'state', 'digest'); os.makedirs(self.state)
        with open(self.asked, 'w'): pass
        self.all = [os.path.join(self.units, 'agent-digest.service'), os.path.join(self.units, 'agent-digest.timer'),
                    os.path.join(self.code, 'digest'), os.path.join(ETC, 'digest'), self.state]

    def there(self): return [os.path.lexists(p) for p in self.all]

    def test_it_lists_what_it_will_take_away_and_removes_nothing_without_a_yes(self):
        for typed in ('', 'n\n', 'maybe\n'):
            status, out, _ = self.agent('remove', 'digest', typed=typed)
            self.assertEqual((status, self.there(), self.lines(self.asked)), (1, [True] * 5, []), typed)
        for p in self.all[:3]: self.assertIn(p, out.split('and leaves')[0])
        for p in self.all[3:]: self.assertIn(p, out.split('and leaves')[1])
        self.assertIn('Nothing was removed.', out)

    def test_on_a_yes_the_unit_the_timer_and_the_code_go_and_the_settings_and_the_state_stay(self):
        status, out, err = self.agent('remove', 'digest', typed='y\n')
        self.assertEqual((status, err, self.there()), (0, '', [False, False, False, True, True]))
        self.assertIn('Removed the agent "digest".', out)

    def test_the_timer_is_stopped_and_disabled_and_the_agent_stopped_before_anything_goes_and_systemd_is_told_after(self):
        self.agent('remove', 'digest', '--yes')
        self.assertEqual(self.lines(self.asked), ['disable --now agent-digest.timer', 'stop agent-digest.service', 'daemon-reload'])

    def test_purge_takes_the_settings_and_the_state_too(self):
        status, out, _ = self.agent('remove', '--purge', 'digest', typed='yes\n')
        self.assertEqual((status, self.there()), (0, [False] * 5)); self.assertNotIn('and leaves', out)

    def test_yes_asks_nothing(self):
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.there()[:3]), (0, [False] * 3)); self.assertNotIn('[y/N]', out)

    def test_a_model_service_and_a_private_item_are_never_touched_and_the_items_the_unit_held_are_named(self):
        item = os.path.join(ETC, 'private', 'model-hosted')
        with open(item, 'w') as f: f.write('k\n')
        _, out, _ = self.agent('remove', 'digest', '--purge', '--yes')
        self.assertTrue(os.path.exists(item)); self.assertTrue(os.path.exists(os.path.join(ETC, 'models', 'hosted.conf')))
        self.assertIn(f'held these private items, which are left in {ETC}/private: model-hosted.', out)

    def test_the_drop_ins_of_the_unit_go_with_it(self):
        d = os.path.join(self.units, 'agent-digest.service.d'); os.mkdir(d)
        with open(os.path.join(d, 'more.conf'), 'w') as f: f.write('[Service]\nMemoryMax=1G\n')
        _, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertFalse(os.path.exists(d)); self.assertIn(d, out)

    def test_code_that_is_a_link_loses_the_link_and_what_it_points_at_stays(self):
        real = os.path.join(TOP, 'elsewhere'); os.rename(self.all[2], real); os.symlink(real, self.all[2])
        self.agent('remove', 'digest', '--yes')
        self.assertFalse(os.path.lexists(self.all[2])); self.assertTrue(os.path.isfile(os.path.join(real, 'agent.py')))

    def test_another_agent_is_not_touched(self):
        self.agent('new', 'digest-two', '--no-run')
        self.agent('remove', 'digest', '--purge', '--yes')
        self.assertTrue(os.path.isfile(os.path.join(self.units, 'agent-digest-two.service')))
        self.assertTrue(os.path.isdir(os.path.join(self.code, 'digest-two'))); self.assertTrue(os.path.isdir(os.path.join(ETC, 'digest-two')))

    def test_a_name_the_harness_uses_for_its_own_folders_is_refused_so_that_purge_can_never_take_the_private_items(self):
        item = os.path.join(ETC, 'private', 'model-hosted')
        with open(item, 'w') as f: f.write('k\n')
        os.makedirs(os.path.join(TOP, 'state', 'harness'))
        for name in ('private', 'models', 'harness'):
            for argv in (['remove', name, '--purge', '--yes'], ['new', name, '--no-run']):
                status, out, err = self.agent(*argv)
                self.assertEqual((status, out), (2, ''), argv); self.assertIn('a name the harness uses', err)
        self.assertTrue(os.path.exists(item)); self.assertTrue(os.path.exists(os.path.join(ETC, 'models', 'hosted.conf')))
        self.assertTrue(os.path.isdir(os.path.join(TOP, 'state', 'harness')))

    def test_an_agent_that_is_not_there_is_said_so_and_nothing_is_asked(self):
        status, out, err = self.agent('remove', 'nothing', typed='y\n')
        self.assertEqual((status, out), (1, '')); self.assertIn('there is no agent "nothing"', err)
        self.assertEqual(self.lines(self.asked), [])

    @unittest.skipIf(os.getuid() == 0, 'root can write anywhere, so being refused cannot be shown')
    def test_without_leave_to_remove_it_says_to_run_as_root_and_asks_nothing(self):
        os.chmod(self.units, 0o500)
        try: status, out, err = self.agent('remove', 'digest', typed='y\n')
        finally: os.chmod(self.units, 0o700)
        self.assertEqual((status, out, self.there()), (1, '', [True] * 5)); self.assertIn('Run it as root', err)

class TheAgentItMakes(Base):
    """The starters, run here as plain programs: outside a sandbox and with no model service."""
    def made(self, *options):
        self.agent('new', 'digest', '--no-run', *options)
        d = os.path.join(self.code, 'digest')
        env = dict(os.environ, PYTHONPATH=REPO, NOBBY_OTEL='off', PATH=os.path.join(REPO, 'bin') + os.pathsep + self.was[3])
        return subprocess.run([os.path.join(d, os.listdir(d)[0])], env=env, capture_output=True, text=True, timeout=60)

    def test_the_python_agent_runs_as_it_is_and_says_how_to_get_a_model(self):
        r = self.made()
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(r.stdout.splitlines()[0], 'hello from digest'); self.assertIn('no model service is granted', r.stdout)

    @unittest.skipUnless(DASH_P, 'the commands the shell agent calls need a python3 that takes -P')
    def test_the_shell_agent_runs_as_it_is_and_says_how_to_get_a_model(self):
        r = self.made('--shell')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(r.stdout.splitlines()[0], 'hello from digest'); self.assertIn('no model service is granted', r.stdout)

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
