#!/usr/bin/env python3
"""Tests of nobby (docs/new-agent.md): what `new` makes, that the agent it makes runs as it
is, and what `run` and `see` start.

Every directory `new` writes in is created here. systemctl and the helper run-agent are mocks, first
on the path: each writes down what it was asked and runs nothing. So these prove what would be
written and what systemd would be asked. They do not prove that systemd accepts the unit or
that the agent runs under it: no systemd runs here. Nothing leaves this machine.
Run: python3 tests/test_agent_cli.py
"""
import io, json, os, pwd, shutil, stat, subprocess, sys, tempfile, time, unittest, socket

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
TOP = tempfile.mkdtemp(prefix='nobby-agent-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
os.environ['NOBBY_AGENTS_STATE'] = os.path.join(TOP, 'state')
os.environ['NOBBY_KEY_PROXY_STATE'] = os.path.join(TOP, 'key-proxy')      # never the tokens of the machine the tests run on
for v in ('NOBBY_MODEL', 'CREDENTIALS_DIRECTORY', 'SUDO_UID', 'SUDO_GID'): os.environ.pop(v, None)
sys.path.insert(0, REPO)
from nobby_harness import agent_cli, change
import systemd_mock
agent_cli._root = lambda: True        # nobby show starts the probe as root only; here the helper that starts it is a mock

ETC = os.environ['NOBBY_AGENTS_ETC']
DASH_P = subprocess.run(['/usr/bin/python3', '-P', '-c', 'pass'], capture_output=True).returncode == 0 if os.path.exists('/usr/bin/python3') else False

# What the mock systemctl returns when nobby network queries whether a unit has its limit and is running.
def shows(asked):
    """What it reports for a unit: its limit as nobby network wrote it; and whether it runs, by what it was last asked
    to do with it: active after a start, inactive after a stop and when it was never started."""
    return ('case "$*" in show*IPAddressDeny*) echo "::/0 0.0.0.0/0";; show*IPAddressAllow*) echo "127.0.0.1/32 ::1/128";; show*InvocationID*) echo;; '
            f'show*ActiveState*) case "$(grep -E "^((re)?start|stop|disable --now) $2\\$" "{asked}" | tail -1)" in start*|restart*) echo active;; *) echo inactive;; esac;; esac\n')

class Base(unittest.TestCase):
    def setUp(self):
        from nobby_harness import hosts_cli
        self.addCleanup(setattr, hosts_cli, '_enforced', hosts_cli._enforced); hosts_cli._enforced = lambda: True
        shutil.rmtree(TOP, ignore_errors=True)
        self.units, self.code, self.bin = (os.path.join(TOP, d) for d in ('units', 'code', 'bin'))
        for d in (self.units, self.code, self.bin, os.path.join(ETC, 'models'), os.path.join(ETC, 'private')): os.makedirs(d)
        systemd_mock.install(self, self.units)
        self.was = (agent_cli.UNITS, agent_cli.CODE, agent_cli.STARTERS, os.environ['PATH'])
        agent_cli.UNITS, agent_cli.CODE, agent_cli.STARTERS = self.units, self.code, os.path.join(REPO, 'starters')
        os.environ['PATH'] = self.bin + os.pathsep + self.was[3]
        self.asked, self.ran = os.path.join(TOP, 'asked'), os.path.join(TOP, 'ran')
        self.addCleanup(setattr, agent_cli, 'RUN_AGENT', agent_cli.RUN_AGENT); agent_cli.RUN_AGENT = os.path.join(self.bin, 'run-agent')
        self.script('systemctl', f'case "$1" in show) ;; *) printf "%s\\n" "$*" >> "{self.asked}";; esac\n' + shows(self.asked))      # what it is asked to do is written down; what it is asked about is not
        self.script('run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 0\n')
        # Users. No user is created on this machine: systemd-sysusers is a script that writes down what
        # it was given, and a user exists for the tests once that script was given its file.
        from nobby_harness import users
        self.users = users
        self.sysusers, self.made_users = os.path.join(TOP, 'sysusers.d'), os.path.join(TOP, 'sysusers.ran')
        self.people = {'nobby-agents': (990, 990, 'nobby-agents')}            # users this machine has: name -> (uid, gid, group)
        self.owned = []                                                       # what was given to whom: (path, uid, gid)
        self.script('systemd-sysusers', f'printf "%s\\n" "$*" >> "{self.made_users}"\n')
        self.deleted = os.path.join(TOP, 'users.deleted')                     # what userdel was given, a line each: nothing runs it
        self.script('userdel', f'printf "%s\\n" "$*" >> "{self.deleted}"\n')
        def exists(user): return user in self.people or users.record(user) in self.lines(self.made_users)
        def resolve(user):
            if user in self.people: return self.people[user]
            if exists(user): return 700 + len(self.lines(self.made_users)), 700 + len(self.lines(self.made_users)), user
            raise users.Refused(f'there is no user "{user}" on this machine')
        for name, stand_in in (('SYSUSERS', self.sysusers), ('exists', exists), ('resolve', resolve)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, stand_in)
        self.addCleanup(setattr, agent_cli, '_chown', agent_cli._chown); agent_cli._chown = lambda path, uid, gid: self.owned.append((path, uid, gid))
        # The mount units of an agent adopted in place are written among the units made here, and
        # systemd is not asked to start them: what it was asked is written down.
        from nobby_harness import idmap
        self.idmap, self.mounted = idmap, []
        for name, stand_in in (('UNITS', self.units), ('start', lambda names, points=(), *more: self.mounted.extend(names)), ('_systemctl', lambda *argv, **more: (True, ''))):
            self.addCleanup(setattr, idmap, name, getattr(idmap, name)); setattr(idmap, name, stand_in)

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
    def test_it_makes_the_code_the_unit_a_timer_and_the_settings_directory_and_says_where(self):
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (0, ''))
        program, unit = os.path.join(self.code, 'digest', 'agent.py'), os.path.join(self.units, 'agent-digest.service')
        for path in (program, unit, os.path.join(self.units, 'agent-digest.timer')):
            self.assertTrue(os.path.isfile(path), path); self.assertIn(path, out)
        self.assertTrue(os.path.isdir(os.path.join(ETC, 'digest')))
        self.assertTrue(os.stat(program).st_mode & stat.S_IXUSR)
        self.assertEqual(os.stat(unit).st_mode & 0o777, 0o644)
        self.assertNotIn('@NAME@', self.read(program)); self.assertIn("paths.state('digest')", self.read(program))

    def test_the_unit_runs_the_agent_as_a_user_of_its_own_in_the_sandbox_with_its_own_two_directories_and_no_more(self):
        self.agent('new', 'digest')
        unit = self.read(self.units, 'agent-digest.service')
        for line in ('User=_nobby-agent-digest\nGroup=_nobby-agent-digest\n', 'Environment=NOBBY_AGENT=digest',
                     'StateDirectory=nobby-agents/digest\n', 'NoNewPrivileges=yes',
                     f'ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n    --ro {ETC}/digest \\\n    --rw {TOP}/state/digest \\\n'
                     f'    -- {self.code}/digest/agent.py'):
            self.assertIn(line, unit)
        active = [l for l in unit.splitlines() if l.startswith(('LoadCredential', '    --'))]
        self.assertEqual(len(active), 3, active)
        self.assertNotIn('StateDirectoryMode', unit)              # the package's drop-in for every agent unit sets it

    def test_its_user_is_created_by_a_sysusers_file_that_names_its_state_directory_as_its_home(self):
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (0, ''))
        record = os.path.join(self.sysusers, '_nobby-agent-digest.conf')
        self.assertEqual([l for l in self.lines(record) if not l.startswith('#')],
                         [f'u _nobby-agent-digest - "Agent digest" {TOP}/state/digest /usr/sbin/nologin'])
        self.assertEqual(os.stat(record).st_mode & 0o777, 0o644)
        self.assertEqual(self.lines(self.made_users), [record])                    # systemd-sysusers was given that one file
        self.assertTrue(self.users.created('_nobby-agent-digest'))
        self.assertIn('  user      _nobby-agent-digest    created for it; no other agent runs as it\n', out)

    def test_its_settings_directory_is_roots_and_its_groups_to_read_and_no_one_elses(self):
        self.agent('new', 'digest')
        etc = os.path.join(ETC, 'digest')
        self.assertEqual(os.stat(etc).st_mode & 0o777, 0o750)
        uid, gid, _ = self.users.resolve('_nobby-agent-digest')
        self.assertEqual(self.owned[-1], (etc, 0, gid))

    def test_its_code_directory_and_program_have_mode_0750_and_the_group_of_its_user_so_no_other_agent_reads_them(self):
        # Through release 0.8.6.1 both had mode 0755, and since each agent has a user of its own every agent read the code of every other.
        self.agent('new', 'digest')
        code = os.path.join(self.code, 'digest'); program = os.path.join(code, 'agent.py')
        uid, gid, _ = self.users.resolve('_nobby-agent-digest')
        self.assertEqual((os.stat(code).st_mode & 0o7777, os.stat(program).st_mode & 0o7777), (0o750, 0o750))
        self.assertEqual(self.owned[:2], [(code, -1, gid), (program, -1, gid)])                 # the owner is left: root, with no sudo
        unit = self.read(self.units, 'agent-digest.service')
        self.assertIn('# Its code is under /usr/local: its owner writes it, and of the agents only this one reads it.', unit); self.assertNotIn('every agent can read', unit)

    def test_the_person_who_ran_sudo_owns_the_code_and_the_group_is_still_the_agents(self):
        os.environ['SUDO_UID'], os.environ['SUDO_GID'] = '1234', '1235'
        self.addCleanup(os.environ.pop, 'SUDO_UID', None); self.addCleanup(os.environ.pop, 'SUDO_GID', None)
        kept = os.geteuid; self.addCleanup(setattr, os, 'geteuid', kept); os.geteuid = lambda: 0
        self.agent('new', 'digest')
        uid, gid, _ = self.users.resolve('_nobby-agent-digest')
        code = os.path.join(self.code, 'digest')
        self.assertEqual(self.owned[:2], [(code, 1234, gid), (os.path.join(code, 'agent.py'), 1234, gid)])

    def test_a_name_whose_user_would_be_longer_than_systemd_sysusers_accepts_is_refused_and_nothing_is_made(self):
        ok, long = 'a' * 18, 'a' * 19
        status, out, err = self.agent('new', long)
        self.assertEqual(status, 1)
        self.assertIn(f'the user of the agent would be "_nobby-agent-{long}", 32 characters, and systemd-sysusers accepts 31. '
                      'Choose a name of at most 18 characters, or give a user that exists with --user USER. Nothing was changed.', err)
        self.assertEqual((os.listdir(self.units), os.listdir(self.code), self.lines(self.made_users)), ([], [], []))
        self.assertFalse(os.path.exists(self.sysusers))
        self.assertEqual(self.agent('new', ok)[0], 0)
        self.people['someone'] = (1500, 1500, 'someone')
        status, out, err = self.agent('new', 'b' * 40, '--user', 'someone')
        self.assertEqual((status, err), (0, ''))

    def test_user_names_one_that_exists_and_the_harness_creates_and_alters_nothing_of_it(self):
        self.people['svc-mail'] = (1501, 1777, 'mailers')
        status, out, err = self.agent('new', 'digest', '--user=svc-mail')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('User=svc-mail\nGroup=mailers\n', self.read(self.units, 'agent-digest.service'))
        self.assertEqual((self.lines(self.made_users), os.path.exists(self.sysusers)), ([], False))
        self.assertEqual(self.owned, [(os.path.join(self.code, 'digest'), -1, 1777), (os.path.join(self.code, 'digest', 'agent.py'), -1, 1777), (os.path.join(ETC, 'digest'), 0, 1777)])
        self.assertIn('  user      svc-mail    yours; the harness does not alter it\n', out)
        self.assertFalse(self.users.created('svc-mail'))

    def test_user_that_does_not_exist_is_refused_and_nothing_is_made(self):
        status, out, err = self.agent('new', 'digest', '--user', 'nobody-here')
        self.assertEqual((status, err), (1, 'nobby: there is no user "nobody-here" on this machine. Nothing was changed.\n'))
        self.assertEqual((os.listdir(self.units), os.listdir(self.code)), ([], []))

    def test_a_user_named_like_an_agents_that_the_harness_did_not_create_is_refused(self):
        self.people['_nobby-agent-digest'] = (1502, 1502, '_nobby-agent-digest')
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (1, 'nobby: there is a user "_nobby-agent-digest" that the harness did not create. '
                                            'To run the agent as it: --user _nobby-agent-digest. Nothing was changed.\n'))
        self.assertEqual((os.listdir(self.units), self.lines(self.made_users)), ([], []))

    def test_systemd_sysusers_failing_leaves_no_file_and_no_agent(self):
        self.script('systemd-sysusers', 'echo "Failed to create the user: reason" >&2\nexit 1\n')
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (1, 'nobby: the user "_nobby-agent-digest" could not be created: systemd-sysusers: Failed to create the user: reason. Nothing was changed.\n'))
        self.assertEqual((os.listdir(self.units), os.listdir(self.code), os.listdir(self.sysusers)), ([], [], []))

    def test_a_user_the_harness_created_for_the_name_earlier_is_used_again(self):
        self.agent('new', 'digest'); self.agent('remove', 'digest', '--yes')
        status, out, err = self.agent('new', 'digest')
        self.assertEqual((status, err), (0, '')); self.assertEqual(len(self.lines(self.made_users)), 1)
        self.assertIn('User=_nobby-agent-digest\n', self.read(self.units, 'agent-digest.service'))

    def test_the_other_agents_of_a_user_are_named_before_anything_is_written(self):
        self.people['shared'] = (1503, 1503, 'shared')
        self.agent('new', 'one', '--user', 'shared'); self.agent('new', 'two', '--user', 'shared')
        status, out, err = self.agent('new', 'three', '--user', 'shared')
        self.assertEqual((status, err), (0, ''))
        self.assertTrue(out.startswith('The user shared also runs: one, two. The kernel does not separate agents of one user\n'
                                       'from each other: each can read the other\'s files and signal its processes.\n\nCreated the agent "three":\n'), out)
        self.assertIn('  user      shared    yours; the harness does not alter it\n', out)
        self.assertNotIn('also runs', self.agent('new', 'alone')[1])

    def test_the_user_of_release_0_8_3_can_still_be_named_and_the_state_root_is_then_left_as_it_is(self):
        root = os.path.join(TOP, 'state'); os.makedirs(os.path.join(root, 'old')); os.chmod(root, 0o750); os.chmod(os.path.join(root, 'old'), 0o755)
        status, out, err = self.agent('new', 'digest', '--user', 'nobby-agents')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual((os.stat(root).st_mode & 0o777, os.stat(os.path.join(root, 'old')).st_mode & 0o777), (0o750, 0o755))
        self.assertIn('User=nobby-agents\nGroup=nobby-agents\n', self.read(self.units, 'agent-digest.service'))

    def test_a_state_root_of_release_0_8_3_is_made_passable_after_what_is_in_it_is_closed_to_other_users(self):
        root = os.path.join(TOP, 'state'); os.makedirs(os.path.join(root, 'old')); os.makedirs(os.path.join(root, 'harness'))
        with open(os.path.join(root, 'file'), 'w'): pass
        for path, mode in ((root, 0o750), (os.path.join(root, 'old'), 0o755), (os.path.join(root, 'harness'), 0o750), (os.path.join(root, 'file'), 0o644)): os.chmod(path, mode)
        seen = []
        real = os.chmod
        def chmod(path, mode, *a, **k):
            if str(path).startswith(root): seen.append((os.path.relpath(path, root), oct(mode)))
            return real(path, mode, *a, **k)
        os.chmod = chmod; self.addCleanup(setattr, os, 'chmod', real)
        status, out, err = self.agent('new', 'digest')
        os.chmod = real
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(seen, [('file', '0o640'), ('old', '0o750'), ('.', '0o751')])        # the root last
        self.assertIn(f'{root} is now mode 0751, so that a user other than nobby-agents reaches its own state directory.\n'
                      'Before that, 2 entries in it lost all access for other users.\n', out)
        status, out, err = self.agent('new', 'second')
        self.assertNotIn('is now mode 0751', out)

    def test_the_timer_is_made_and_not_enabled_and_systemd_is_told_of_the_unit(self):
        self.agent('new', 'digest')
        self.assertIn('OnCalendar=hourly', self.read(self.units, 'agent-digest.timer'))
        self.assertEqual(self.lines(self.asked), ['daemon-reload'])

    def test_it_runs_the_agent_once_through_nobby_run_agent_and_its_status_is_the_agents(self):
        self.script('run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 7\n')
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
        self.assertNotIn('    --model', self.unit()); self.assertIn('none: sudo nobby model add', out)

    def test_a_service_that_is_set_up_is_named_to_the_sandbox_and_its_key_is_granted(self):
        self.service('hosted', key='model-hosted')
        _, out, _ = self.agent('new', 'digest')
        self.assertIn('    --model hosted \\\n', self.unit())
        self.assertIn(f'\nLoadCredential=model-hosted:{ETC}/private/model-hosted\n', self.unit()); self.assertIn('model     hosted', out)

    def test_a_service_without_a_key_grants_no_secret(self):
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
                     ['run', 'a', 'b'], ['run', 'a', '--all'], ['show', '../x'], ['show', '--all'], ['show', 'a', '--every'], ['remove'], ['remove', 'a', '--force'], ['remove', '../x'], ['remove', 'a', 'b'], ['rename', 'a'], []):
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
        self.script('run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\nexit 3\n')
        status, out, _ = self.agent('run', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (3, ['digest'])); self.assertRegex(out, r'^status 3, \d+\.\d seconds\n$')

    PROBE = ['d r /etc/nobby-agents', 'd r /etc/nobby-agents/digest', 'd rw /var/lib/nobby-agents/digest', 'user nobby-agents groups nobby-agents',
             'credentials', 'system-bus not reachable', 'code read-only /usr/local/share/nobby-agents',
             'listen 127.0.0.1 22 reachable', 'listen 127.0.0.1 3389 no-answer', 'listen ::1 22 reachable', 'listen 127.0.0.1 8080 reachable',
             'listen 127.0.0.1 81 refused', 'abstract @one', 'abstract @two', 'state-directories 1: digest', 'approval-requests 0']

    def probe(self, lines, status=0):
        body = ''.join(f'echo "{l}"\n' for l in lines)
        self.script('run-agent', f'printf "%s\\n" "$*" >> "{self.ran}"\n{body}exit {status}\n')

    def test_see_starts_the_probe_the_way_the_unit_would_run_it(self):
        self.probe(self.PROBE)
        status, _, _ = self.agent('show', 'digest')
        self.assertEqual((status, self.lines(self.ran)), (0, ['digest -- /usr/libexec/nobby-agents-harness/sandbox-probe']))

    def test_see_prints_the_directories_and_grants_as_they_are_and_counts_the_listeners_and_sockets(self):
        self.probe(self.PROBE)
        _, out, _ = self.agent('show', 'digest')
        self.assertEqual(out.splitlines(), self.PROBE[:7] + [
            'listen 3 reachable, 1 no-answer, 1 refused, on 4 ports of this machine; nobby show digest --all lists them',
            'abstract 2 sockets visible; nobby show digest --all lists them'] + self.PROBE[14:])

    def test_see_keeps_a_line_that_says_there_are_none_or_that_a_table_was_not_measured_and_any_it_does_not_know(self):
        lines = ['NETWORK DATA SUBSTITUTED: x', 'd r /run', 'listen none', 'listen not-measured tcp6', 'abstract not-measured', 'a new line']
        self.probe(lines)
        self.assertEqual(self.agent('show', 'digest')[1].splitlines(), lines)

    def test_see_all_prints_every_line_and_the_status_is_the_probes_either_way(self):
        self.probe(self.PROBE, status=4)
        self.assertEqual(self.agent('show', 'digest')[0], 4)
        env = dict(os.environ, PYTHONPATH=REPO)
        r = subprocess.run([sys.executable, '-c', 'import sys; from nobby_harness import agent_cli; agent_cli.RUN_AGENT = sys.argv[1]; agent_cli._root = lambda: True; sys.exit(agent_cli.main(sys.argv[2:]))',
                            agent_cli.RUN_AGENT, 'show', '--all', 'digest'], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (4, self.PROBE))

SERVICES_CONF = """# who each shared service serves
[index]
agents = mail digest news

# the calendar serves one agent
[calendar]
agents = digest
"""
APPROVALS_CONF = """[effects]
send = ask

[standing]
# what the digest may do with no question
digest.send = approve
digest.delete = deny
digest2.send = approve
mail.send = approve
"""

class Authority(Base):
    """What names an agent outside its unit, for the tests of nobby remove: services.conf, [standing] of approvals.conf and
    its socket at each shared service. systemd is a mock: `units` is what it reports for a shared service's unit, and
    `restart` is what a restart of one does to the directory of sockets. It has no test of its own."""
    STEPS = ('telemetry_off', 'stop', 'revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals', 'stop_mounts', 'delete', 'daemon_reload')

    def setUp(self):
        super().setUp()
        from nobby_harness import removal
        self.removal = removal
        self.agent('new', 'digest', '--no-run')
        with open(self.asked, 'w'): pass
        self.services, self.approvals = os.path.join(ETC, 'services.conf'), os.path.join(ETC, 'approvals.conf')
        for path, text in ((self.services, SERVICES_CONF), (self.approvals, APPROVALS_CONF)):
            with open(path, 'w') as f: f.write(text)
        self.run = os.path.join(TOP, 'run-services')
        os.environ['NOBBY_HARNESS_SERVICES_RUN'] = self.run; self.addCleanup(os.environ.pop, 'NOBBY_HARNESS_SERVICES_RUN', None)
        self.socket('index', 'digest'); self.socket('index', 'mail'); self.socket('calendar', 'digest')
        self.units, self.restarted = {'nobby-service@index.service': 'active', 'nobby-service@calendar.service': 'active'}, []
        self.restart = lambda name: shutil.rmtree(os.path.join(self.run, name, 'digest'))          # what service.serve() does at its start
        state, systemctl = agent_cli._state, agent_cli._systemctl
        self.addCleanup(setattr, agent_cli, '_state', state); self.addCleanup(setattr, agent_cli, '_systemctl', systemctl)
        agent_cli._state = lambda unit: self.units[unit] if unit in self.units else state(unit)
        def asked(*argv, **more):
            if argv[0] == 'try-restart':
                self.restarted.append(argv[1]); self.restart(argv[1][len('nobby-service@'):-len('.service')])
                return True
            return systemctl(*argv, **more)
        agent_cli._systemctl = asked
        self.addCleanup(setattr, removal, 'WAIT', removal.WAIT); removal.WAIT = 0.4
        self.unit = os.path.join(TOP, 'units', 'agent-digest.service')

    def socket(self, service, agent):
        d = os.path.join(self.run, service, agent); os.makedirs(d)
        with open(os.path.join(d, 'socket'), 'w'): pass
    def has(self, service, agent='digest'): return os.path.lexists(os.path.join(self.run, service, agent))
    def doc(self, *argv):
        status, out, _ = self.agent('remove', 'digest', *argv, '--json')
        return status, json.loads(out)
    def steps(self, doc): return [(s['step'], s['status']) for s in doc['result']['steps']]

class RemoveAuthority(Authority):
    """nobby remove and what names the agent outside its unit (docs/design/agent-removal.md, steps 4 to 6)."""
    def test_its_name_leaves_services_conf_its_lines_leave_standing_and_each_shared_service_is_restarted_and_no_other_byte_changes(self):
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.steps(doc)), (0, [(s, 'done') for s in self.STEPS]))
        self.assertEqual(self.read(self.services), '# who each shared service serves\n[index]\nagents = mail news\n\n# the calendar serves one agent\n')
        self.assertEqual(self.read(self.approvals), APPROVALS_CONF.replace('digest.send = approve\ndigest.delete = deny\n', ''))
        self.assertEqual(self.restarted, ['nobby-service@calendar.service', 'nobby-service@index.service'])
        self.assertEqual((self.has('index'), self.has('calendar'), self.has('index', 'mail'), os.path.lexists(self.unit)), (False, False, True, False))
        r = doc['result']
        self.assertEqual((r['services_revoked'], r['standing_revoked'], r['services_restarted'], r['services_not_active']),
                         (['index', 'calendar'], ['digest.send', 'digest.delete'], self.restarted, []))
        text = '\n'.join(r['output'])
        self.assertIn(f'Its name was taken out of [index], [calendar] in {self.services}.', text)
        self.assertIn(f'Its 2 lines of [standing] in {self.approvals} were removed: digest.send, digest.delete.', text)

    def test_the_list_before_the_question_names_the_sections_the_lines_and_each_restart_and_a_no_changes_nothing(self):
        status, out, _ = self.agent('remove', 'digest', typed='n\n')
        self.assertEqual(status, 1)
        self.assertIn(f'its name in [index], [calendar] of {self.services}', out)
        self.assertIn('its socket at the shared service index    nobby-service@index.service is restarted: a call of another agent that is in progress at that service is ended', out)
        self.assertIn(f'its 2 lines in [standing] of {self.approvals}: digest.send, digest.delete', out)
        self.assertEqual((self.read(self.services), self.read(self.approvals), self.restarted, self.lines(self.asked), self.has('index')), (SERVICES_CONF, APPROVALS_CONF, [], [], True))

    def test_the_preview_has_the_new_text_of_each_file_in_its_hash_and_a_file_changed_since_is_refused_before_the_agent_is_stopped(self):
        status, doc = self.doc('--preview')
        a, u = doc['authority'], doc['unit']
        self.assertEqual((status, a['status'], a['services'], a['sockets'], a['standing']), (0, 'ok', ['index', 'calendar'], ['calendar', 'index'], ['digest.send', 'digest.delete']))
        self.assertEqual(a['restarts'], ['nobby-service@calendar.service', 'nobby-service@index.service'])
        self.assertEqual((a['services_path'], a['standing_path']), (self.services, self.approvals))
        self.assertNotIn('digest ', a['services_text']); self.assertNotIn('digest.send', a['standing_text']); self.assertIn('digest2.send', a['standing_text'])
        self.assertEqual([e['effect'] for e in doc['effects']['effects']], ['stop', 'stop', 'revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'delete', 'daemon_reload'])
        files = [(u['path'], u['text']), (u['timer_path'], u['timer_text']), (a['services_path'], a['services_text']), (a['standing_path'], a['standing_text'])]
        sha = doc['deletes']['sha256']
        self.assertEqual(sha, change.plan('remove', files=files, deletes=[d['path'] for d in doc['deletes']['paths']], effects=doc['effects']['effects'], purge=False))
        self.assertEqual((self.read(self.services), self.restarted, self.lines(self.asked)), (SERVICES_CONF, [], []))
        with open(self.services, 'a') as f: f.write('[archive]\nagents = digest\n')            # the owner serves it at one more service after the preview
        status, doc = self.doc('--yes', '--expect', sha)
        self.assertEqual((status, doc['error']['code'], self.lines(self.asked), os.path.lexists(self.unit)), (1, 'preview_changed', [], True))
        self.assertIn('[archive]\nagents = digest\n', self.read(self.services))

    def test_the_hash_is_over_what_would_be_written_so_a_changed_value_of_a_removed_line_is_accepted_and_a_changed_kept_line_is_not(self):
        # docs/design/agent-removal.md, "--preview, --expect and --json": the hash is not over the text approvals.conf has before the change.
        _, doc = self.doc('--preview'); sha = doc['deletes']['sha256']
        with open(self.approvals, 'w') as f: f.write(APPROVALS_CONF.replace('mail.send = approve', 'mail.send = deny'))      # a line that stays: another file would be written
        status, refused = self.doc('--yes', '--expect', sha)
        self.assertEqual((status, refused['error']['code'], os.path.lexists(self.unit)), (1, 'preview_changed', True))
        with open(self.approvals, 'w') as f: f.write(APPROVALS_CONF.replace('digest.send = approve', 'digest.send = deny'))  # a line that is taken out: the same file is written
        status, done = self.doc('--yes', '--expect', sha)
        self.assertEqual((status, os.path.lexists(self.unit)), (0, False))
        self.assertEqual(self.read(self.approvals), APPROVALS_CONF.replace('digest.send = approve\ndigest.delete = deny\n', ''))

    def test_a_file_that_does_not_parse_is_refused_before_anything_is_stopped_or_revoked(self):
        for path in (self.services, self.approvals):
            was = self.read(path)
            with open(path, 'a') as f: f.write('not a line of the format\n')
            status, out, err = self.agent('remove', 'digest', '--yes')
            self.assertEqual((status, out, self.lines(self.asked), self.restarted, os.path.lexists(self.unit), self.has('index')), (1, '', [], [], True, True), path)
            self.assertIn(f'{path}, line', err); self.assertIn('Nothing was changed.', err)
            with open(path, 'w') as f: f.write(was)

    def test_a_shared_service_that_is_not_running_is_not_started_and_the_socket_and_its_directory_are_removed(self):
        self.units['nobby-service@calendar.service'] = 'inactive'
        status, out, _ = self.agent('remove', 'digest', typed='y\n')
        self.assertEqual((status, self.restarted, self.has('calendar'), self.has('index')), (0, ['nobby-service@index.service'], False, False))
        self.assertIn('its socket at the shared service calendar    nobby-service@calendar.service is not running', out)

    def test_a_socket_at_a_service_whose_section_does_not_name_the_agent_is_found_and_ended(self):
        # What an earlier removal left when it took the name out of services.conf and was interrupted before the restart.
        with open(self.services, 'w') as f: f.write('[index]\nagents = mail\n')
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.restarted, self.has('index'), self.has('calendar')), (0, ['nobby-service@calendar.service', 'nobby-service@index.service'], False, False))
        self.assertEqual((doc['result']['services_revoked'], self.read(self.services)), ([], '[index]\nagents = mail\n'))

    def test_a_socket_that_is_still_there_after_the_restart_fails_the_step_the_agent_keeps_its_unit_and_a_repeat_removes_it(self):
        works = self.restart; self.restart = lambda name: None                     # the service starts and still has the directory
        status, doc = self.doc('--yes')
        self.assertEqual(status, 1)
        self.assertEqual(self.steps(doc), [('telemetry_off', 'done'), ('stop', 'done'), ('revoke_tokens', 'done'), ('revoke_services', 'done'), ('stop_serving', 'failed'),
                                           ('revoke_standing', 'not_attempted'), ('retire_approvals', 'not_attempted'), ('stop_mounts', 'not_attempted'), ('delete', 'not_attempted'), ('daemon_reload', 'not_attempted')])
        message = [s['message'] for s in doc['result']['steps'] if s['status'] == 'failed'][0]
        self.assertIn(os.path.join(self.run, 'calendar', 'digest'), message)
        self.assertEqual((os.path.lexists(self.unit), self.read(self.approvals)), (True, APPROVALS_CONF))          # no later step ran
        self.assertNotIn('digest', self.read(self.services))                                                      # the step before it is not reverted
        self.assertIn('sudo nobby remove digest', '\n'.join(doc['result']['output']))
        self.restart = works
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.steps(doc), os.path.lexists(self.unit), self.has('index'), self.has('calendar')), (0, [(s, 'done') for s in self.STEPS], False, False, False))
        self.assertNotIn('digest.send', self.read(self.approvals))

    def test_a_service_whose_state_is_neither_active_nor_stopped_fails_the_step_and_its_socket_is_not_removed(self):
        self.units['nobby-service@index.service'] = 'activating'                  # it is starting: a process of it may serve the agent
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.restarted, self.has('index'), os.path.lexists(self.unit)), (1, ['nobby-service@calendar.service'], True, True))
        self.assertEqual([s for s in self.steps(doc) if s[1] == 'failed'], [('stop_serving', 'failed')])
        message = [s['message'] for s in doc['result']['steps'] if s['status'] == 'failed'][0]
        self.assertEqual(message, f'nobby-service@index.service is activating, so it is not known whether a process of it serves the agent. Its socket there was not removed: '
                                  f'{os.path.join(self.run, "index", "digest")}. The unit, the code and the state of the agent were not removed.')
        self.assertIn('sudo nobby remove digest', '\n'.join(doc['result']['output']))
        self.units['nobby-service@index.service'] = 'active'                      # it has started: a repeat finishes
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.has('index'), os.path.lexists(self.unit)), (0, False, False))

    def test_a_service_that_became_active_after_the_removal_was_shown_is_not_restarted_and_the_step_fails(self):
        # The second outside review: index was starting when the list was shown, which named the restart of calendar only.
        self.units['nobby-service@index.service'] = 'activating'
        was = self.restart
        def then(name): was(name); self.units['nobby-service@index.service'] = 'active'       # index finishes starting while calendar is restarted
        self.restart = then
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertIn('its socket at the shared service index    nobby-service@index.service is activating: if it is active and still has that socket when that step runs, the removal stops there, '
                      'because a restart of it is not in this list', out)
        self.assertEqual((status, self.restarted, self.has('index'), os.path.lexists(self.unit)), (1, ['nobby-service@calendar.service'], True, True))
        self.assertIn(f'nobby-service@index.service is active now and was not when this removal was shown, so its restart, which ends a call of another agent in progress there, '
                      f'was not in what was confirmed. It was not restarted, and the socket there was not removed: {os.path.join(self.run, "index", "digest")}. '
                      f'The unit, the code and the state of the agent were not removed.', out)
        self.restart = was                                                        # the repeat shows index in its list, and restarts it
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.restarted, self.has('index'), os.path.lexists(self.unit)), (0, ['nobby-service@calendar.service', 'nobby-service@index.service'], False, False))
        self.assertEqual(doc['result']['services_restarted'], ['nobby-service@index.service'])

    def test_a_preview_made_while_a_service_was_starting_is_refused_once_it_is_active(self):
        self.units['nobby-service@index.service'] = 'activating'
        _, doc = self.doc('--preview')
        self.assertEqual(doc['authority']['restarts'], ['nobby-service@calendar.service'])
        self.units['nobby-service@index.service'] = 'active'
        status, refused = self.doc('--yes', '--expect', doc['deletes']['sha256'])
        self.assertEqual((status, refused['error']['code'], self.restarted, os.path.lexists(self.unit)), (1, 'preview_changed', [], True))

    def test_the_result_names_the_services_that_were_restarted_and_not_those_of_the_plan(self):
        from nobby_harness import config
        rewrite = config.rewrite; self.addCleanup(setattr, config, 'rewrite', rewrite)
        def stops(*a, **k):                                                       # calendar stops after the plan, before the step
            self.units['nobby-service@calendar.service'] = 'inactive'; return rewrite(*a, **k)
        config.rewrite = stops
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.restarted, self.has('calendar'), self.has('index')), (0, ['nobby-service@index.service'], False, False))
        self.assertEqual(doc['result']['services_restarted'], ['nobby-service@index.service'])
        self.assertIn('Restarted, so that it stops serving the agent: nobby-service@index.service.', '\n'.join(doc['result']['output']))

    def test_a_service_that_is_not_active_after_its_restart_is_stated_its_socket_is_removed_and_the_exit_status_is_1(self):
        def stops(name): self.units[f'nobby-service@{name}.service'] = 'failed'
        self.restart = stops
        status, doc = self.doc('--yes')
        self.assertEqual((status, [s for s in self.steps(doc) if s[1] != 'done'], os.path.lexists(self.unit), self.has('index'), self.has('calendar')), (1, [], False, False, False))
        self.assertEqual(doc['result']['services_not_active'], ['nobby-service@calendar.service', 'nobby-service@index.service'])
        self.assertIn('Not active after the restart', [s['message'] for s in doc['result']['steps'] if s['step'] == 'stop_serving'][0])
        self.assertIn('Not active after their restart: nobby-service@calendar.service, nobby-service@index.service.', '\n'.join(doc['result']['output']))

    def test_a_file_that_cannot_be_replaced_fails_its_step_and_the_agent_keeps_its_unit(self):
        from nobby_harness import config
        kept = config.rewrite; self.addCleanup(setattr, config, 'rewrite', kept)
        def fails(path, new, was):
            if path == self.approvals: raise config.ConfigError(f'{path}: cannot be replaced (Read-only file system); it is unchanged')
            return kept(path, new, was)
        config.rewrite = fails
        status, doc = self.doc('--yes')
        self.assertEqual((status, [s for s in self.steps(doc) if s[1] != 'done']), (1, [('revoke_standing', 'failed'), ('retire_approvals', 'not_attempted'), ('stop_mounts', 'not_attempted'), ('delete', 'not_attempted'), ('daemon_reload', 'not_attempted')]))
        self.assertEqual((os.path.lexists(self.unit), self.read(self.approvals), self.has('index')), (True, APPROVALS_CONF, False))

    def test_a_file_this_user_cannot_read_makes_the_section_unavailable_in_a_preview_and_is_refused_in_an_apply(self):
        kept = self.removal._text; self.addCleanup(setattr, self.removal, '_text', kept)
        def closed(path): raise PermissionError(13, 'Permission denied', path)
        self.removal._text = closed
        status, doc = self.doc('--preview')
        self.assertEqual((status, doc['status'], doc['authority']['status'], doc['authority']['reason'], doc['authority']['services']), (0, 'partial', 'unavailable', 'permission_denied', None))
        status, out, err = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.lines(self.asked), os.path.lexists(self.unit)), (1, [], True))
        self.assertIn(f'{self.services} cannot be read by this user', err); self.assertIn('Run it as root.', err)

    def test_an_agent_that_no_file_names_and_a_machine_with_neither_file_are_removed_with_no_restart(self):
        for path in (self.services, self.approvals): os.unlink(path)
        shutil.rmtree(self.run)
        status, doc = self.doc('--yes')
        self.assertEqual((status, self.steps(doc), self.restarted, os.path.lexists(self.unit)), (0, [(s, 'done') for s in self.STEPS], [], False))
        self.assertEqual([e['effect'] for e in json.loads(self.agent('new', 'digest', '--no-run') and self.agent('remove', 'digest', '--preview', '--json')[1])['effects']['effects']],
                         ['stop', 'stop', 'revoke_tokens', 'delete', 'daemon_reload'])

class RemoveNameOnly(Authority):
    """nobby remove NAME for a name with no unit, no timer and no code that something still names (docs/design/agent-removal.md,
    "A name with authority and no agent unit"): what release 0.8.6.1 or earlier left on a host."""
    ONLY = ('revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals')

    def setUp(self):
        super().setUp()
        from nobby_harness import key_proxy, paths
        self.assertFalse(os.path.lexists(os.path.join(TOP, 'units', 'agent-mail.service')))        # no agent "mail" was ever made here
        self.addCleanup(setattr, paths, 'APPROVALS', paths.APPROVALS); paths.APPROVALS = os.path.join(TOP, 'harness', 'approvals')
        self.records = os.path.join(paths.APPROVALS, 'mail'); os.makedirs(os.path.join(self.records, 'decisions'))
        self.tokens = key_proxy.tokens_file(); os.makedirs(os.path.dirname(self.tokens), exist_ok=True)
        key_proxy.issue(self.tokens, 'mail'); key_proxy.issue(self.tokens, 'digest')
        self.known = lambda: sorted(key_proxy.known(self.tokens).values())
        self.restart = lambda name: shutil.rmtree(os.path.join(self.run, name, 'mail'))
        with open(self.asked, 'w'): pass
    def named(self, *argv):
        status, out, _ = self.agent('remove', 'mail', *argv, '--json')
        return status, json.loads(out)

    def test_what_names_it_is_removed_each_step_is_reported_and_nothing_is_stopped_deleted_or_reloaded(self):
        status, doc = self.named('--yes')
        self.assertEqual((status, self.steps(doc)), (0, [(s, 'done') for s in self.ONLY]))
        self.assertEqual((self.read(self.services), self.read(self.approvals)), (SERVICES_CONF.replace('mail digest', 'digest'), APPROVALS_CONF.replace('mail.send = approve\n', '')))
        self.assertEqual((self.restarted, self.has('index', 'mail'), self.has('index'), self.known(), os.path.lexists(self.records)), (['nobby-service@index.service'], False, True, ['digest'], False))
        self.assertEqual(self.lines(self.asked), [])                                    # no stop, no daemon-reload, no reset-failed
        r = doc['result']
        self.assertEqual((r['tokens_revoked'], r['services_revoked'], r['standing_revoked'], os.path.basename(r['approvals_retired']).split('.')[0]), (1, ['index'], ['mail.send'], 'mail'))
        self.assertIn('Removed what named "mail".', r['output']); self.assertTrue(os.path.lexists(self.unit))             # the agent digest is not touched

    def test_the_list_says_there_is_no_agent_of_that_name_and_a_no_changes_nothing(self):
        status, out, _ = self.agent('remove', 'mail', typed='n\n')
        self.assertEqual(status, 1)
        self.assertIn('There is no agent "mail"', out); self.assertIn('This removes what still names it:', out)
        self.assertIn('  its 1 token of the key proxy', out); self.assertIn(f'its name in [index] of {self.services}', out)
        self.assertEqual((self.read(self.services), self.known(), os.path.lexists(self.records), self.restarted), (SERVICES_CONF, ['digest', 'mail'], True, []))

    def test_the_plan_has_no_stop_and_no_delete_and_expect_applies_it(self):
        status, doc = self.named('--preview')
        self.assertEqual((status, [e['effect'] for e in doc['effects']['effects']], doc['deletes']['paths'], doc['unit']['path']),
                         (0, ['revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals'], [], None))
        a = doc['authority']
        self.assertEqual(doc['deletes']['sha256'], change.plan('remove', files=[(a['services_path'], a['services_text']), (a['standing_path'], a['standing_text'])], deletes=[],
                                                               effects=doc['effects']['effects'], purge=False, no_unit=True))
        status, done = self.named('--yes', '--expect', doc['deletes']['sha256'])
        self.assertEqual((status, self.steps(done), self.known()), (0, [(s, 'done') for s in self.ONLY], ['digest']))

    def test_a_step_that_fails_leaves_the_later_ones_not_attempted_and_a_repeat_finishes(self):
        works = self.restart; self.restart = lambda name: None
        status, doc = self.named('--yes')
        self.assertEqual((status, self.steps(doc)), (1, [('revoke_tokens', 'done'), ('revoke_services', 'done'), ('stop_serving', 'failed'), ('revoke_standing', 'not_attempted'), ('retire_approvals', 'not_attempted')]))
        self.assertEqual((self.read(self.approvals), os.path.lexists(self.records)), (APPROVALS_CONF, True))
        self.restart = works
        status, doc = self.named('--yes')                                               # found by its socket directory: no section names it now
        self.assertEqual((status, self.steps(doc), self.has('index', 'mail'), os.path.lexists(self.records)), (0, [(s, 'done') for s in self.ONLY], False, False))

    def test_a_service_that_became_active_after_the_list_was_shown_is_not_restarted_for_a_name_either(self):
        self.units['nobby-service@index.service'] = 'activating'
        from nobby_harness import config
        rewrite = config.rewrite; self.addCleanup(setattr, config, 'rewrite', rewrite)
        def starts(*a, **k):                                                              # index finishes starting after the plan, before the step
            self.units['nobby-service@index.service'] = 'active'; return rewrite(*a, **k)
        config.rewrite = starts
        status, doc = self.named('--yes')
        self.assertEqual((status, self.restarted, self.has('index', 'mail')), (1, [], True))
        message = [s['message'] for s in doc['result']['steps'] if s['status'] == 'failed'][0]
        self.assertTrue(message.startswith('nobby-service@index.service is active now and was not when this removal was shown'), message)

    def test_purge_deletes_its_approval_records_and_a_name_that_nothing_names_is_refused_as_before(self):
        status, doc = self.named('--purge', '--yes')
        self.assertEqual((status, doc['result']['approvals_retired'], os.path.lexists(self.records)), (0, None, False))
        status, out, err = self.agent('remove', 'mail', '--yes')
        self.assertEqual((status, out), (1, '')); self.assertIn('there is no agent "mail"', err); self.assertIn('no shared service, rule of [standing], approval record or key proxy token of that name', err)

class NameStillNamed(Authority):
    """nobby new and nobby adopt refuse a name that something outside an agent unit still names (docs/design/agent-removal.md,
    decision 9). `mail` has no unit here; services.conf, [standing] and a socket directory name it."""
    def setUp(self):
        super().setUp()
        from nobby_harness import paths
        self.addCleanup(setattr, paths, 'APPROVALS', paths.APPROVALS); paths.APPROVALS = os.path.join(TOP, 'harness', 'approvals')
        self.records_root = paths.APPROVALS; os.makedirs(os.path.join(paths.APPROVALS, 'mail', 'decisions'))
        self.restart = lambda name: shutil.rmtree(os.path.join(self.run, name, 'mail'))
        self.mail = os.path.join(TOP, 'units', 'agent-mail.service')
        self.work = os.path.join(TOP, 'work'); os.makedirs(self.work)
        with open(os.path.join(self.work, 'run.sh'), 'w') as f: f.write('echo ran\n')
        with open(self.made_users, 'a'): pass
        self.before = self.lines(self.made_users)

    def test_new_names_each_thing_found_and_the_command_that_removes_them_and_writes_nothing(self):
        status, out, err = self.agent('new', 'mail', '--no-run')
        self.assertEqual((status, out, os.path.lexists(self.mail), os.path.lexists(os.path.join(self.code, 'mail')), self.lines(self.made_users)), (1, '', False, False, self.before))
        for found in (f'[index] of {self.services}', f'mail.send in [standing] of {self.approvals}', 'the approval records in ', f'the socket directory {os.path.join(self.run, "index", "mail")}', 'sudo nobby remove mail'):
            self.assertIn(found, err)

    def test_adopt_refuses_it_in_a_preview_too(self):
        argv = ('adopt', 'mail', '--copy', '--code', self.work, '--no-model', '--yes', '--', '/bin/sh', os.path.join(self.work, 'run.sh'))
        for more in ((), ('--preview',)):
            status, out, err = self.agent(*argv, *more)
            self.assertEqual((status, os.path.lexists(self.mail), self.lines(self.made_users)), (1, False, self.before), more)
            self.assertIn('sudo nobby remove mail', err)

    def test_each_one_alone_is_enough_and_a_name_that_nothing_names_is_made(self):
        self.assertEqual(self.agent('remove', 'mail', '--yes')[0], 0)
        self.assertEqual(self.removal.names('mail'), [])
        for name, leave in (('one', lambda: open(self.services, 'a').write('[archive]\nagents = one\n')),
                            ('two', lambda: open(self.approvals, 'a').write('two.read = deny\n')),
                            ('three', lambda: self.socket('index', 'three')),
                            ('four', lambda: os.makedirs(os.path.join(self.records_root, 'four')))):
            leave()
            status, _, err = self.agent('new', name, '--no-run')
            self.assertEqual((status, len(self.removal.names(name))), (1, 1), name); self.assertIn(f'sudo nobby remove {name}', err)
        status, _, err = self.agent('new', 'mail', '--no-run')
        self.assertEqual((status, err, os.path.lexists(self.mail)), (0, '', True))

    def test_a_file_that_does_not_parse_is_refused_because_whether_it_names_the_agent_is_not_known(self):
        with open(self.approvals, 'a') as f: f.write('not a line of the format\n')
        status, out, err = self.agent('new', 'fresh', '--no-run')
        self.assertEqual((status, os.path.lexists(os.path.join(TOP, 'units', 'agent-fresh.service'))), (1, False))
        self.assertIn(f'{self.approvals}, line', err); self.assertIn('cannot be read until it is corrected', err)

class RemoveApprovals(Base):
    """nobby remove and the agent's approval requests and decisions (docs/design/agent-removal.md, step 7): retired, or
    deleted with --purge. The directories are in a temporary directory."""
    def setUp(self):
        super().setUp()
        from nobby_harness import paths, removal
        self.removal = removal
        self.addCleanup(setattr, paths, 'APPROVALS', paths.APPROVALS); paths.APPROVALS = os.path.join(TOP, 'harness', 'approvals')
        self.agent('new', 'digest', '--no-run')
        with open(self.asked, 'w'): pass
        self.records, self.retired = os.path.join(paths.APPROVALS, 'digest'), paths.APPROVALS + '-removed'
        for kind, file in (('requests', 'a1.json'), ('decisions', 'a1.json')):
            os.makedirs(os.path.join(self.records, kind))
            with open(os.path.join(self.records, kind, file), 'w') as f: f.write(kind)
        os.chmod(os.path.join(self.records, 'requests'), 0o2750)
        os.makedirs(os.path.join(paths.APPROVALS, 'mail', 'decisions'))                 # another agent's
        self.unit = os.path.join(TOP, 'units', 'agent-digest.service')
        self.addCleanup(setattr, removal.time, 'gmtime', removal.time.gmtime); removal.time.gmtime = lambda now=None: time.struct_time((2026, 12, 23, 20, 5, 9, 2, 357, 0))
    def doc(self, *argv):
        status, out, _ = self.agent('remove', 'digest', *argv, '--json')
        return status, json.loads(out)

    def test_its_records_are_moved_whole_to_a_directory_named_with_the_agent_and_the_utc_time_and_its_directory_is_gone(self):
        inode = os.stat(os.path.join(self.records, 'requests')).st_ino
        status, doc = self.doc('--yes')
        to = os.path.join(self.retired, 'digest.20261223T200509Z')
        self.assertEqual((status, doc['result']['approvals_retired'], os.path.lexists(self.records), os.path.lexists(self.unit)), (0, to, False, False))
        self.assertEqual(sorted(os.listdir(to)), ['decisions', 'requests'])
        moved = os.stat(os.path.join(to, 'requests'))
        self.assertEqual((moved.st_ino, stat.S_IMODE(moved.st_mode), self.read(to, 'requests', 'a1.json')), (inode, 0o2750, 'requests'))      # renamed, not copied
        self.assertEqual((stat.S_IMODE(os.stat(self.retired).st_mode), stat.S_IMODE(os.stat(to).st_mode)), (0o700, 0o700))
        self.assertTrue(os.path.isdir(os.path.join(os.path.dirname(self.records), 'mail', 'decisions')))
        self.assertIn(('retire_approvals', 'done'), [(s['step'], s['status']) for s in doc['result']['steps']])
        self.assertIn(f'Its approval requests and decisions are retired: {to}.', '\n'.join(doc['result']['output']))

    def test_a_retired_directory_of_that_name_and_time_is_never_written_into(self):
        for name in ('digest.20261223T200509Z', 'digest.20261223T200509Z-2'):
            os.makedirs(os.path.join(self.retired, name, 'requests'))
            with open(os.path.join(self.retired, name, 'requests', 'earlier.json'), 'w') as f: f.write('of an earlier agent')
        status, doc = self.doc('--yes')
        self.assertEqual((status, doc['result']['approvals_retired']), (0, os.path.join(self.retired, 'digest.20261223T200509Z-3')))
        self.assertEqual(os.listdir(os.path.join(self.retired, 'digest.20261223T200509Z', 'requests')), ['earlier.json'])
        self.assertEqual(os.listdir(os.path.join(self.retired, 'digest.20261223T200509Z-2', 'requests')), ['earlier.json'])

    def test_purge_deletes_its_records_lists_them_before_the_question_and_leaves_what_an_earlier_removal_retired(self):
        earlier = os.path.join(self.retired, 'digest.20260101T000000Z'); os.makedirs(earlier)
        status, out, _ = self.agent('remove', 'digest', '--purge', typed='n\n')
        self.assertEqual((status, os.path.isdir(self.records)), (1, True))
        self.assertIn(f'  {self.records}/    its approval requests and decisions', out); self.assertNotIn('It retires', out)
        status, doc = self.doc('--purge', '--yes')
        self.assertEqual((status, doc['result']['approvals_retired'], os.path.lexists(self.records), os.listdir(self.retired)), (0, None, False, ['digest.20260101T000000Z']))

    def test_the_list_and_the_preview_state_the_retirement_and_the_effect_is_in_the_plan(self):
        status, out, _ = self.agent('remove', 'digest', typed='n\n')
        self.assertIn(f'It retires its approval requests and decisions, which --purge deletes: {self.records}/ is moved to', out)
        self.assertIn(f'{self.retired}/digest.<UTC time>, where no command and no service reads it.', out)
        status, doc = self.doc('--preview')
        self.assertEqual((doc['approvals'], {'effect': 'retire_approvals', 'detail': self.records} in doc['effects']['effects'], os.path.lexists(self.retired)),
                         ({'status': 'ok', 'path': self.records, 'retired_to': self.retired}, True, False))
        purged = self.doc('--purge', '--preview')[1]
        self.assertEqual(purged['approvals']['retired_to'], None); self.assertIn(self.records, [d['path'] for d in purged['deletes']['paths']])
        shutil.rmtree(self.records)
        self.assertEqual((self.doc('--preview')[1]['approvals']['path'], [e['effect'] for e in self.doc('--preview')[1]['effects']['effects']]), (None, ['stop', 'stop', 'revoke_tokens', 'delete', 'daemon_reload']))

    def test_records_that_cannot_be_retired_are_refused_before_the_agent_is_stopped(self):
        with open(self.retired, 'w'): pass                                           # a file where the retired location is
        status, out, err = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.lines(self.asked), os.path.lexists(self.unit), os.path.isdir(self.records)), (1, [], True, True))
        self.assertIn(f'{self.retired} is not a directory', err); self.assertIn('Nothing was changed.', err)
        os.unlink(self.retired)
        kept = os.stat; self.addCleanup(setattr, os, 'stat', kept)
        class Other:
            def __init__(self, st): self.st = st
            def __getattr__(self, name): return self.st.st_dev + 1 if name == 'st_dev' else getattr(self.st, name)
        os.stat = lambda path, *a, **k: Other(kept(path, *a, **k)) if path == os.path.dirname(self.retired) else kept(path, *a, **k)
        status, out, err = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.lines(self.asked), os.path.isdir(self.records)), (1, [], True)); self.assertIn('is on another filesystem', err)

    def test_a_rename_that_fails_fails_the_step_what_was_not_moved_stays_and_the_agent_keeps_its_unit(self):
        kept = os.rename; self.addCleanup(setattr, os, 'rename', kept)
        def fails(a, b):
            if a.endswith('/requests'): raise PermissionError(1, 'Operation not permitted', a)
            return kept(a, b)
        os.rename = fails
        status, doc = self.doc('--yes')
        not_done = [(s['step'], s['status']) for s in doc['result']['steps'] if s['status'] != 'done']
        self.assertEqual((status, not_done), (1, [('retire_approvals', 'failed'), ('stop_mounts', 'not_attempted'), ('delete', 'not_attempted'), ('daemon_reload', 'not_attempted')]))
        self.assertEqual((os.listdir(self.records), os.listdir(os.path.join(self.retired, 'digest.20261223T200509Z')), os.path.lexists(self.unit)), (['requests'], ['decisions'], True))
        os.rename = kept
        status, doc = self.doc('--yes')                                               # the repeat retires the rest, beside the first
        self.assertEqual((status, doc['result']['approvals_retired'], os.path.lexists(self.records), os.path.lexists(self.unit)), (0, os.path.join(self.retired, 'digest.20261223T200509Z-2'), False, False))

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

    # --preview, --expect and --json (nobby_harness/change.py).
    def test_preview_lists_what_remove_deletes_and_removes_nothing(self):
        status, out, err = self.agent('remove', 'digest', '--preview')
        self.assertEqual((status, err, self.there()), (0, '', [True] * 5))
        self.assertIn('This removes the agent "digest"', out); self.assertNotIn('Remove it?', out); self.assertEqual(self.lines(self.asked), [])

    def test_the_preview_document_has_the_paths_their_sha256_and_what_is_kept(self):
        status, out, _ = self.agent('remove', 'digest', '--preview', '--json')
        doc = json.loads(out)
        deleted = [d['path'] for d in doc['deletes']['paths']]
        self.assertEqual((status, doc['status'], doc['command'], self.there()), (0, 'ok', 'remove', [True] * 5))
        self.assertEqual(set(deleted), set(self.all[:3])); u = doc['unit']
        self.assertEqual(doc['deletes']['sha256'], change.plan('remove', files=[(u[k], u[t]) for k, t in (('path', 'text'), ('timer_path', 'timer_text')) if u[k]], deletes=deleted, effects=doc['effects']['effects'], purge=False))
        self.assertEqual(u['text'], self.read(u['path']))
        self.assertEqual({k['path'] for k in doc['keeps']['paths']}, set(self.all[3:]))
        self.assertEqual(doc['tokens'], {'status': 'ok', 'count': 0})
        purged = json.loads(self.agent('remove', 'digest', '--purge', '--preview', '--json')[1])
        self.assertNotEqual(purged['deletes']['sha256'], doc['deletes']['sha256']); self.assertEqual(len(purged['deletes']['paths']), 5)

    def test_a_unit_or_timer_that_changed_since_the_preview_is_another_agent_and_is_not_removed(self):
        # Through commit e8f9006 the hash covered the paths and effects, which a changed unit leaves the same.
        doc = json.loads(self.agent('remove', 'digest', '--preview', '--json')[1]); sha = doc['deletes']['sha256']
        for file in (doc['unit']['path'], doc['unit']['timer_path']):
            if not file: continue
            was = self.read(file)
            with open(file, 'a') as f: f.write('# changed by its owner after the preview\n')
            asked = len(self.lines(self.asked))
            status, out, _ = self.agent('remove', 'digest', '--yes', '--expect', sha, '--json')
            self.assertEqual((status, json.loads(out)['error']['code'], self.there(), len(self.lines(self.asked))), (1, 'preview_changed', [True] * 5, asked), file)
            with open(file, 'w') as f: f.write(was)
        self.assertEqual(self.agent('remove', 'digest', '--yes', '--expect', sha, '--json')[0], 0)

    def test_when_systemd_does_not_reload_remove_says_so_and_its_status_is_1(self):
        from nobby_harness import systemd_reload
        self.addCleanup(setattr, systemd_reload, 'reload', systemd_reload.reload); systemd_reload.reload = lambda: False
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.there()[:3]), (1, [False, False, False]))
        self.assertIn('Removed the agent "digest".\nsystemctl daemon-reload failed, so systemd still has the removed units loaded. Run:  sudo systemctl daemon-reload\n', out)

    def test_the_result_document_has_the_reload_that_failed(self):
        from nobby_harness import systemd_reload
        self.addCleanup(setattr, systemd_reload, 'reload', systemd_reload.reload); systemd_reload.reload = lambda: False
        status, out, _ = self.agent('remove', 'digest', '--yes', '--json')
        doc = json.loads(out)
        self.assertEqual((status, doc['result']['exit_status']), (1, 1))
        self.assertEqual([(s['step'], s['status'], s['message']) for s in doc['result']['steps'] if s['status'] != 'done'],
                         [('daemon_reload', 'failed', 'systemctl daemon-reload failed, so systemd still has the removed units loaded.')])

    def test_expect_removes_what_was_previewed_and_another_sha256_removes_nothing(self):
        sha = json.loads(self.agent('remove', 'digest', '--preview', '--json')[1])['deletes']['sha256']
        status, out, err = self.agent('remove', 'digest', '--purge', '--yes', '--expect', sha, '--json')
        self.assertEqual((status, json.loads(out)['error']['code'], self.there()), (1, 'preview_changed', [True] * 5))
        status, out, _ = self.agent('remove', 'digest', '--yes', '--expect', sha, '--json')
        doc = json.loads(out)
        self.assertEqual((status, doc['status'], self.there()), (0, 'ok', [False, False, False, True, True]))
        self.assertEqual([(s['step'], s['status']) for s in doc['result']['steps']], [(step, 'done') for step in ('telemetry_off', 'stop', 'revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals', 'stop_mounts', 'delete', 'daemon_reload')])

    def test_a_tokens_file_this_user_cannot_read_makes_the_tokens_section_unavailable_and_is_not_reported_as_no_token(self):
        # Issue 116. key_proxy.known() itself is called: only open() is replaced, and fails with EACCES as it does for
        # a user who is not root, whose tokens file is in a directory of mode 0700 that the key proxy's user owns.
        from nobby_harness import key_proxy
        os.makedirs(key_proxy.STATE, exist_ok=True); self.addCleanup(shutil.rmtree, key_proxy.STATE, True)
        key_proxy.issue(key_proxy.tokens_file(), 'digest', service='hosted')
        self.assertEqual(json.loads(self.agent('remove', 'digest', '--preview', '--json')[1])['tokens'], {'status': 'ok', 'count': 1})
        def closed(path, *a, **k):
            if path == key_proxy.tokens_file(): raise PermissionError(13, 'Permission denied', path)
            return open(path, *a, **k)
        key_proxy.open = closed; self.addCleanup(lambda: vars(key_proxy).pop('open', None))
        status, out, _ = self.agent('remove', 'digest', '--preview', '--json')
        doc = json.loads(out)
        self.assertEqual((status, doc['status'], doc['tokens']), (0, 'partial', {'status': 'unavailable', 'reason': 'permission_denied', 'count': None}))
        text = self.agent('remove', 'digest', '--preview')[1]
        self.assertIn('its tokens of the key proxy, when it has any    their number is not readable without root', text)
        # What every other caller gets from such a file is unchanged: no token, and no exception.
        self.assertEqual((key_proxy.known(key_proxy.tokens_file()), key_proxy.made_for(key_proxy.tokens_file())), ({}, {}))

    def test_json_without_yes_or_preview_is_a_wrong_command_line(self):
        self.assertEqual(self.agent('remove', 'digest', '--json')[0], 2); self.assertEqual(self.there(), [True] * 5)

    def test_it_lists_what_it_will_revoke_and_removes_nothing_without_a_yes(self):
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

    # The agent's Unix user is never deleted (docs/design/agent-identity.md, decision 17).
    def record(self): return os.path.join(self.sysusers, '_nobby-agent-digest.conf')

    def test_its_user_and_the_users_file_are_left_with_and_without_purge_and_it_says_so(self):
        for flags in ((), ('--purge',)):
            self.agent('new', 'digest', '--no-run')
            status, out, err = self.agent('remove', 'digest', '--yes', *flags)
            self.assertEqual((status, err, self.lines(self.deleted), os.path.isfile(self.record())), (0, '', [], True), flags)
            self.assertIn('It leaves the user _nobby-agent-digest, with or without --purge. The harness never deletes a user: the next user\n'
                          'created would be given its UID, and would own every file it left.\n', out.split('Removed')[0])

    def test_a_new_agent_of_the_same_name_gets_the_user_again(self):
        self.agent('remove', 'digest', '--purge', '--yes')
        made = self.lines(self.made_users)
        status, out, err = self.agent('new', 'digest', '--no-run')
        self.assertEqual((status, err, self.lines(self.made_users)), (0, '', made))        # systemd-sysusers was not run again
        self.assertIn('User=_nobby-agent-digest\n', self.read(self.units, 'agent-digest.service'))

    def test_nothing_is_said_of_a_user_the_owner_gave_or_of_the_shared_one(self):
        self.people['svc-bot'] = (1601, 1888, 'bots')
        for user in ('svc-bot', 'nobby-agents'):
            self.agent('new', 'mine', '--no-run', '--user', user)
            status, out, _ = self.agent('remove', 'mine', '--purge', '--yes')
            self.assertEqual((status, self.lines(self.deleted)), (0, []), user)
            self.assertNotIn('It leaves the user', out)

    def test_the_timer_is_stopped_and_disabled_and_the_agent_stopped_before_anything_goes_and_systemd_is_told_after(self):
        self.agent('remove', 'digest', '--yes')
        self.assertEqual(self.lines(self.asked), ['disable --now agent-digest.timer', 'stop agent-digest.service', 'daemon-reload',
                                                  'reset-failed agent-digest.service', 'reset-failed agent-digest.timer'])

    def test_a_unit_that_had_failed_is_reset_after_its_file_is_removed_so_systemd_does_not_list_it_as_failed(self):
        self.agent('remove', 'digest', '--purge', '--yes')
        asked = self.lines(self.asked)
        self.assertEqual(asked[asked.index('daemon-reload') + 1:], ['reset-failed agent-digest.service', 'reset-failed agent-digest.timer'])

    def test_purge_takes_the_settings_and_the_state_too(self):
        status, out, _ = self.agent('remove', '--purge', 'digest', typed='yes\n')
        self.assertEqual((status, self.there()), (0, [False] * 5)); self.assertNotIn('and leaves', out)

    def test_yes_asks_nothing(self):
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.there()[:3]), (0, [False] * 3)); self.assertNotIn('[y/N]', out)

    def test_a_model_service_and_a_secret_are_never_touched_and_the_items_the_unit_held_are_named(self):
        item = os.path.join(ETC, 'private', 'model-hosted')
        with open(item, 'w') as f: f.write('k\n')
        _, out, _ = self.agent('remove', 'digest', '--purge', '--yes')
        self.assertTrue(os.path.exists(item)); self.assertTrue(os.path.exists(os.path.join(ETC, 'models', 'hosted.conf')))
        self.assertIn(f'was granted these secrets, which are left in {ETC}/private: model-hosted.', out)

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

    def test_a_name_the_harness_uses_for_its_own_directories_is_refused_so_that_purge_can_never_take_the_secrets(self):
        item = os.path.join(ETC, 'private', 'model-hosted')
        with open(item, 'w') as f: f.write('k\n')
        os.makedirs(os.path.join(TOP, 'state', 'harness'))
        os.makedirs(os.path.join(ETC, 'hosts')); other = os.path.join(ETC, 'hosts', 'another-agent.conf')
        with open(other, 'w') as f: f.write('[hosts]\naddress = 127.0.1.2\nnames = example.com\n')
        for name in ('private', 'models', 'hosts', 'harness'):
            for argv in (['remove', name, '--purge', '--yes'], ['new', name, '--no-run'], ['adopt', name, '--yes', '--no-run', '--', '/bin/true']):
                status, out, err = self.agent(*argv)
                self.assertEqual((status, out), (2, ''), argv); self.assertIn('a name the harness uses', err)
        self.assertTrue(os.path.exists(item)); self.assertTrue(os.path.exists(os.path.join(ETC, 'models', 'hosted.conf')))
        self.assertTrue(os.path.isdir(os.path.join(TOP, 'state', 'harness')))
        self.assertTrue(os.path.exists(other), 'another agent\'s list of hosts was removed')

    def test_every_directory_the_code_keeps_under_the_configuration_and_state_roots_is_a_name_no_agent_can_have(self):
        import glob, re
        used = set()
        for path in glob.glob(os.path.join(REPO, 'nobby_harness', '*.py')):
            with open(path) as f: used.update(re.findall(r"""paths\.(?:etc|state)\(['"]([a-z0-9-]+)['"]""", f.read()))
        self.assertIn('hosts', used, 'the code is no longer read as this test expects')
        self.assertEqual(used - agent_cli.RESERVED, set(), 'a directory of the harness\'s own that an agent could be named after')
        self.assertIn('harness', agent_cli.RESERVED)        # paths.harness_state(): the usage logs

    def tokens(self, *agents):
        """Give each agent named one token of the key proxy -> (the tokens file, the tokens)."""
        from nobby_harness import key_proxy
        self.assertTrue(key_proxy.STATE.startswith(TOP), 'the tests would write the tokens of this machine')
        os.makedirs(key_proxy.STATE, exist_ok=True)
        return key_proxy.tokens_file(), [key_proxy.issue(key_proxy.tokens_file(), a, service='hosted') for a in agents]

    def test_its_tokens_of_the_key_proxy_are_revoked_and_another_agents_token_stays_good(self):
        from nobby_harness import key_proxy
        path, (mine, second, other) = self.tokens('digest', 'digest', 'digest-two')
        proxy = key_proxy.Proxy([], path)
        self.assertEqual(proxy.agent({'x-api-key': mine})[0], 'digest')
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertEqual(status, 0)
        self.assertIn('its 2 tokens of the key proxy', out.split('Removed the agent')[0])
        self.assertIn('Its 2 tokens of the key proxy were revoked.', out)
        for token in (mine, second):
            with self.assertRaises(key_proxy.Refused) as refused: proxy.agent({'x-api-key': token})
            self.assertEqual((refused.exception.status, refused.exception.kind), (401, 'invalid-token'))
        self.assertEqual(proxy.agent({'x-api-key': other}), ('digest-two', 'hosted'))

    def test_its_tokens_go_without_purge_too_and_stay_when_the_answer_is_not_yes(self):
        from nobby_harness import key_proxy
        path, _ = self.tokens('digest')
        self.agent('remove', 'digest', typed='n\n')
        self.assertEqual(list(key_proxy.known(path).values()), ['digest'])
        self.agent('remove', 'digest', typed='y\n')
        self.assertEqual(key_proxy.known(path), {}); self.assertEqual(self.there()[3:], [True, True])

    def test_when_its_tokens_cannot_be_revoked_nothing_is_removed(self):
        from nobby_harness import key_proxy
        os.makedirs(key_proxy.tokens_file())          # a tokens file that cannot be read or written, for root as well
        status, out, _ = self.agent('remove', 'digest', '--purge', '--yes')
        self.assertEqual((status, self.there()), (1, [True] * 5))
        self.assertIn('Its tokens of the key proxy could not be revoked', out); self.assertIn('Nothing was removed.', out)
        self.assertNotIn('Removed the agent', out)
        os.rmdir(key_proxy.tokens_file())
        self.assertEqual(self.agent('remove', 'digest', '--purge', '--yes')[0], 0)

    def test_an_agent_with_no_token_and_a_machine_with_no_key_proxy_are_removed_as_before(self):
        from nobby_harness import key_proxy
        status, out, _ = self.agent('remove', 'digest', '--yes')                 # no key proxy: no state directory of it at all
        self.assertEqual((status, os.path.exists(key_proxy.STATE)), (0, False)); self.assertNotIn('token', out)
        self.agent('new', 'digest', '--no-run')
        path, (other,) = self.tokens('digest-two')                               # a key proxy, and a token that is another agent's
        before = self.lines(path)
        status, out, _ = self.agent('remove', 'digest', '--yes')
        self.assertEqual((status, self.lines(path)), (0, before)); self.assertNotIn('token', out)

    def test_an_agent_that_is_not_there_is_reported_so_and_nothing_is_asked(self):
        status, out, err = self.agent('remove', 'nothing', typed='y\n')
        self.assertEqual((status, out), (1, '')); self.assertIn('there is no agent "nothing"', err)
        self.assertEqual(self.lines(self.asked), [])

    @unittest.skipIf(os.getuid() == 0, 'root can write anywhere, so being refused cannot be shown')
    def test_without_leave_to_remove_it_says_to_run_as_root_and_asks_nothing(self):
        os.chmod(self.units, 0o500)
        try: status, out, err = self.agent('remove', 'digest', typed='y\n')
        finally: os.chmod(self.units, 0o700)
        self.assertEqual((status, out, self.there()), (1, '', [True] * 5)); self.assertIn('Run it as root', err)

class Adopt(Base):
    """An agent that exists: a program in its own directory, at a path the sandbox hides."""
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(TOP, 'state', 'proj')          # under a root the sandbox hides, as /home is
        os.makedirs(os.path.join(self.proj, 'data'))
        self.run_py = os.path.join(self.proj, 'run.py')
        with open(self.run_py, 'w') as f: f.write('print("mine")\n')
        self.other = os.path.join(TOP, 'other'); os.makedirs(self.other)
        # The files made here are owned by whoever runs the tests, root included. For adopt they are
        # owned by a user 'someone' (1500) in the group 'somegroup' (1501), whose home is not known.
        self.owners = {}                                        # path -> (uid, gid), for the ones that differ
        def fake(real):
            def stat_(path, *a, **k):
                st = real(path, *a, **k); uid, gid = self.owners.get(str(path), (1500, 1501))
                return type('Stat', (), {'st_uid': uid, 'st_gid': gid, 'st_mode': st.st_mode})()
            return stat_
        for name in ('_stat', '_lstat'):
            self.addCleanup(setattr, self.idmap, name, getattr(self.idmap, name)); setattr(self.idmap, name, fake(getattr(self.idmap, name)))
        for name, stand_in in (('_user_name', lambda uid: {1500: 'someone', 0: 'root'}.get(uid, str(uid))), ('_group_name', lambda gid: {1501: 'somegroup'}.get(gid, str(gid))), ('_home_of', lambda uid: None)):
            self.addCleanup(setattr, agent_cli, name, getattr(agent_cli, name)); setattr(agent_cli, name, stand_in)
        self.root = self.idmap.ROOT
        self.command = ['--', '/usr/bin/python3', self.run_py, '--once']
        self.addCleanup(setattr, agent_cli, 'WAIT', agent_cli.WAIT); agent_cli.WAIT = 0
        # adopt resolves one name, a model service's on another machine. Here it resolves nothing.
        self.addCleanup(setattr, agent_cli, '_leads_inside', agent_cli._leads_inside); agent_cli._leads_inside = lambda host: None

    def agent(self, *argv, typed=''):
        # These are tests of the unit, so the network is left open unless a test sets it otherwise. The
        # network has its own tests, in the class Network below.
        if argv[0] == 'adopt' and not {'--network', 'limited', '--network', 'open'} & set(argv[:argv.index('--') if '--' in argv else len(argv)]) and not getattr(self, 'asks_network', False):
            argv = (argv[0], '--network', 'open') + argv[1:]
        return super().agent(*argv, typed=typed)

    def unit(self, name='bot'): return self.read(self.units, f'agent-{name}.service')
    def made(self): return sorted(os.listdir(self.units)), sorted(os.listdir(self.code))

    def test_left_where_it_is_it_runs_as_a_user_of_its_own_with_its_code_directory_added_back_and_no_state_of_the_harness(self):
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        u = self.unit()
        for line in ('User=_nobby-agent-bot\nGroup=_nobby-agent-bot\n', f'WorkingDirectory={self.proj}', 'Environment=NOBBY_AGENT=bot',
                     f'ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n    --ro {ETC}/bot \\\n    --ro {self.proj} \\\n'
                     f'    -- /usr/bin/python3 {self.run_py} --once'):
            self.assertIn(line, u)
        self.assertNotIn('StateDirectory', u)
        # Every user can read the code here, so nothing is mounted for it.
        for word in ('RequiresMountsFor', 'BindPaths', 'TemporaryFileSystem'): self.assertNotIn(word, u)
        self.assertEqual((self.made(), self.mounted), ((['agent-bot.service', 'agent-bot.timer'], []), []))
        self.assertEqual(self.read(self.run_py), 'print("mine")\n')
        self.assertIn('  runs as   _nobby-agent-bot    a user of its own, created for it\n', out)

    def mount(self, n=1, name='bot'): return self.read(self.units, self.idmap.unit(name, n))

    def test_code_its_user_cannot_read_gets_a_mount_unit_that_maps_its_owner_and_the_unit_binds_it(self):
        os.chmod(self.proj, 0o700)
        status, out, err = self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        uid, gid, _ = self.users.resolve('_nobby-agent-bot'); point = f'{self.root}/bot/1'
        m, u = self.mount(), self.unit()
        for line in (f'AssertPathIsDirectory={self.proj}\n', f'What={self.proj}\n', f'Where={point}\n', 'Type=none\n',
                     f'Options=bind,nosuid,nodev,X-mount.idmap=u:1500:{uid}:1 g:1501:{gid}:1\n'): self.assertIn(line, m)
        self.assertNotIn('After=', m)
        self.assertIn(f'[Unit]\nDescription=Agent: bot\n', u); self.assertIn(f'RequiresMountsFor={point}\n', u.split('[Service]')[0])
        self.assertIn(f'BindPaths={point}:{self.proj}\n', u.split('[Service]')[1]); self.assertNotIn('TemporaryFileSystem', u)
        self.assertEqual(self.mounted, [self.idmap.unit('bot', 1)])
        self.assertEqual(os.stat(os.path.join(self.units, self.idmap.unit('bot', 1))).st_mode & 0o777, 0o644)
        self.assertIn(f'  {self.proj}    owned by someone, group somegroup\n', out); self.assertIn(f'  mounts    1, each a systemd mount unit under {self.units}: {self.proj}\n', out)

    def test_a_directory_above_that_its_user_cannot_enter_is_covered_by_an_empty_one(self):
        above = os.path.dirname(self.proj); os.chmod(self.proj, 0o700); os.chmod(above, 0o750); self.addCleanup(os.chmod, above, 0o755)
        self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        self.assertIn(f'TemporaryFileSystem={above}:mode=0755\nBindPaths={self.root}/bot/1:{self.proj}\n', self.unit())

    def test_a_path_it_writes_is_mapped_and_one_inside_a_mapped_directory_gets_no_mount_of_its_own(self):
        os.chmod(self.proj, 0o700)
        self.agent('adopt', 'bot', '--rw', os.path.join(self.proj, 'data'), '--rw', self.other, '--no-model', '--yes', '--no-run', *self.command)
        u = self.unit()
        self.assertIn(f'RequiresMountsFor={self.root}/bot/1 {self.root}/bot/2\n', u)
        self.assertIn(f'BindPaths={self.root}/bot/1:{self.other} {self.root}/bot/2:{self.proj}\n', u)
        self.assertEqual(len(self.mounted), 2); self.assertIn(f'What={self.other}\n', self.mount(1)); self.assertIn(f'What={self.proj}\n', self.mount(2))

    def test_a_file_is_mapped_with_an_assertion_that_it_exists(self):
        os.chmod(self.run_py, 0o600); secret = os.path.join(self.other, 'key'); open(secret, 'w').close(); os.chmod(secret, 0o600)
        self.agent('adopt', 'bot', '--ro', secret, '--no-model', '--yes', '--no-run', *self.command)
        self.assertIn(f'AssertPathExists={secret}\n', self.mount(1)); self.assertIn(f'BindPaths={self.root}/bot/1:{secret}\n', self.unit())

    def test_a_path_root_owns_is_not_mapped_and_rw_for_one_is_refused_with_nothing_written(self):
        os.chmod(self.other, 0o700); self.owners[self.other] = (0, 0)
        status, out, err = self.agent('adopt', 'bot', '--ro', self.other, '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual(status, 0); self.assertNotIn('BindPaths', self.unit())
        status, out, err = self.agent('adopt', 'second', '--rw', self.other, '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual(status, 1); self.assertIn(f'{self.other} is owned by root, and the agent may write it (--rw).', err); self.assertIn('Nothing was written.', err)
        self.assertNotIn('agent-second.service', os.listdir(self.units)); self.assertNotIn(os.path.join(self.sysusers, '_nobby-agent-second.conf'), self.lines(self.made_users))

    def test_entries_with_another_owner_or_group_are_counted_and_named_before_the_question(self):
        os.chmod(self.proj, 0o700); self.owners[self.run_py] = (1500, 27); self.owners[os.path.join(self.proj, 'data')] = (0, 0)
        status, out, _ = self.agent('adopt', 'bot', '--no-model', '--no-run', *self.command, typed='\n' * 6 + 'n\n')
        self.assertEqual(status, 1)
        before = out.split('Write it?')[0]
        self.assertIn('    2 entries there have another owner or group. The agent cannot change them, and it reads one that another user owns only where every user can:\n', before)
        self.assertIn(f'      {self.run_py}\n', before); self.assertIn(f'      {self.proj}/data\n', before)
        self.assertEqual((self.made(), self.mounted, self.lines(self.made_users)), (([], []), [], []))

    def test_when_a_mount_cannot_be_started_the_mount_units_are_removed_and_no_unit_is_written(self):
        os.chmod(self.proj, 0o700); self.idmap.start = lambda names, points=(), *more: (names[0], 'wrong fs type, bad option')
        status, out, err = self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, self.made()), (1, ([], [])))
        self.assertIn('could not be made: wrong fs type, bad option. The filesystem of the path may not support such a mount. The mount units were removed', err)
        self.assertIn('--copy, which runs it from a copy of its code', err); self.assertIn('--user someone, which runs it as the owner of its directories', err)

    def test_with_user_it_runs_as_a_user_that_exists_and_what_that_user_owns_is_not_mapped(self):
        self.people['someone'] = (1500, 1501, 'somegroup'); os.chmod(self.proj, 0o700)
        status, out, err = self.agent('adopt', 'bot', '--user', 'someone', '--rw', os.path.join(self.proj, 'data'), '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        u = self.unit()
        self.assertIn('User=someone\nGroup=somegroup\n', u)
        for word in ('RequiresMountsFor', 'BindPaths', 'Environment=HOME'): self.assertNotIn(word, u)
        self.assertEqual((self.lines(self.made_users), self.mounted), ([], []))
        self.assertIn('  runs as   someone    yours; the harness does not alter it\n', out)

    def test_remove_stops_the_agent_and_then_removes_its_mount_units(self):
        os.chmod(self.proj, 0o700)
        self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        file = os.path.join(self.units, self.idmap.unit('bot', 1)); self.assertTrue(os.path.isfile(file))
        status, out, err = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, err), (0, '')); self.assertFalse(os.path.exists(file))
        self.assertIn(f'  {file}    a mount unit of a directory that is mapped to its user\n', out)
        self.assertTrue(os.path.isfile(self.run_py))                          # its code is where it was

    def test_remove_keeps_the_unit_of_a_mount_that_does_not_stop_removes_the_rest_and_exits_with_1(self):
        # Through release 0.8.5 the unit of such a mount was deleted, and systemd then had a mount and no unit of it (issue 91).
        os.chmod(self.proj, 0o700)
        self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        file = os.path.join(self.units, self.idmap.unit('bot', 1))
        self.addCleanup(setattr, self.idmap, 'mounted', self.idmap.mounted); self.idmap.mounted = lambda point: point == self.idmap.where('bot', 1)
        status, out, _ = self.agent('remove', 'bot', '--yes', '--json')
        doc = json.loads(out); said = '\n'.join(doc['result']['output'])
        self.assertEqual((status, doc['result']['exit_status'], doc['result']['mounts_left']), (1, 1, [file]))
        self.assertTrue(os.path.isfile(file)); self.assertFalse(os.path.exists(os.path.join(self.units, 'agent-bot.service')))
        self.assertIn('Removed the agent "bot".', said)
        self.assertIn(f'1 of its mounts could not be stopped, so its unit is left: {file}.', said); self.assertIn('Once it has ended:  sudo nobby remove bot', said)
        self.assertEqual([(s['step'], s['status']) for s in doc['result']['steps'] if s['status'] != 'done'], [('stop_mounts', 'failed')])
        self.idmap.mounted = lambda point: False                                # the process that kept it has ended: the same command removes the unit
        status, out, err = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, err, os.path.exists(file)), (0, '', False))

    def test_remove_keeps_a_mount_unit_when_whether_its_mount_stopped_cannot_be_read(self):
        os.chmod(self.proj, 0o700)
        self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        file = os.path.join(self.units, self.idmap.unit('bot', 1))
        self.addCleanup(setattr, self.idmap, 'mounted', self.idmap.mounted); self.idmap.mounted = lambda point: None
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, os.path.isfile(file)), (1, True))
        self.assertIn(f'1 of its mount units is left: {file}.', out); self.assertIn('stopped could not be verified', out)
        self.assertIn('A mount unit is removed only when its mount is confirmed gone.', out); self.assertNotIn('could not be stopped, so', out)

    def test_adopt_names_a_mount_unit_that_could_not_be_stopped_after_a_mount_failed(self):
        os.chmod(self.proj, 0o700); self.idmap.start = lambda names, points=(), *more: (names[0], 'wrong fs type, bad option')
        self.addCleanup(setattr, self.idmap, 'mounted', self.idmap.mounted); self.idmap.mounted = lambda point: True
        status, out, err = self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)
        name = self.idmap.unit('bot', 1)
        self.assertEqual(status, 1); self.assertIn(f'These mount units could not be stopped and remain: {name}. No unit was written for the agent.', err)
        self.assertNotIn('The mount units were removed', err); self.assertFalse(os.path.exists(os.path.join(self.units, 'agent-bot.service')))

    def test_copied_it_runs_as_a_user_of_its_own_from_the_copy_and_the_first_one_is_not_touched(self):
        status, out, err = self.agent('adopt', 'bot', '--copy', '--rw', os.path.join(self.proj, 'data'), '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        dest, u = os.path.join(self.code, 'bot'), self.unit()
        self.assertEqual(self.read(dest, 'run.py'), 'print("mine")\n'); self.assertTrue(os.path.isfile(self.run_py))
        for line in ('User=_nobby-agent-bot\nGroup=_nobby-agent-bot\n', 'StateDirectory=nobby-agents/bot', f'WorkingDirectory={dest}',
                     f'    --rw {dest}/data \\\n    -- /usr/bin/python3 {dest}/run.py --once'):
            self.assertIn(line, u)
        self.assertNotIn(self.proj, u.split('ExecStart')[1])
        self.assertEqual(self.lines(self.made_users), [os.path.join(self.sysusers, '_nobby-agent-bot.conf')])
        self.assertIn('  runs as   _nobby-agent-bot    a user of its own, created for it\n', out)
        etc = os.path.join(ETC, 'bot'); gid = self.users.resolve('_nobby-agent-bot')[1]
        self.assertEqual((os.stat(etc).st_mode & 0o777, self.owned), (0o750, [(etc, 0, gid)]))

    def test_copied_with_user_it_runs_as_a_user_that_exists_and_none_is_created(self):
        self.people['svc-bot'] = (1601, 1888, 'bots')
        status, out, err = self.agent('adopt', 'bot', '--copy', '--user', 'svc-bot', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        self.assertIn('User=svc-bot\nGroup=bots\n', self.unit())
        self.assertEqual((self.lines(self.made_users), os.path.exists(self.sysusers)), ([], False))
        self.assertIn('  runs as   svc-bot    yours; the harness does not alter it\n', out)
        self.assertEqual(self.owned, [(os.path.join(ETC, 'bot'), 0, 1888)])
        status, out, err = self.agent('adopt', 'second', '--copy', '--user', 'svc-bot', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual(status, 0)
        self.assertIn('The user svc-bot also runs: bot. The kernel does not separate agents of one user\n', out)

    def test_what_would_stop_the_user_of_a_copied_agent_is_refused_before_anything_is_written(self):
        for argv, reason in ((('adopt', 'a' * 19, '--copy'), '32 characters, and systemd-sysusers accepts 31'),
                             (('adopt', 'bot', '--copy', '--user', 'nobody-here'), 'there is no user "nobody-here" on this machine. Nothing was written.'),
                             (('adopt', 'bot', '--in-place', '--user', 'nobody-here'), 'there is no user "nobody-here" on this machine. Nothing was written.')):
            status, out, err = self.agent(*argv, '--no-model', '--yes', '--no-run', *self.command)
            self.assertEqual(status, 1, argv); self.assertIn(reason, err)
            self.assertEqual((os.listdir(self.units), os.listdir(self.code), self.lines(self.made_users)), ([], [], []), argv)
        self.people['_nobby-agent-bot'] = (1602, 1602, '_nobby-agent-bot')
        status, out, err = self.agent('adopt', 'bot', '--copy', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual(status, 1); self.assertIn('there is a user "_nobby-agent-bot" that the harness did not create', err)

    def test_the_user_of_a_copied_agent_is_created_only_once_the_person_said_yes(self):
        answers = '\n'.join(['', '', '', '', '', 'n']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--copy', '--no-run', *self.command, typed=answers)
        self.assertEqual(status, 1); self.assertIn('Nothing was written.', out)
        self.assertEqual((self.lines(self.made_users), os.path.exists(self.sysusers)), ([], False))
        self.assertIn('User=_nobby-agent-bot\n', out)                          # the unit it was shown names the user it would get

    def test_in_place_its_settings_are_roots_and_its_groups_at_0750(self):
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        etc = os.path.join(ETC, 'bot'); gid = self.users.resolve('_nobby-agent-bot')[1]
        self.assertEqual((self.lines(self.made_users), self.owned), ([os.path.join(self.sysusers, '_nobby-agent-bot.conf')], [(etc, 0, gid)]))
        self.assertEqual(os.stat(etc).st_mode & 0o777, 0o750)

    def test_a_copy_is_made_readable_to_the_service_users_group_and_closed_to_everyone_else(self):
        # Every mode is set here: what a new file or directory gets depends on the machine.
        tool, data = os.path.join(self.proj, 'tool'), os.path.join(self.proj, 'data')
        open(tool, 'w').close()
        for path, mode in ((self.proj, 0o700), (self.run_py, 0o600), (tool, 0o755), (data, 0o777)): os.chmod(path, mode)
        agent_cli._share(self.proj, None, os.getgid())
        modes = [os.stat(p).st_mode & 0o777 for p in (self.proj, self.run_py, tool, data)]
        self.assertEqual(modes, [0o750, 0o640, 0o750, 0o770])

    def test_a_copy_keeps_no_set_user_id_set_group_id_or_sticky_bit(self):
        # chown() clears the first two and the chmod() after it set them again, so a set-user-ID file of the directory
        # copied became one of the copy's new owner: root, for a command run in root's own shell (an outside review of f2be888).
        tool, data = os.path.join(self.proj, 'tool'), os.path.join(self.proj, 'data')
        open(tool, 'w').close()
        for path, mode in ((tool, 0o6755), (data, 0o3777), (self.run_py, 0o4600)): os.chmod(path, mode)
        agent_cli._share(self.proj, None, os.getgid())
        self.assertEqual([oct(os.stat(p).st_mode & 0o7777) for p in (tool, data, self.run_py)], ['0o750', '0o770', '0o640'])

    def test_what_it_reads_comes_before_what_it_writes_and_its_code_directory_is_granted_once(self):
        self.agent('adopt', 'bot', '--in-place', '--rw', os.path.join(self.proj, 'data'), '--ro', self.other, '--ro', self.proj,
                   '--no-model', '--yes', '--no-run', *self.command)
        grants = [l.strip().rstrip('\\').strip() for l in self.unit().splitlines() if l.startswith('    --')]
        self.assertEqual(grants, [f'--ro {ETC}/bot', f'--ro {self.proj}', f'--ro {self.other}', f'--rw {self.proj}/data',
                                  f'-- /usr/bin/python3 {self.run_py} --once'])

    def test_code_the_sandbox_does_not_hide_needs_no_line_of_its_own(self):
        with open(os.path.join(self.other, 'run.sh'), 'w') as f: f.write('#!/bin/sh\n')
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', '--', '/bin/sh', os.path.join(self.other, 'run.sh'))
        self.assertNotIn(f'--ro {self.other}', self.unit()); self.assertIn(f'WorkingDirectory={self.other}', self.unit())

    def test_asked_by_questions_it_shows_the_unit_and_writes_nothing_without_a_yes(self):
        answers = '\n'.join(['', self.other, os.path.join(self.proj, 'data'), '', 'daily', 'n']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', *self.command, typed=answers)
        self.assertEqual((status, self.made()), (1, ([], [])))
        self.assertIn(f'The directory its code is in [{self.proj}]', out); self.assertIn('    User=_nobby-agent-bot', out)
        self.assertIn(f'    --rw {self.proj}/data', out); self.assertIn('Nothing was written.', out)

    def test_on_a_yes_the_unit_and_a_timer_with_the_stated_time_are_written_and_the_agent_is_run_once(self):
        answers = '\n'.join(['', '', '', '', 'Mon..Fri 08:00', 'y']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--copy', *self.command, typed=answers)
        self.assertEqual((status, self.lines(self.ran), self.lines(self.asked)), (0, ['bot'], ['daemon-reload']))
        self.assertIn('OnCalendar=Mon..Fri 08:00', self.read(self.units, 'agent-bot.timer')); self.assertIn('User=_nobby-agent-bot\n', self.unit())
        self.assertIn('still exists', out)

    def test_an_answer_that_names_something_that_is_not_there_is_retried(self):
        answers = '\n'.join(['', '/nowhere/at/all', self.other, '', '', '', 'y']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--no-run', *self.command, typed=answers)
        self.assertEqual(status, 0); self.assertIn('there is no /nowhere/at/all', out); self.assertIn(f'--ro {self.other}', self.unit())

    def test_the_model_service_is_named_to_the_sandbox_and_its_key_granted_so_the_agents_own_client_finds_it(self):
        self.service('hosted', key='model-hosted')
        answers = '\n'.join(['', '', '', '', '', '', 'y']) + '\n'
        self.agent('adopt', 'bot', '--no-run', *self.command, typed=answers)
        self.assertIn('    --model hosted \\\n', self.unit()); self.assertIn(f'LoadCredential=model-hosted:{ETC}/private/model-hosted', self.unit())

    def test_no_model_names_none_and_a_service_that_is_not_there_is_refused(self):
        self.service('hosted')
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        self.assertNotIn('--model', self.unit().split('ExecStart')[1])
        status, _, err = self.agent('adopt', 'bot2', '--in-place', '--model', 'nowhere', '--yes', '--no-run', *self.command)
        self.assertEqual(status, 1); self.assertIn('No model service named "nowhere"', err); self.assertNotIn('agent-bot2.service', os.listdir(self.units))

    def test_yes_alone_takes_what_pressing_enter_would_have_given(self):
        self.service('local')
        status, _, _ = self.agent('adopt', 'bot', '--yes', '--no-run', *self.command)
        u = self.unit()
        self.assertEqual(status, 0); self.assertIn('User=_nobby-agent-bot\n', u); self.assertIn('--model local', u)
        self.assertIn('OnCalendar=hourly', self.read(self.units, 'agent-bot.timer'))

    def test_a_first_run_that_fails_says_how_to_look_and_how_to_add_a_grant(self):
        self.script('run-agent', 'exit 1\n')
        status, out, _ = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', *self.command)
        self.assertEqual(status, 1); self.assertIn('sudo nobby show bot', out); self.assertIn('sudo nobby paths add bot --ro PATH', out)
        self.assertTrue(os.path.isfile(os.path.join(self.units, 'agent-bot.service')))

    # --preview, --expect and --json (nobby_harness/change.py).
    def doc(self, *argv):
        status, out, err = self.agent(*argv)
        self.assertEqual(out.count('\n'), 1, out)
        return status, json.loads(out), err

    def test_preview_prints_the_unit_asks_nothing_and_writes_nothing(self):
        before = self.made()
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--preview', *self.command)
        self.assertEqual((status, err, self.made()), (0, '', before))
        self.assertIn('The unit it would have', out); self.assertNotIn('Write it?', out); self.assertNotIn('The agent "bot" has a unit', out)
        self.assertEqual(self.lines(self.asked), [])

    def test_the_preview_document_has_the_unit_adopt_then_writes_its_sha256_and_each_value_with_its_source(self):
        status, doc, _ = self.doc('adopt', 'bot', '--copy', '--no-model', '--every', 'daily', '--preview', '--json', *self.command)
        self.assertEqual((status, doc['status'], doc['command']), (0, 'ok', 'adopt'))
        values = doc['values']
        self.assertEqual((values['copy'], values['every'], values['mode'], values['network']['value']),
                         ({'value': True, 'source': 'given'}, {'value': 'daily', 'source': 'given'}, {'value': 'scheduled', 'source': 'default'}, 'open'))
        self.assertEqual(values['code'], {'value': self.proj, 'source': 'default'}); self.assertIn('kind', values['choices'])
        self.assertEqual(doc['unit']['sha256'], change.plan('adopt', files=[(doc['unit']['path'], doc['unit']['text']), (doc['unit']['timer_path'], doc['unit']['timer_text'])],
                                                            mounts=[{k: m[k] for k in ('path', 'owner', 'group')} for m in doc['mounts']['mounts']],
                                                            network={k: doc['network'][k] for k in ('policy', 'hosts', 'private_address')}, effects=doc['effects']['effects']))
        self.assertIn('write_unit', [e['effect'] for e in doc['effects']['effects']])
        self.assertEqual(self.agent('adopt', 'bot', '--copy', '--no-model', '--every', 'daily', '--yes', '--no-run', *self.command)[0], 0)
        self.assertEqual((self.unit(), self.read(self.units, 'agent-bot.timer')), (doc['unit']['text'], doc['unit']['timer_text']))

    def test_expect_with_the_sha256_of_the_preview_writes_that_unit_for_an_agent_in_place(self):
        _, doc, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--no-run', '--preview', '--json', *self.command)
        status, result, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', '--expect', doc['unit']['sha256'], '--json', *self.command)
        self.assertEqual((status, result['status'], result['result']['exit_status']), (0, 'ok', 0))
        self.assertIn(('write_unit', 'done'), [(s['step'], s['status']) for s in result['result']['steps']])
        self.assertEqual(self.unit(), doc['unit']['text'])
        self.assertTrue(any('has a unit' in line for line in result['result']['output']))

    def test_the_step_and_the_effect_create_user_are_there_only_when_the_user_is_created(self):
        argv = ('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', '--json', *self.command)
        first = [s['step'] for s in self.doc(*argv)[1]['result']['steps']]
        self.assertEqual(self.agent('remove', 'bot', '--purge', '--yes')[0], 0)
        again = self.doc('adopt', 'bot', '--in-place', '--no-model', '--preview', '--json', *self.command)[1]
        second = [s['step'] for s in self.doc(*argv)[1]['result']['steps']]
        self.assertIn('create_user', first)
        self.assertNotIn('create_user', [e['effect'] for e in again['effects']['effects']]); self.assertNotIn('create_user', second)

    def test_another_sha256_writes_nothing_and_the_error_code_is_preview_changed(self):
        before = self.made()
        status, doc, err = self.doc('adopt', 'bot', '--in-place', '--no-model', '--yes', '--expect', 'b' * 64, '--json', *self.command)
        self.assertEqual((status, doc['error']['code'], self.made(), self.lines(self.asked)), (1, 'preview_changed', before, []))
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--expect', 'b' * 64, *self.command)
        self.assertEqual((status, out, self.made()), (1, '', before)); self.assertIn('is not the one that was previewed', err)

    def test_an_option_that_changes_an_effect_and_not_the_unit_changes_the_sha256_and_the_apply_is_refused(self):
        # The preview states that the agent is run once. An apply that would not run it is another plan (issue 90).
        doc = self.doc('adopt', 'bot', '--in-place', '--no-model', '--preview', '--json', *self.command)[1]
        other = self.doc('adopt', 'bot', '--in-place', '--no-model', '--no-run', '--preview', '--json', *self.command)[1]
        self.assertEqual(doc['unit']['text'], other['unit']['text']); self.assertNotEqual(doc['unit']['sha256'], other['unit']['sha256'])
        status, got, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', '--expect', doc['unit']['sha256'], '--json', *self.command)
        self.assertEqual((status, got['error']['code'], os.path.exists(os.path.join(self.units, 'agent-bot.service'))), (1, 'preview_changed', False))

    def test_a_unit_that_differs_once_its_user_exists_is_not_written_and_the_message_names_what_remains(self):
        # The second comparison follows the creation of the user. Through commit 00dc7b6 its message said "Nothing was written" (issue 94).
        doc = self.doc('adopt', 'bot', '--in-place', '--no-model', '--no-run', '--preview', '--json', *self.command)[1]
        real, calls = agent_cli.unit_text, []
        def other(*a, **k):
            calls.append(1)
            return real(*a, **k) + ('# computed again with the user that now exists\n' if len(calls) > 1 else '')
        self.addCleanup(setattr, agent_cli, 'unit_text', real); agent_cli.unit_text = other
        status, got, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', '--expect', doc['unit']['sha256'], '--json', *self.command)
        said = got['error']['message']
        self.assertEqual((status, got['error']['code'], len(calls), os.path.exists(os.path.join(self.units, 'agent-bot.service'))), (1, 'preview_changed', 2, False))
        self.assertIn('No unit was written', said); self.assertNotIn('Nothing was written', said)
        self.assertIn(f'the directory {os.path.join(ETC, "bot")}', said); self.assertIn('Preview it again.', said)
        if 'create_user' in [e['effect'] for e in doc['effects']['effects']]: self.assertIn('the user _nobby-agent-bot, which was created', said)

    def test_an_option_changed_since_the_preview_changes_the_sha256(self):
        first = self.doc('adopt', 'bot', '--in-place', '--no-model', '--preview', '--json', *self.command)[1]['unit']['sha256']
        other = self.doc('adopt', 'bot', '--in-place', '--no-model', '--every', 'daily', '--preview', '--json', *self.command)[1]['unit']['sha256']
        self.assertNotEqual(first, other)

    def test_a_first_run_that_fails_in_json_mode_is_a_result_with_a_failed_step_and_the_exit_status_of_the_run(self):
        self.script('run-agent', 'exit 3\n')
        status, doc, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--yes', '--json', *self.command)
        self.assertEqual((status, doc['status'], doc['result']['exit_status']), (3, 'ok', 3))
        steps = {s['step']: s['status'] for s in doc['result']['steps']}
        self.assertEqual((steps['write_unit'], steps['run_once']), ('done', 'failed'))

    def test_a_refusal_of_adopt_in_json_mode_is_an_error_document(self):
        status, doc, err = self.doc('adopt', 'bot', '--in-place', '--preview', '--json', '--', 'python3', self.run_py)
        self.assertEqual((status, doc['status'], doc['error']['code']), (1, 'error', 'refused')); self.assertIn('full path', doc['error']['message'])

    def test_an_argument_of_the_command_in_a_directory_closed_to_this_user_is_refused(self):
        real = os.stat
        def closed(path, *a, **k):
            if path == self.run_py: raise PermissionError(13, 'Permission denied', path)
            return real(path, *a, **k)
        os.stat = closed; self.addCleanup(setattr, os, 'stat', real)
        status, doc, _ = self.doc('adopt', 'bot', '--in-place', '--no-model', '--preview', '--json', *self.command)
        self.assertEqual((status, doc['error']['code']), (1, 'refused')); self.assertIn(f'{self.run_py} cannot be examined by this user', doc['error']['message'])

    def test_json_without_yes_or_preview_is_a_wrong_command_line_and_json_after_the_two_dashes_is_the_agents_own(self):
        self.assertEqual(self.agent('adopt', 'bot', '--in-place', '--no-model', '--json', *self.command)[0], 2)
        self.assertEqual(self.agent('adopt', 'bot', '--in-place', '--no-model', '--preview', '--expect', 'a' * 64, *self.command)[0], 2)
        status, out, _ = self.agent('adopt', 'bot', '--in-place', '--no-model', '--preview', '--', '/usr/bin/python3', self.run_py, '--json')
        self.assertEqual(status, 0); self.assertIn(f'{self.run_py} --json', out)

    def test_a_command_a_unit_cannot_carry_is_refused_and_nothing_is_written(self):
        for command, word in ((['python3', self.run_py], 'full path'), (['/nowhere/python3'], 'there is no'),
                              (['/usr/bin/python3', self.run_py, 'two words'], 'a space, a quote, a backslash, a percent sign or a dollar sign'),
                              (['/usr/bin/python3', self.run_py, '--at=%H'], 'a percent sign or a dollar sign'),
                              (['/usr/bin/python3', self.run_py, '$HOME'], 'a percent sign or a dollar sign')):
            status, out, err = self.agent('adopt', 'bot', '--yes', '--no-run', '--', *command)
            self.assertEqual((status, self.made()), (1, ([], [])), command); self.assertIn(word, err)

    def test_it_is_adopted_in_place_whoever_ran_the_command_and_copy_is_an_option(self):
        self.assertEqual(self.agent('adopt', 'bot', '--no-model', '--yes', '--no-run', *self.command)[0], 0)
        self.assertIn(f'WorkingDirectory={self.proj}\n', self.unit()); self.assertEqual(os.listdir(self.code), [])
        self.assertEqual(self.agent('adopt', 'second', '--copy', '--no-model', '--yes', '--no-run', *self.command)[0], 0)
        self.assertIn(f'WorkingDirectory={self.code}/second\n', self.unit('second'))

    def test_a_name_that_is_taken_or_is_the_harnesss_own_and_a_wrong_command_line(self):
        self.agent('new', 'digest', '--no-run')
        self.assertEqual(self.agent('adopt', 'digest', '--yes', '--no-run', *self.command)[0], 1)
        for argv in (['adopt', 'private', '--yes', *self.command], ['adopt', 'bot'], ['adopt', 'bot', '--'], ['adopt', '--yes', *self.command],
                     ['adopt', 'bot', '--fast', *self.command], ['adopt', 'a', 'b', *self.command]):
            self.assertEqual(self.agent(*argv)[0], 2, argv)
        self.assertNotIn('agent-bot.service', os.listdir(self.units))

    # A daemon agent (docs/daemon-agents.md).
    def stays(self, *options, typed=''):
        return self.agent('adopt', 'bot', '--in-place', '--no-model', '--daemon', *options, *self.command, typed=typed)

    def test_its_unit_keeps_it_running_lets_it_shut_down_and_there_is_no_timer(self):
        status, out, err = self.stays('--yes', '--no-run')
        self.assertEqual((status, err), (0, ''))
        u = self.unit()
        for line in ('Type=exec', 'Restart=always', 'RestartSec=5', 'TimeoutStopSec=90', 'Delegate=yes', 'MemoryMax=2G',
                     '[Install]\nWantedBy=multi-user.target', f'sandbox \\\n    --daemon \\\n    --ro {ETC}/bot \\\n'):
            self.assertIn(line, u)
        for line in ('Type=oneshot', 'TimeoutStartSec', 'MemoryMax=512M', 'DelegateSubgroup', '    --cgroup \\', '    --tmp /'): self.assertNotIn(line, u)
        self.assertEqual(self.made(), (['agent-bot.service'], []))

    def test_one_that_keeps_groups_of_its_own_starts_in_the_group_named_and_its_sandbox_is_told(self):
        status, out, err = self.stays('--cgroup', 'gateway', '--yes', '--no-run')
        self.assertEqual((status, err), (0, ''))
        u = self.unit()
        self.assertIn('Delegate=yes\n', u); self.assertIn('\nDelegateSubgroup=gateway\n', u)
        self.assertIn('sandbox \\\n    --daemon \\\n    --cgroup \\\n', u)

    def test_keys_needs_its_kind_an_agent_that_is_a_daemon_and_a_key_proxy_that_serves_it_and_writes_nothing_otherwise(self):
        base = ['adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run']
        for more, word in ((['--daemon', '--keys', 'anthropic'], 'needs --kind KIND'),
                           (['--keys', 'anthropic', '--kind', 'openclaw'], 'daemon agent'), (['--daemon', '--keys', 'anthropic', '--kind', 'other'], 'does not support the agent kind "other"'),
                           (['--daemon', '--keys', 'anthropic', '--kind', 'openclaw'], 'nobby keys add')):
            status, out, err = self.agent(*base, *more, *self.command)
            self.assertEqual(status, 1, more); self.assertIn(word, err); self.assertIn('Nothing was written', err)
        self.assertNotIn('agent-bot.service', os.listdir(self.units))

    def test_keys_for_an_agent_that_does_not_start_after_the_restart_says_it_was_given_its_token_and_one_that_was_refused_says_it_was_not(self):
        from nobby_harness import keys_cli
        saved = (keys_cli.ready, keys_cli.grant); self.addCleanup(lambda: (setattr(keys_cli, 'ready', saved[0]), setattr(keys_cli, 'grant', saved[1])))
        keys_cli.ready = lambda *a, **k: None
        def grant(*a, **k): raise self.fault
        keys_cli.grant = grant
        self.fault = keys_cli.NotUp('the agent "bot" was given its own token, and did not start after the restart to load them: systemd reports it as "failed".')
        status, out, err = self.stays('--keys', 'anthropic', '--kind', 'openclaw', '--yes')
        self.assertEqual(status, 1); self.assertIn('It is adopted, and the agent "bot" was given its own token, and did not start after the restart', out)
        self.assertNotIn('was not given a token', out); self.assertNotIn('with the key it had', out)
        self.fault = keys_cli.Refused('its own command failed')
        status, out, err = self.agent('adopt', 'bot2', '--in-place', '--no-model', '--daemon', '--keys', 'anthropic', '--kind', 'openclaw', '--yes', *self.command)
        self.assertEqual(status, 1); self.assertIn('It is adopted and runs, with the key it had: it was not given a token. its own command failed', out)

    def test_groups_is_refused_for_one_that_finishes_and_for_a_name_that_is_not_a_group_name(self):
        for argv in (['adopt', 'bot', '--in-place', '--no-model', '--cgroup', 'gateway', '--yes', '--no-run', *self.command],
                     ['adopt', 'bot', '--in-place', '--no-model', '--daemon', '--cgroup', 'a/b', '--yes', '--no-run', *self.command]):
            status, out, err = self.agent(*argv)
            self.assertEqual(status, 1, argv); self.assertIn('Nothing was written', err)
        self.assertNotIn('agent-bot.service', os.listdir(self.units))

    def test_adopt_refuses_ro_rw_and_code_with_a_character_systemd_interprets_at_the_preview_as_at_the_apply_and_names_it(self):
        for name, said in (('a%b', 'a percent sign (%)'), ('%h', 'a percent sign (%)'), ('a$b', 'a dollar sign ($)'), ('a\\', 'a backslash (\\)'), ('a"b', 'a double quotation mark (")'),
                           ("a'b", "a single quotation mark (')"), ('a\x07b', 'the control character U+0007')):
            bad = os.path.join(self.other, name); os.makedirs(bad, exist_ok=True)
            for option in ('--ro', '--rw', '--code'):
                for how in (('--in-place',), ('--copy',), ('--in-place', '--preview')):
                    status, out, err = self.agent('adopt', 'bot', *how, '--no-model', option, bad, '--yes', '--no-run', *self.command)
                    self.assertEqual((status, self.made()), (1, ([], [])), (name, option, how))
                    self.assertIn(f'has {said} in its name, which nobby does not write into a unit. Nothing was written.', err); self.assertIn(self.other + '/', err)

    def test_adopt_writes_a_path_with_a_hyphen_an_underscore_a_dot_a_plus_an_at_sign_a_comma_and_a_colon(self):
        fine = os.path.join(self.other, 'a-b_c.d+e@f,g:h'); os.makedirs(fine)
        os.chmod(fine, 0o755)                                   # every user can read it, so it gets no ID-mapped mount, where a colon is refused
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--ro', fine, '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, '')); self.assertIn(f'    --ro {fine} \\\n', self.unit())

    def test_adopt_refuses_at_the_preview_a_path_with_a_colon_that_needs_an_id_mapped_mount(self):
        private = os.path.join(self.other, 'with:colon'); os.makedirs(private); os.chmod(private, 0o700)
        for more in (('--preview',), ()):
            status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--rw', private, '--yes', '--no-run', *more, *self.command)
            self.assertEqual((status, self.made()), (1, ([], [])), more)
            self.assertIn(f'{private} has a colon (:) in its name and needs an ID-mapped mount, and nobby does not write such a path into a mount unit. Nothing was written.', err)

    def test_adopt_refuses_a_home_directory_of_the_owner_of_the_code_with_a_character_systemd_interprets(self):
        agent_cli._home_of = lambda uid: '/home/a%b' if uid == 1500 else None
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, self.made()), (1, ([], [])))
        self.assertIn(f'/home/a%b has a percent sign (%) in its name, which nobby does not write into a unit: it is the home directory of the owner of {self.proj}. Nothing was written.', err)

    def test_it_gets_the_home_of_the_owner_of_its_code_empty_and_writable_listed_before_what_is_added_back_inside_it(self):
        home = os.path.dirname(self.proj)                       # under a root the sandbox hides, and the code is inside it
        agent_cli._home_of = lambda uid: home if uid == 1500 else None
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        u = self.unit()
        self.assertIn(f'    --ro {ETC}/bot \\\n    --tmp {home} \\\n    --ro {self.proj} \\\n', u)
        self.assertIn(f'Environment=HOME={home}\n', u)
        self.assertIn(f'u _nobby-agent-bot - "Agent bot" {home} /usr/sbin/nologin', self.read(self.sysusers, '_nobby-agent-bot.conf'))

    def test_code_inside_a_directory_it_may_write_is_listed_after_that_directory_so_that_it_stays_read_only(self):
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--rw', os.path.dirname(self.proj), '--yes', '--no-run', *self.command)
        u = self.unit()
        self.assertIn(f'    --rw {os.path.dirname(self.proj)} \\\n    --ro {self.proj} \\\n', u)

    def test_grants_that_are_not_inside_one_another_keep_their_order(self):
        g = [('--ro', '/etc/x'), ('--tmp', '/home/a'), ('--ro', '/home/a/code'), ('--rw', '/srv/data'), ('--rw', '/home/a/state')]
        self.assertEqual(agent_cli._ordered(g), g)
        self.assertEqual(agent_cli._ordered([('--ro', '/h/a/b/c'), ('--ro', '/h/a/b'), ('--rw', '/h/a'), ('--rw', '/x')]),
                         [('--rw', '/h/a'), ('--ro', '/h/a/b'), ('--ro', '/h/a/b/c'), ('--rw', '/x')])

    def test_a_person_whose_home_is_not_known_or_not_hidden_gets_no_such_line(self):
        for home in (None, '/usr'):
            old, agent_cli._home = agent_cli._home, lambda login: home
            self.addCleanup(setattr, agent_cli, '_home', old)
            self.agent('adopt', f'bot{len(str(home))}', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
            self.assertNotIn('--tmp /', self.unit(f'bot{len(str(home))}').split('ExecStart=')[1])

    def test_the_unit_of_one_that_finishes_is_as_it_was(self):
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        u = self.unit()
        for line in ('Type=oneshot', 'TimeoutStartSec=600', 'MemoryMax=512M'): self.assertIn(line, u)
        for line in ('daemon', 'Restart', 'TimeoutStopSec', 'Delegate', '[Install]', 'Type=exec'): self.assertNotIn(line, u)

    def test_asked_by_questions_one_that_stays_is_asked_its_memory_and_not_how_often(self):
        answers = '\n'.join(['', '', '', 'daemon', '4G', 'y']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--no-run', *self.command, typed=answers)
        self.assertEqual(status, 0); self.assertIn('MemoryMax=4G', self.unit()); self.assertIn('The most memory it may use [2G]', out)
        self.assertNotIn('How often', out); self.assertEqual(self.made(), (['agent-bot.service'], []))

    def test_one_that_finishes_is_not_asked_its_memory(self):
        answers = '\n'.join(['', '', '', 'scheduled', 'daily', 'y']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--no-run', *self.command, typed=answers)
        self.assertEqual(status, 0); self.assertNotIn('The most memory', out); self.assertIn('OnCalendar=daily', self.read(self.units, 'agent-bot.timer'))

    def test_it_is_started_through_systemd_and_said_to_be_running_and_no_first_run_is_made(self):
        status, out, _ = self.stays('--memory', '1G', '--yes')
        self.assertEqual((status, self.lines(self.ran)), (0, []))
        self.assertEqual(self.lines(self.asked), ['daemon-reload', 'start agent-bot.service', 'is-active --quiet agent-bot.service'])
        self.assertIn('It is still running', out); self.assertIn('systemctl enable --now agent-bot.service', out); self.assertIn('MemoryMax=1G', self.unit())

    def test_one_that_is_not_running_after_its_start_is_stopped_and_how_to_look_is_reported(self):
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\ncase "$1" in is-active) exit 3;; esac\n')
        status, out, _ = self.stays('--yes')
        self.assertEqual((status, self.lines(self.asked)[-1]), (1, 'stop agent-bot.service'))
        self.assertIn('It is not running', out); self.assertIn('journalctl -u agent-bot.service', out); self.assertIn('sudo nobby paths add bot --ro PATH', out)

    def test_no_run_starts_nothing(self):
        status, out, _ = self.stays('--yes', '--no-run')
        self.assertEqual((status, self.lines(self.asked)), (0, ['daemon-reload'])); self.assertNotIn('Started it', out)

    def test_options_that_do_not_go_together_and_a_size_systemd_would_not_read_are_refused(self):
        for options, word in ((['--daemon', '--every', 'daily'], 'has no timer'), (['--memory', '2G'], 'for a daemon agent'),
                              (['--daemon', '--memory', 'lots'], 'in systemd syntax')):
            status, _, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *options, *self.command)
            self.assertEqual((status, self.made()), (1, ([], [])), options); self.assertIn(word, err)

    def test_run_starts_one_that_is_a_daemon_again_and_shows_what_it_says_and_runs_no_second_copy(self):
        self.script('journalctl', f'printf "journalctl %s\\n" "$*" >> "{self.asked}"\n')
        self.stays('--yes', '--no-run')
        status, out, _ = self.agent('run', 'bot')
        asked = self.lines(self.asked)
        self.assertEqual((status, self.lines(self.ran), asked[:2]), (0, [], ['daemon-reload', 'restart agent-bot.service']))
        self.assertTrue(asked[2].startswith('journalctl -u agent-bot.service -f -o cat --since '), asked)
        self.assertIn('leaves it running', out)

    def test_run_says_so_when_one_that_is_a_daemon_cannot_be_restarted(self):
        self.stays('--yes', '--no-run')
        self.script('systemctl', 'exit 1\n')
        status, out, _ = self.agent('run', 'bot')
        self.assertEqual(status, 1); self.assertIn('could not restart agent-bot.service', out)

    def test_run_of_one_that_finishes_is_as_it_was(self):
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        status, _, _ = self.agent('run', 'bot')
        self.assertEqual((status, self.lines(self.ran), self.lines(self.asked)), (0, ['bot'], ['daemon-reload']))

    def test_remove_takes_nothing_away_from_under_an_agent_that_could_not_be_stopped(self):
        self.stays('--yes')
        # A systemd that accepts a stop and continues to report the agent as active.
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\ncase "$*" in show*ActiveState*) echo active;; esac\n')
        status, out, err = self.agent('remove', 'bot', '--purge', '--yes')
        self.assertEqual(status, 1); self.assertIn('agent-bot.service could not be stopped: systemd reports it as active. Nothing was removed.', out)
        self.assertTrue(os.path.exists(os.path.join(self.units, 'agent-bot.service'))); self.assertNotIn('Removed the agent', out)
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\ncase "$*" in show*) exit 1;; esac\n')          # and one that does not respond
        status, out, err = self.agent('remove', 'bot', '--yes')
        self.assertEqual(status, 1); self.assertIn('systemd did not report whether it is running. Nothing was removed.', out)
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\n' + shows(self.asked))
        status, out, err = self.agent('remove', 'bot', '--yes')
        self.assertEqual(status, 0); self.assertIn('Removed the agent "bot"', out)

    def test_remove_stops_and_disables_one_that_is_a_daemon(self):
        self.stays('--yes', '--no-run')
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, self.lines(self.asked)), (0, ['daemon-reload', 'disable --now agent-bot.service', 'daemon-reload', 'reset-failed agent-bot.service', 'reset-failed agent-bot.timer']))
        self.assertEqual(self.made(), ([], []))

class Telemetry(Adopt):
    """Telemetry from inside an agent of a kind the harness has a plugin for: adopt offers it,
    remove removes it, and show reports its state. nobby telemetry on and off are mocks
    here; their own tests are in test_telemetry_cli.py."""
    def setUp(self):
        super().setUp()
        from nobby_harness import telemetry_cli
        self.feature = telemetry_cli
        self.own = os.path.join(self.proj, '.hermes'); os.makedirs(self.own)
        self.plugin = os.path.join(self.own, 'plugins', 'nobby')
        self.calls, self.result = [], 0
        def on(agent, kind, out):
            self.calls.append(('on', agent, kind, self.lines(self.asked)[-1])); print('TELEMETRY ON', file=out)
            if isinstance(self.result, Exception): raise self.result
            return self.result
        def off(agent, out):
            self.calls.append(('off', agent, self.lines(self.asked))); print('TELEMETRY OFF', file=out)
            if isinstance(self.result, Exception): raise self.result
            return self.off_status
        self.off_status = 0
        saved = (telemetry_cli.on, telemetry_cli.off)
        self.addCleanup(lambda: (setattr(telemetry_cli, 'on', saved[0]), setattr(telemetry_cli, 'off', saved[1])))
        telemetry_cli.on, telemetry_cli.off = on, off

    def hermes(self, *options, typed='', name='bot'):
        return self.agent('adopt', name, '--in-place', '--no-model', '--daemon', '--kind', 'hermes', '--rw', self.own, *options, *self.command, typed=typed)

    def test_adopt_turns_telemetry_on_once_the_agent_runs_and_yes_takes_yes(self):
        status, out, err = self.hermes('--yes')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.calls, [('on', 'bot', 'hermes', 'is-active --quiet agent-bot.service')])
        self.assertIn(f'Telemetry from inside it will be turned on once it runs: the plugin is copied into {self.plugin}', out)
        self.assertLess(out.index('It is still running'), out.index('TELEMETRY ON')); self.assertLess(out.index('TELEMETRY ON'), out.index('Start it now and at every boot'))

    def test_no_telemetry_declines_it_and_asked_by_questions_enter_takes_yes_and_no_declines(self):
        status, out, _ = self.hermes('--yes', '--no-telemetry')
        self.assertEqual((status, self.calls), (0, [])); self.assertNotIn('Telemetry', out)
        # The questions: its code, what it reads, its memory, telemetry, and whether to write it.
        status, out, _ = self.hermes(typed='\n\n\nno\ny\n', name='bot2')
        self.assertEqual((status, self.calls), (0, []))
        self.assertIn('The harness has a plugin for Hermes Agent', out); self.assertIn('and no content', out); self.assertNotIn('will be turned on', out)
        status, out, _ = self.hermes(typed='\n\n\n\ny\n', name='bot3')
        self.assertEqual((status, [c[:3] for c in self.calls]), (0, [('on', 'bot3', 'hermes')]))

    def test_it_is_not_offered_to_a_kind_with_no_plugin_a_scheduled_agent_or_one_whose_own_directory_is_not_granted(self):
        base = ['--in-place', '--no-model', '--yes']
        status, out, _ = self.agent('adopt', 'a1', *base, '--daemon', '--kind', 'openclaw', '--rw', self.own, *self.command)
        self.assertEqual(status, 0); self.assertNotIn('Telemetry', out)
        status, out, _ = self.agent('adopt', 'a2', *base, '--kind', 'hermes', '--rw', self.own, *self.command)
        self.assertEqual(status, 0); self.assertNotIn('Telemetry', out)
        status, out, _ = self.agent('adopt', 'a3', *base, '--daemon', '--kind', 'hermes', *self.command)
        self.assertEqual(status, 0); self.assertIn('Telemetry from inside it is not offered: Hermes Agent\'s own directory is not among the directories it writes', out)
        self.assertEqual(self.calls, [])

    def test_no_run_says_how_to_turn_it_on_and_a_telemetry_that_fails_exits_with_1_with_the_agent_adopted(self):
        status, out, _ = self.hermes('--yes', '--no-run')
        self.assertEqual((status, self.calls), (0, [])); self.assertIn('Once it runs, turn on telemetry from inside it:  sudo nobby telemetry on bot', out)
        self.result = 1
        self.assertEqual(self.hermes('--yes', name='bot2')[0], 1)
        self.result = self.feature.Refused('the reason')
        status, out, _ = self.hermes('--yes', name='bot3')
        self.assertEqual(status, 1); self.assertIn('It is adopted and runs. Telemetry from inside it was not turned on: the reason', out)
        self.assertIn('To try again:  sudo nobby telemetry on bot3', out); self.assertTrue(os.path.exists(os.path.join(self.units, 'agent-bot3.service')))

    def test_remove_lists_the_plugin_and_takes_it_out_before_the_agent_is_stopped(self):
        self.hermes('--yes', '--no-telemetry'); os.makedirs(self.plugin)
        status, out, _ = self.agent('remove', 'bot', typed='n\n')
        self.assertEqual((status, self.calls), (1, [])); self.assertIn(f'  {self.plugin}/    the harness\'s telemetry plugin, in the agent\'s own directory', out)
        with open(self.asked, 'w'): pass
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, self.calls), (0, [('off', 'bot', [])]))          # systemd was asked nothing before it
        self.assertLess(out.index('TELEMETRY OFF'), out.index('Removed the agent "bot"'))
        self.assertTrue(os.path.isdir(self.own))                                         # remove does not delete the agent's own directory

    def test_remove_goes_on_when_the_plugin_could_not_be_taken_out_and_does_nothing_about_telemetry_for_an_agent_without_it(self):
        self.hermes('--yes', '--no-telemetry')
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual((status, self.calls), (0, [])); self.assertNotIn('telemetry', out)
        self.hermes('--yes', '--no-telemetry'); os.makedirs(self.plugin)
        self.result = self.feature.Refused('the reason')
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual(status, 0); self.assertIn(f'The telemetry plugin was not removed: the reason. It is left in {self.plugin}.', out)
        self.assertIn('Removed the agent "bot"', out)

    def test_remove_reports_the_telemetry_step_as_failed_when_telemetry_off_returns_1_and_goes_on(self):
        # The second outside review: nobby telemetry off returns 1 when systemctl daemon-reload failed, and the step was reported as done.
        said = f'The telemetry plugin was not removed: nobby telemetry off stopped before it, for the reason it printed. It is left in {self.plugin}.'
        for options in ((), ('--json',)):
            self.hermes('--yes', '--no-telemetry'); os.makedirs(self.plugin, exist_ok=True); self.off_status = 1
            status, out, _ = self.agent('remove', 'bot', '--yes', *options)
            self.assertEqual(status, 0)
            if options:
                doc = json.loads(out)
                self.assertEqual([(s['step'], s['status'], s['message']) for s in doc['result']['steps'] if s['status'] != 'done'], [('telemetry_off', 'failed', said)])
                self.assertFalse(os.path.lexists(os.path.join(TOP, 'units', 'agent-bot.service')))
            else: self.assertIn(said + '\n', out); self.assertIn('Removed the agent "bot"', out)
        self.hermes('--yes', '--no-telemetry'); os.makedirs(self.plugin, exist_ok=True); self.off_status = 0       # with status 0 the step is done
        doc = json.loads(self.agent('remove', 'bot', '--yes', '--json')[1])
        self.assertEqual([s for s in doc['result']['steps'] if s['status'] != 'done'], [])

    def test_show_says_what_is_on_for_the_agent_before_what_its_sandbox_lets_it_reach(self):
        from nobby_harness import approval, approve_cli, paths, unit_file
        self.hermes('--yes', '--no-telemetry')
        status, out, _ = self.agent('show', 'bot')
        rows = [l.split() for l in out.splitlines()]
        self.assertEqual(status, 0)
        self.assertEqual(rows[0], ['agent', 'bot', 'hermes,', 'daemon,', 'active'])
        self.assertEqual([r[:2] for r in rows[1:4]], [['network', 'open'], ['telemetry', 'off'], ['approvals', 'off']])
        self.assertEqual((rows[4], rows[5]), (['log', 'journalctl', '-u', 'agent-bot.service'], ['systemd', 'systemctl', 'status', 'agent-bot.service']))
        self.assertEqual(out.splitlines()[6:8], ['', 'What its sandbox allows a new run to see and reach, measured in a new unit and not in the running agent:'])
        for option, path in (('--rw', approval.directory('bot', 'requests')), ('--ro', paths.etc(approve_cli.RULES))): unit_file.add('bot', option, path, self.units)
        os.makedirs(self.plugin)
        out = self.agent('show', 'bot')[1]
        self.assertIn('telemetry  partly', out); self.assertIn('approvals  on', out)
        self.assertEqual(self.agent('show', '--all', 'bot')[1], '')          # --all is the probe's lines and nothing else

    def test_show_of_an_agent_of_no_kind_says_so_and_that_there_is_no_plugin_for_it(self):
        self.agent('new', 'digest', '--no-run')
        out = self.agent('show', 'digest')[1].splitlines()
        self.assertEqual(out[0].split(), ['agent', 'digest', 'no', 'supported', 'kind,', 'scheduled,', 'inactive'])
        self.assertEqual(out[2].split(None, 2), ['telemetry', '-', 'the harness has no plugin for this agent'])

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

class Inside(unittest.TestCase):
    """in: which process is the agent's, and how its sandbox is entered. The process tree is a
    mock directory; that nsenter then enters a real sandbox is tested where one runs, not here."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def process(self, pid, comm, children=()):
        d = os.path.join(self.tmp.name, str(pid), 'task', str(pid)); os.makedirs(d)
        with open(os.path.join(self.tmp.name, str(pid), 'comm'), 'w') as f: f.write(comm + '\n')
        with open(os.path.join(d, 'children'), 'w') as f: f.write(' '.join(str(c) for c in children))

    def test_the_program_exec_starts_sets_no_new_privs_keeps_the_agents_environment_and_closes_the_descriptors_it_was_given(self):
        # The agent's unit has NoNewPrivileges=yes. Without it here a set-user-ID program the agent can reach ran with its
        # owner's privileges under nobby exec (an outside review of f2be888).
        held = os.memfd_create('environment'); os.write(held, b'PATH=/usr/bin:/bin\0FROM_THE_AGENT=yes\0'); os.lseek(held, 0, os.SEEK_SET)
        other = os.open(os.devnull, os.O_RDONLY)
        self.addCleanup(os.close, held); self.addCleanup(os.close, other)
        r = subprocess.run([sys.executable, '-I', '-c', agent_cli.START, str(held), 'sh', '-c',
                            f'grep NoNewPrivs /proc/self/status; echo "$FROM_THE_AGENT"; [ -e /proc/self/fd/{other} ] && echo open || echo closed; [ -e /proc/self/fd/{held} ] && echo open || echo closed'],
                           pass_fds=[held, other], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.split(), r.stderr), (0, ['NoNewPrivs:', '1', 'yes', 'closed', 'closed'], ''))

    def test_the_agents_process_is_the_first_below_the_sandboxs_own(self):
        self.process(10, 'bwrap', [11]); self.process(11, 'bwrap', [12, 40]); self.process(12, 'node', [13]); self.process(13, 'chrome')
        self.assertEqual(agent_cli.agent_process(10, self.tmp.name), 12)

    def test_a_unit_whose_main_process_is_the_agent_itself_is_that_process(self):
        self.process(10, 'python3', [11]); self.process(11, 'sh')
        self.assertEqual(agent_cli.agent_process(10, self.tmp.name), 10)

    def test_a_sandbox_with_nothing_in_it_and_a_process_that_is_gone_give_none(self):
        self.process(10, 'bwrap', [11]); self.process(11, 'bwrap')
        self.assertIsNone(agent_cli.agent_process(10, self.tmp.name))
        self.assertIsNone(agent_cli.agent_process(99, self.tmp.name))

    SPACES = {'mount': 7, 'pid': 8, 'ipc': 9, 'uts': 10, 'cgroup': 11}       # open files of a sandbox's namespaces, by their numbers

    def test_root_enters_and_becomes_the_agents_user(self):
        argv = agent_cli.enter_argv(12, self.SPACES, 1000, 1001, 0)
        self.assertEqual(argv[0], '/usr/bin/nsenter')
        self.assertEqual(argv[-4:], ['--setuid', '1000', '--setgid', '1001'])
        self.assertFalse(any(w.startswith('--user') for w in argv))
        for space, n in (('mount', 7), ('pid', 8), ('ipc', 9), ('uts', 10), ('cgroup', 11)): self.assertIn(f'--{space}=/proc/self/fd/{n}', argv)
        self.assertEqual(agent_cli.SPACES, ('mount', 'pid', 'ipc', 'uts', 'cgroup'))

    def test_for_root_a_sandbox_is_named_by_open_files_of_its_namespaces_and_never_by_the_number_of_a_process(self):
        argv = agent_cli.enter_argv(12, self.SPACES, 1000, 1001, 0)
        self.assertNotIn('--target', argv); self.assertNotIn('12', argv)
        self.assertFalse(any(w in ('-t', '--mount', '--pid', '--ipc', '--uts', '--cgroup', '--user') for w in argv), argv)

    def test_the_agents_user_enters_through_the_sandboxs_user_namespace_and_stays_that_user(self):
        argv = agent_cli.enter_argv(12, {}, 1000, 1001, 1000)
        self.assertEqual(argv[:5], ['/usr/bin/nsenter', '--target', '12', '--user', '--preserve-credentials']); self.assertNotIn('--setuid', argv)
        for space in ('--mount', '--pid', '--ipc', '--uts', '--cgroup'): self.assertIn(space, argv)

    def test_anyone_else_is_refused(self):
        with self.assertRaises(agent_cli.Refused): agent_cli.enter_argv(12, self.SPACES, 1000, 1001, 1002)

    def entered(self, command, **more):
        """Run inside() on a mock agent: a real process whose environment names a directory of its
        own first on its PATH, with its own nsenter in it, and a library to load. systemd's
        answer is that process. The nsenter that is run is a mock too: it records the
        environment it was started with and runs what follows "--", entering nothing.
        -> (what inside() gave, the environment nsenter had, whether the agent's own nsenter ran)."""
        top = self.tmp.name; own, units = os.path.join(top, 'own'), os.path.join(top, 'units')
        os.makedirs(own); os.makedirs(units); open(os.path.join(units, 'agent-bot.service'), 'w').close()
        def program(path, text):
            with open(path, 'w') as f: f.write('#!/bin/sh\n' + text)
            os.chmod(path, 0o755)
        program(os.path.join(own, 'nsenter'), f'echo ran > {top}/own-ran\n')
        program(os.path.join(top, 'nsenter'), f'env > {top}/had\necho $$ > {top}/pid\nwhile [ "$1" != "--" ]; do shift; done; shift\nexec "$@"\n')
        agent = subprocess.Popen(['/bin/sleep', '60'], env={'PATH': f'{own}:/usr/bin:/bin', 'LD_PRELOAD': f'{own}/own.so', 'MARK': 'the agent\'s own'}, stderr=subprocess.DEVNULL)
        self.addCleanup(agent.wait); self.addCleanup(agent.kill)
        for _ in range(200):          # the kernel sets a new program's environment a moment after it starts it
            with open(f'/proc/{agent.pid}/environ', 'rb') as f:
                if f.read(): break
            time.sleep(0.01)
        real = subprocess.run
        with open(f'/proc/{agent.pid}/cgroup') as f: its_group = next(line.strip().split(':', 2)[2] for line in f if line.startswith('0::'))
        def run(argv, *a, **k):
            if argv[0] == 'systemctl':          # systemd's two responses: the unit's main PID, and the unit's cgroup
                return subprocess.CompletedProcess(argv, 0, stdout=(self.group or its_group) + '\n' if 'ControlGroup' in argv else f'{agent.pid}\n')
            self.words = argv
            return real(argv, *a, **k)
        # The cgroup tree and journald's socket are mocks: no test writes into a real cgroup or the machine's journal.
        self.tree = os.path.join(top, 'cgroup'); self.procs = os.path.join(self.tree + its_group, 'cgroup.procs')
        if self.has_group: os.makedirs(os.path.dirname(self.procs))
        self.journald = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.addCleanup(self.journald.close)
        if self.has_journal: self.journald.bind(os.path.join(top, 'journal')); self.journald.settimeout(5)
        was = (agent_cli.UNITS, agent_cli.NSENTER, agent_cli.CGROUP, agent_cli.journal.SOCKET)
        self.addCleanup(lambda: (setattr(agent_cli, 'UNITS', was[0]), setattr(agent_cli, 'NSENTER', was[1]), setattr(agent_cli, 'CGROUP', was[2]),
                                 setattr(agent_cli.journal, 'SOCKET', was[3]), setattr(subprocess, 'run', real)))
        agent_cli.UNITS, agent_cli.NSENTER, agent_cli.CGROUP, subprocess.run = units, os.path.join(top, 'nsenter'), self.tree, run
        agent_cli.journal.SOCKET = os.path.join(top, 'journal')
        got = agent_cli.inside('bot', command, **more)
        with open(os.path.join(top, 'had')) as f: had = dict(l.rstrip('\n').split('=', 1) for l in f if '=' in l)
        return got, had, os.path.exists(os.path.join(top, 'own-ran'))

    group = None          # the cgroup systemd reports for the unit; None: the mock agent's own
    has_group = True      # whether the mock cgroup tree has the directory of the agent's cgroup
    has_journal = True    # whether the mock of journald's socket is there

    def entry(self):
        """The one entry the mock of journald's socket received -> its fields."""
        data = self.journald.recv(1 << 16).decode()
        self.journald.settimeout(0.2)
        with self.assertRaises(OSError): self.journald.recv(1 << 16)                  # one entry and no second
        return dict(line.split('=', 1) for line in data.splitlines())

    def test_run_by_root_the_command_is_written_into_the_cgroup_of_the_agents_process_before_nsenter_starts(self):
        if os.geteuid() != 0: self.skipTest('only root can write into the cgroup of a unit')
        self.entered(['/bin/true'], capture=True)
        with open(self.procs) as f: written = f.read()
        with open(os.path.join(self.tmp.name, 'pid')) as f: nsenter = f.read().strip()
        self.assertEqual(written, nsenter); self.assertNotEqual(written, str(os.getpid()))

    def test_run_by_root_a_cgroup_that_cannot_be_written_runs_nothing(self):
        if os.geteuid() != 0: self.skipTest('only root can write into the cgroup of a unit')
        self.has_group = False
        with self.assertRaises(agent_cli.Refused) as c: self.entered(['/bin/true'], capture=True)
        self.assertIn('could not be written into the cgroup of the agent "bot"', str(c.exception)); self.assertIn('Nothing was run.', str(c.exception))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'had')), 'nsenter was not run')

    def test_run_by_the_agents_user_the_command_is_written_into_no_cgroup(self):
        if os.geteuid() == 0: self.skipTest('root writes the command into the cgroup of the agent')
        (status, _), _, _ = self.entered(['/bin/true'], capture=True)
        self.assertEqual(status, 0); self.assertFalse(os.path.exists(self.procs))

    def test_one_journald_entry_names_the_agent_the_login_and_the_program_without_its_arguments(self):
        os.environ['SUDO_USER'] = 'the-login'; self.addCleanup(os.environ.pop, 'SUDO_USER', None)
        self.entered(['/bin/sh', '-c', 'exit 0', 'the-argument'], capture=True)
        e = self.entry()
        login = 'the-login' if os.geteuid() == 0 else agent_cli._login()
        self.assertEqual((e['NOBBY_EXEC_AGENT'], e['NOBBY_EXEC_LOGIN'], e['NOBBY_EXEC_PROGRAM']), ('bot', login, '/bin/sh'))
        self.assertEqual((e['SYSLOG_IDENTIFIER'], e['PRIORITY']), ('nobby', '5'))
        self.assertEqual(e['MESSAGE'], f'nobby exec: {login} ran /bin/sh in the agent bot')
        self.assertFalse([v for v in e.values() if 'the-argument' in v or 'exit 0' in v], e)

    def test_the_login_under_pkexec_is_the_user_of_PKEXEC_UID_only_for_root_and_only_without_SUDO_USER(self):
        me = pwd.getpwuid(os.getuid()).pw_name; other = pwd.getpwuid(0).pw_name
        os.environ.pop('SUDO_USER', None); os.environ['PKEXEC_UID'] = '0'; self.addCleanup(os.environ.pop, 'PKEXEC_UID', None)
        real = os.geteuid; self.addCleanup(setattr, os, 'geteuid', real)
        os.geteuid = lambda: 1000
        self.assertEqual(agent_cli._login(), me)
        os.geteuid = lambda: 0
        self.assertEqual(agent_cli._login(), other)
        os.environ['PKEXEC_UID'] = '4000000000'
        self.assertEqual(agent_cli._login(), me)
        os.environ['PKEXEC_UID'] = 'x'
        self.assertEqual(agent_cli._login(), me)

    def test_the_login_is_the_one_sudo_was_run_by_only_for_root(self):
        os.environ['SUDO_USER'] = 'another'; self.addCleanup(os.environ.pop, 'SUDO_USER', None)
        import pwd
        self.assertEqual(agent_cli._login(), 'another' if os.geteuid() == 0 else pwd.getpwuid(os.getuid()).pw_name)

    def test_a_journal_that_cannot_be_written_does_not_stop_the_command(self):
        self.has_journal = False
        (status, _), _, _ = self.entered(['/bin/sh', '-c', 'exit 3'], capture=True)
        self.assertEqual(status, 3)

    def test_a_command_that_is_refused_writes_no_journald_entry(self):
        self.group = '/system.slice/agent-another.service'
        with self.assertRaises(agent_cli.Refused): self.entered(['/bin/true'], capture=True)
        self.journald.settimeout(0.2)
        with self.assertRaises(OSError): self.journald.recv(1 << 16)

    def test_a_process_that_is_not_one_of_the_units_is_not_entered(self):
        self.group = '/system.slice/agent-another.service'
        with self.assertRaises(agent_cli.Refused) as c: self.entered(['/bin/true'], capture=True)
        self.assertIn('is not one of its unit', str(c.exception)); self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'had')), 'nsenter was not run')

    def test_the_namespaces_root_enters_are_open_files_of_the_process_that_was_looked_at(self):
        if os.geteuid() != 0: self.skipTest('the agent\'s user enters the process by its number; this is root\'s way')
        self.entered(['/bin/true'], capture=True)
        named = [w for w in self.words if w.startswith('--') and '=/proc/self/fd/' in w]
        self.assertEqual(sorted(w.split('=')[0] for w in named), ['--cgroup', '--ipc', '--mount', '--pid', '--uts']); self.assertNotIn('--target', self.words)

    def test_nsenter_is_run_by_its_full_path_with_the_callers_environment_and_never_the_agents(self):
        _, had, own_ran = self.entered(['/bin/true'], capture=True)
        self.assertFalse(own_ran, 'the nsenter in the directory the agent put first on its PATH was run')
        self.assertNotIn('LD_PRELOAD', had); self.assertNotIn('MARK', had)
        self.assertEqual(had.get('PATH'), os.environ.get('PATH'))

    def test_the_command_inside_gets_the_agents_environment_and_is_found_along_the_agents_path(self):
        (status, said), _, _ = self.entered(['sh', '-c', 'echo "$MARK"; echo "$PATH"; exit 7'], capture=True)
        self.assertEqual(status, 7)
        self.assertEqual(said.splitlines()[0], "the agent's own"); self.assertTrue(said.splitlines()[1].endswith('/own:/usr/bin:/bin'))

    def test_the_agents_environment_is_on_no_command_line(self):
        self.entered(['/bin/true'], capture=True)
        self.assertEqual(self.words[-1], '/bin/true')
        for word in self.words: self.assertNotIn("the agent's own", word); self.assertNotIn('own.so', word)

    def test_a_command_that_is_not_there_is_reported_in_one_line(self):
        (status, said), _, _ = self.entered(['no-such-command-here'], capture=True)
        self.assertNotEqual(status, 0); self.assertEqual(len(said.strip().splitlines()), 1); self.assertIn('no-such-command-here', said)

    def test_in_needs_a_name_two_dashes_and_a_command_and_an_agent_that_exists(self):
        import io
        for argv in (['exec', 'bot'], ['exec', 'bot', '--'], ['exec', 'bot', 'ls'], ['exec', 'Bot', '--', 'ls']):
            self.assertEqual(agent_cli.main(argv, io.StringIO(), io.StringIO()), 2, argv)
        old, agent_cli.UNITS = agent_cli.UNITS, self.tmp.name
        self.addCleanup(setattr, agent_cli, 'UNITS', old)
        err = io.StringIO()
        self.assertEqual(agent_cli.main(['exec', 'bot', '--', 'ls'], io.StringIO(), err), 1)
        self.assertIn('there is no agent "bot"', err.getvalue())


class Network(Adopt):
    """adopt and the agent's network: limited unless the person chooses open (nobby network). systemctl is
    the mock, so these test what is written, printed and requested of systemd, in which order."""
    asks_network = True

    def hosts(self, name='bot'):
        try: return self.read(ETC, 'hosts', f'{name}.conf')
        except FileNotFoundError: return None
    def dropin(self, name='bot'): return os.path.join(self.units, f'agent-{name}.service.d', '20-hosts.conf')

    def test_yes_limits_it_and_says_what_follows_before_anything_is_written(self):
        status, out, err = self.agent('adopt', 'bot', '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, ''))
        self.assertIn('address = 127.0.1.2\nnames = \n', self.hosts())
        self.assertIn('IPAddressDeny=any\nIPAddressAllow=127.0.0.1 ::1 127.0.1.2\n', self.read(self.dropin()))
        self.assertLess(out.index('Its network will be limited'), out.index('The agent "bot" has a unit'))
        for said in ('It is given no model service here', '--keys SERVICE, with --kind KIND', 'sudo nobby network watch bot', 'The agent "bot" is limited'): self.assertIn(said, out)
        self.assertEqual(self.lines(self.asked)[:3], ['daemon-reload', 'daemon-reload', 'enable --now nobby-host-proxy.service'])

    def test_enter_at_its_question_takes_limited_and_open_leaves_the_network_as_it_is(self):
        answers = lambda net: '\n'.join(['', '', '', 'scheduled', net, 'daily', 'y']) + '\n'
        status, out, _ = self.agent('adopt', 'bot', '--no-run', *self.command, typed=answers(''))
        self.assertEqual(status, 0); self.assertIn('Its network, "limited" or "open" [limited]: ', out); self.assertIsNotNone(self.hosts())
        self.assertLess(out.index('Its network will be limited'), out.index('Write it? [y/N]'))
        status, out, _ = self.agent('adopt', 'bot2', '--no-run', *self.command, typed=answers('open'))
        self.assertEqual(status, 0); self.assertIsNone(self.hosts('bot2')); self.assertFalse(os.path.exists(self.dropin('bot2')))
        self.assertIn('Its network will be open: it reaches any host. To limit it later:  sudo nobby network limit bot2', out)

    def test_a_copy_is_limited_as_one_left_in_place_is(self):
        for more in (['--no-model'], []):                   # no model service, and none set up
            name = f'bot{len(more)}'
            status, out, err = self.agent('adopt', name, '--copy', *more, '--yes', '--no-run', *self.command)
            self.assertEqual((status, err), (0, '')); self.assertIsNotNone(self.hosts(name)); self.assertNotIn('That name leads', out)
        self.service('near')
        status, out, err = self.agent('adopt', 'bot9', '--copy', '--model', 'near', '--yes', '--no-run', *self.command)
        self.assertEqual((status, err), (0, '')); self.assertIn('The model service near is on this machine', out)

    def test_remove_takes_its_list_away_and_stops_the_egress_proxy_when_no_agent_is_limited_any_more(self):
        for name in ('bot', 'bot2'): self.agent('adopt', name, '--in-place', '--no-model', '--yes', '--no-run', *self.command)
        os.remove(self.asked)
        status, out, _ = self.agent('remove', 'bot', '--yes')
        self.assertEqual(status, 0); self.assertIn('its list of hosts', out); self.assertIsNone(self.hosts()); self.assertIsNotNone(self.hosts('bot2'))
        self.assertNotIn('disable --now nobby-host-proxy.service', self.lines(self.asked), 'another agent is limited: the egress proxy stays')
        self.agent('remove', 'bot2', '--yes')
        self.assertEqual(self.lines(self.asked)[-1], 'disable --now nobby-host-proxy.service')

    def test_a_no_at_write_it_limits_nothing(self):
        status, out, _ = self.agent('adopt', 'bot', '--no-run', *self.command, typed='\n'.join(['', '', '', 'scheduled', '', 'daily', 'n']) + '\n')
        self.assertEqual(status, 1); self.assertIsNone(self.hosts()); self.assertEqual(self.lines(self.asked), [])

    def test_open_as_an_option_writes_no_list_and_asks_nothing_of_the_egress_proxy(self):
        self.agent('adopt', 'bot', '--in-place', '--no-model', '--network', 'open', '--yes', '--no-run', *self.command)
        self.assertIsNone(self.hosts()); self.assertEqual(self.lines(self.asked), ['daemon-reload'])

    def test_a_model_service_on_another_machine_starts_on_its_list_and_one_on_this_machine_does_not(self):
        with open(os.path.join(ETC, 'models', 'far.conf'), 'w') as f: f.write('[service]\nform = openai-chat\nurl = https://api.example.com:8443/v1\nmodel = m\n')
        self.service('near')
        _, out, _ = self.agent('adopt', 'bot', '--in-place', '--model', 'far', '--yes', '--no-run', *self.command)
        self.assertIn('names = api.example.com:8443\n', self.hosts()); self.assertIn('Its list starts with the host of the model service far: api.example.com:8443', out)
        _, out, _ = self.agent('adopt', 'bot2', '--in-place', '--model', 'near', '--yes', '--no-run', *self.command)
        self.assertIn('names = \n', self.hosts('bot2')); self.assertIn('The model service near is on this machine, so it is reachable.', out)

    def test_a_model_service_named_by_a_host_that_leads_to_a_private_network_is_reported_before_it_is_written(self):
        with open(os.path.join(ETC, 'models', 'house.conf'), 'w') as f: f.write('[service]\nform = openai-chat\nurl = http://models.example.net:8080/v1\nmodel = m\n')
        asked = []
        agent_cli._leads_inside = lambda host: (asked.append(host), '10.0.0.5')[1]
        _, out, _ = self.agent('adopt', 'bot', '--in-place', '--model', 'house', '--yes', '--no-run', *self.command)
        self.assertEqual(asked, ['models.example.net'])
        self.assertIn('That name resolves to a private address, 10.0.0.5. The egress proxy refuses such a name', out)
        self.assertIn(f'{ETC}/models/house.conf', out); self.assertIn('sudo nobby network allow bot ADDRESS', out)
        self.assertLess(out.index('That name resolves'), out.index('The agent "bot" has a unit'))
        with open(os.path.join(ETC, 'models', 'byaddress.conf'), 'w') as f: f.write('[service]\nform = openai-chat\nurl = http://10.0.0.5:8080/v1\nmodel = m\n')
        _, out, _ = self.agent('adopt', 'bot2', '--in-place', '--model', 'byaddress', '--yes', '--no-run', *self.command)
        self.assertEqual(len(asked), 1, 'an address is not looked up'); self.assertNotIn('That name leads', out)
        self.assertIn('names = 10.0.0.5:8080\n', self.hosts('bot2'))

    def test_when_the_limit_cannot_be_put_on_it_is_not_started(self):
        self.script('systemctl', f'printf "%s\\n" "$*" >> "{self.asked}"\ncase "$*" in "is-active --quiet nobby-host-proxy.service") exit 3;; esac\n')
        status, out, _ = self.stays('--yes')
        self.assertEqual(status, 1); self.assertNotIn('start agent-bot.service', self.lines(self.asked))
        self.assertIn('was not started, so that it does not run with an open network', out); self.assertIn('sudo nobby network limit bot    then    sudo nobby run bot', out)

    def test_it_is_limited_before_its_first_start(self):
        status, out, _ = self.stays('--yes')
        asked = self.lines(self.asked)
        self.assertEqual(status, 0); self.assertLess(asked.index('enable --now nobby-host-proxy.service'), asked.index('start agent-bot.service'))
        self.assertTrue(os.path.exists(self.dropin()))

    def test_an_agent_the_harness_knows_is_told_of_the_egress_proxy_once_it_runs(self):
        from nobby_harness import keys_cli
        code = os.path.join(self.proj, 'dist'); os.makedirs(code); index = os.path.join(code, 'index.js'); open(index, 'w').close()
        ran = []
        saved = (keys_cli._own_command, keys_cli._sleep); self.addCleanup(lambda: (setattr(keys_cli, '_own_command', saved[0]), setattr(keys_cli, '_sleep', saved[1])))
        keys_cli._own_command, keys_cli._sleep = (lambda agent, argv, text: (ran.append(argv), (0, ''))[1]), (lambda s: None)
        base = ['--in-place', '--no-model', '--daemon', '--kind', 'openclaw', '--code', self.proj, '--', '/usr/bin/python3', index, 'gateway']
        status, out, err = self.agent('adopt', 'bot', '--yes', '--no-run', *base)
        self.assertEqual((status, err, ran), (0, '', [])); self.assertIn('kind = openclaw\n', self.hosts())
        self.assertIn('Once it runs, configure OpenClaw\'s own component for the egress proxy:  sudo nobby network limit bot', out)
        status, out, err = self.agent('adopt', 'bot2', '--yes', *base)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual([argv[2:5] for argv in ran], [['config', 'set', 'browser.ssrfPolicy.dangerouslyAllowPrivateNetwork'], ['config', 'set', 'browser.extraArgs']])
        self.assertEqual(ran[1][-1], '["--proxy-server=http://127.0.1.3:9401"]')
        self.assertIn('OpenClaw has a component that reads the egress proxy from its own settings', out); self.assertIn('DNS is allowed for it, as OpenClaw needs.', out)
        self.assertIn('127.0.0.53', self.read(self.dropin('bot2'))); self.assertIn('OpenClaw\'s own components were configured for the egress proxy', out)
        asked = self.lines(self.asked)
        self.assertLess(asked.index('start agent-bot2.service'), len(asked) - 1 - asked[::-1].index('restart agent-bot2.service'))

    def test_a_kind_is_one_the_harness_knows_and_is_kept_in_the_unit_whatever_its_network(self):
        from nobby_harness import agents
        base = ['adopt', 'bot', '--in-place', '--no-model', '--daemon', '--yes', '--no-run']
        status, _, err = self.agent(*base, '--kind', 'nobody', *self.command)
        self.assertEqual(status, 1); self.assertIn('does not support the agent kind "nobody"', err); self.assertIn('Nothing was written', err)
        self.assertEqual((os.listdir(self.units), self.hosts()), ([], None))
        status, _, err = self.agent(*base, '--network', 'open', '--kind', 'openclaw', *self.command)
        self.assertEqual((status, err), (0, ''))
        self.assertIn('\nEnvironment=NOBBY_AGENT=bot\nEnvironment=NOBBY_AGENT_KIND=openclaw\n', self.read(os.path.join(self.units, 'agent-bot.service')))
        self.assertEqual((agents.kind_of('bot', self.units), agents.kind_of('nobody-here', self.units), self.hosts()), ('openclaw', '', None))
# Network takes Adopt's setting up and helpers, not its tests: those are run once, in Adopt.
for _name in dir(Adopt):
    if _name.startswith('test_') and _name not in Network.__dict__: setattr(Network, _name, None)


class Names(unittest.TestCase):
    """The names adopt prints for the owner and the group of a directory it maps."""
    def test_a_uid_and_a_gid_are_printed_by_name_and_one_with_no_name_as_its_number(self):
        self.assertEqual((agent_cli._user_name(0), agent_cli._group_name(0)), ('root', 'root'))
        self.assertEqual((agent_cli._user_name(3999999), agent_cli._group_name(3999999)), ('3999999', '3999999'))
        self.assertIsNone(agent_cli._home_of(3999999))


if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
