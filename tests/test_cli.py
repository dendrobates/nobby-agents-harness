#!/usr/bin/env python3
"""Tests of the command line as a whole (docs/design/commands.md): nobby, the owner's one command
(nobby_harness/cli.py), nobby-agent, the command of an agent's own code
(nobby_harness/agent_command.py), and the name nobby-telemetry, which is supported until 0.9.

What each command does is tested with its own file. Here: that a command typed reaches the
part it belongs to with the names that module uses, and what help, --help and --version print.
The modules are mocks that record what they were passed. Nothing leaves this machine.
Run: python3 tests/test_cli.py
"""
import io, os, re, subprocess, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
import nobby_harness
import systemd_mock
from nobby_harness import agent_cli, agent_state, agent_command, approve_cli, cli, hosts_cli, keys_cli, model_cli, notify_cli, service_cli, telemetry_cli, user_cli

PARTS = (agent_cli, approve_cli, hosts_cli, keys_cli, model_cli, notify_cli, service_cli, telemetry_cli, user_cli)

class Base(unittest.TestCase):
    """Each part's main is replaced by one that records what it was passed and returns 0."""
    def setUp(self):
        self.handed = []
        for part in PARTS:
            self.addCleanup(setattr, part, 'main', part.main)
            part.main = (lambda part: lambda argv, *more: self.handed.append((part.__name__.split('.')[-1], list(argv))) or 0)(part)
        self.out, self.err = io.StringIO(), io.StringIO()
        self.addCleanup(setattr, cli.telemetry_read, 'check', cli.telemetry_read.check); cli.telemetry_read.check = lambda out: 0

    def nobby(self, *argv): return cli.main(list(argv), self.out, self.err, io.StringIO())
    def agent(self, *argv): return agent_command.main(list(argv), self.out, self.err, io.StringIO())

class Owner(Base):
    def test_a_verb_for_the_agent_itself_reaches_the_agents_part_with_the_word_it_knows(self):
        for typed, known in (('new', 'new'), ('adopt', 'adopt'), ('run', 'run'), ('show', 'show'), ('exec', 'exec'), ('remove', 'remove')):
            self.handed.clear()
            self.assertEqual(self.nobby(typed, 'mail', '--x'), 0)
            self.assertEqual(self.handed, [('agent_cli', [known, 'mail', '--x'])], typed)

    def test_a_verb_of_a_group_reaches_that_groups_part_with_the_word_it_knows(self):
        for typed, part, known in ((('network', 'limit', 'mail', 'example.com'), 'hosts_cli', ['limit', 'mail', 'example.com']),
                                   (('network', 'list'), 'hosts_cli', ['list']),
                                   (('network', 'show', 'mail'), 'hosts_cli', ['list', 'mail']),
                                   (('keys', 'add', 'hosted', '--cap', '9'), 'keys_cli', ['add', 'hosted', '--cap', '9']),
                                   (('keys', 'revoke', 'mail'), 'keys_cli', ['revoke', 'mail']),
                                   (('model', 'add'), 'model_cli', ['add']),
                                   (('model', 'ask', 'local', 'Hello'), 'model_cli', ['ask', 'local', 'Hello']),
                                   (('approvals', 'approve', 'ab12'), 'approve_cli', ['approve', 'ab12']),
                                   (('approvals', 'deny', 'ab12', 'not', 'now'), 'approve_cli', ['deny', 'ab12', 'not', 'now']),
                                   (('approvals', 'on', 'mail'), 'approve_cli', ['on', 'mail']), (('approvals', 'off', 'mail'), 'approve_cli', ['off', 'mail']),
                                   (('services', 'add', 'echo'), 'service_cli', ['add', 'echo']), (('telemetry', 'on', 'hermes'), 'telemetry_cli', ['on', 'hermes']),
                                   (('telemetry', 'off', 'hermes'), 'telemetry_cli', ['off', 'hermes']),
                                   (('telemetry', 'list'), 'telemetry_cli', ['list']),
                                   (('telemetry', 'show', 'hermes', '--since', 'yesterday'), 'telemetry_cli', ['show', 'hermes', '--since', 'yesterday']),
                                   (('notify', 'test', '4'), 'notify_cli', ['--test', '4'])):
            self.handed.clear()
            self.assertEqual(self.nobby(*typed), 0, typed)
            self.assertEqual(self.handed, [(part, known)], typed)

    def test_keys_grant_puts_the_token_into_an_agent_whose_kind_it_knows_and_shows_it_with_show_and_for_any_other(self):
        self.addCleanup(setattr, cli, 'kind_of', cli.kind_of); cli.kind_of = lambda agent: {'hermes': 'hermes'}.get(agent, '')
        self.nobby('keys', 'grant', 'hermes', 'hosted'); self.nobby('keys', 'grant', 'mail', 'hosted')
        self.nobby('keys', 'grant', 'hermes', 'hosted', '--show'); self.nobby('keys', 'grant', 'old', 'hosted', '--kind', 'openclaw')
        self.assertEqual(self.handed, [('keys_cli', ['grant', 'hermes', 'hosted', '--kind', 'hermes']), ('keys_cli', ['grant', 'mail', 'hosted', '--show']),
                                       ('keys_cli', ['grant', 'hermes', 'hosted', '--show']), ('keys_cli', ['grant', 'old', 'hosted', '--kind', 'openclaw'])])

    def test_network_list_is_every_agent_and_show_is_one(self):
        self.assertEqual((self.nobby('network', 'list', 'mail'), self.nobby('network', 'show'), self.handed), (2, 2, []))
        self.assertIn('nobby network show AGENT', self.err.getvalue())

    def test_check_runs_every_parts_own_check_and_is_1_when_one_finds_something(self):
        self.addCleanup(setattr, cli.notify, 'settings', cli.notify.settings); cli.notify.settings = lambda: ({}, 'notify')
        self.assertEqual(self.nobby('check'), 0)
        self.assertEqual(self.handed, [('user_cli', ['check']), ('approve_cli', ['check']), ('service_cli', ['check']), ('notify_cli', ['--check'])])
        service_cli.main = lambda argv, *more: 1
        self.assertEqual(self.nobby('check'), 1)
        self.assertEqual(self.nobby('check', 'more'), 2)

    def test_check_has_a_line_for_telemetry_and_is_1_when_the_telemetry_proxy_should_run_and_does_not(self):
        self.addCleanup(setattr, cli.notify, 'settings', cli.notify.settings); cli.notify.settings = lambda: ({}, 'notify')
        cli.telemetry_read.check = lambda out: print('the telemetry proxy is running', file=out) or 0
        self.assertEqual(self.nobby('check'), 0)
        self.assertIn('== telemetry\nthe telemetry proxy is running\n', self.out.getvalue())
        cli.telemetry_read.check = lambda out: 1
        self.assertEqual(self.nobby('check'), 1)

    def test_check_does_not_call_a_part_wrong_that_the_owner_never_set_up(self):
        def missing(): raise cli.config.Missing('no settings named "notify"')
        self.addCleanup(setattr, cli.notify, 'settings', cli.notify.settings); cli.notify.settings = missing
        self.assertEqual(self.nobby('check'), 0)
        self.assertEqual(self.handed, [('user_cli', ['check']), ('approve_cli', ['check']), ('service_cli', ['check'])])
        self.assertIn('notification settings', self.out.getvalue()); self.assertNotIn('WRONG', self.out.getvalue())

    def test_list_is_every_agent_with_its_kind_how_it_runs_its_state_and_its_network(self):
        with tempfile.TemporaryDirectory() as units:
            for name, lines in (('mail', 'ExecStart=/usr/libexec/nobby-agents-harness/sandbox -- /bin/x\n'),
                                ('hermes', 'Environment=NOBBY_AGENT_KIND=hermes\nExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n    --stays-up \\\n    -- /bin/x\n'), ('Not-An-Agent', '')):
                with open(os.path.join(units, f'agent-{name}.service'), 'w') as f: f.write(f'[Service]\nEnvironment=NOBBY_AGENT={name}\n{lines}')
            with open(os.path.join(units, 'agent-mail.timer'), 'w') as f: f.write('[Timer]\nOnCalendar=hourly\n')
            systemd_mock.install(self, units)
            with open(os.path.join(units, 'other.service'), 'w') as f: f.write('[Service]\n')
            for part, name, to in ((agent_cli, 'UNITS', units), (agent_state, 'show', lambda unit, properties: {'ActiveState': {'agent-hermes.service': 'active'}.get(unit, 'inactive')}),
                                   (agent_state, 'network', lambda agent, shown: 'limited' if agent == 'hermes' else 'open')):
                self.addCleanup(setattr, part, name, getattr(part, name)); setattr(part, name, to)
            self.assertEqual(self.nobby('list'), 0)
            rows = [line.split() for line in self.out.getvalue().splitlines()]
            self.assertEqual(rows[:3], [['AGENT', 'KIND', 'RUNS', 'STATE', 'NETWORK', 'TELEMETRY'], ['hermes', 'hermes', 'daemon', 'active', 'limited', '-'],
                                        ['mail', '-', 'scheduled', 'inactive', 'open', '-']])
            self.assertEqual(len(rows), 4)                # and one line that names the next command
            self.assertEqual(self.nobby('list', 'mail'), 2)
        self.out.truncate(0); self.out.seek(0)
        with tempfile.TemporaryDirectory() as units:
            self.addCleanup(setattr, agent_cli, 'UNITS', agent_cli.UNITS); agent_cli.UNITS = units
            self.assertEqual(self.nobby('list'), 0); self.assertIn('There is no agent on this machine', self.out.getvalue())

    def test_a_word_from_before_and_a_group_with_no_verb_get_that_parts_usage_and_2(self):
        for typed, shown in ((('see', 'mail'), 'nobby show AGENT'), (('approvals', 'yes', 'ab12'), 'nobby approvals approve ID'),
                             (('keys', 'give', 'mail', 'hosted'), 'nobby keys grant'), (('model',), 'nobby model add'),
                             (('services', 'setup', 'echo'), 'nobby services add'), (('notify',), 'nobby notify test')):
            self.err.truncate(0); self.err.seek(0)
            self.assertEqual(self.nobby(*typed), 2, typed)
            self.assertIn(shown, self.err.getvalue(), typed)
        self.assertEqual(self.handed, [])

    def test_no_words_at_all_is_every_command_on_standard_error_and_2(self):
        self.assertEqual(self.nobby(), 2)
        self.assertEqual(self.out.getvalue(), '')
        for line in ('nobby new AGENT', 'nobby network limit AGENT', 'nobby keys grant', 'nobby model ask', 'nobby approvals list',
                     'nobby services list', 'nobby notify test', 'nobby check', 'nobby help [GROUP]', 'nobby --version'):
            self.assertIn(line, self.err.getvalue())

    def test_help_is_every_command_on_standard_output_and_0_and_help_for_a_group_is_that_group(self):
        for typed in (('help',), ('--help',), ('-h',)):
            self.out.truncate(0); self.out.seek(0)
            self.assertEqual(self.nobby(*typed), 0)
            self.assertIn('nobby new AGENT', self.out.getvalue()); self.assertIn('nobby services add', self.out.getvalue())
        self.out.truncate(0); self.out.seek(0)
        self.assertEqual(self.nobby('help', 'network'), 0)
        self.assertIn('nobby network allow', self.out.getvalue()); self.assertNotIn('nobby keys', self.out.getvalue())
        self.assertEqual((self.nobby('help', 'nothing-of-that-name'), self.err.getvalue() != ''), (2, True))

    def test_help_after_a_command_or_a_group_is_its_usage_and_0_and_nothing_is_done(self):
        for typed, shown in ((('adopt', 'mail', '--help'), 'nobby adopt AGENT'), (('network', '--help'), 'nobby network limit'),
                             (('keys', 'grant', '-h'), 'nobby keys grant'), (('notify', '--help'), 'nobby notify test'), (('check', '--help'), 'nobby check')):
            self.out.truncate(0); self.out.seek(0)
            self.assertEqual(self.nobby(*typed), 0, typed)
            self.assertIn(shown, self.out.getvalue(), typed)
        self.assertEqual((self.handed, self.err.getvalue()), ([], ''))

    def test_help_after_the_two_dashes_belongs_to_the_agents_command(self):
        self.assertEqual(self.nobby('exec', 'mail', '--', '/bin/ls', '--help'), 0)
        self.assertEqual(self.handed, [('agent_cli', ['exec', 'mail', '--', '/bin/ls', '--help'])])

    def test_version_says_the_harnesss_version_and_it_is_the_changelogs(self):
        self.assertEqual(self.nobby('--version'), 0)
        self.assertEqual(self.out.getvalue(), f'nobby {nobby_harness.__version__}\n')
        with open(os.path.join(REPO, 'packaging', 'debian', 'changelog')) as f: first = f.readline()
        self.assertEqual(nobby_harness.__version__, re.match(r'\S+ \(([^)-]+)', first).group(1))

    def test_run_with_another_command_starts_it_the_way_the_units_own_is_started(self):
        with tempfile.TemporaryDirectory() as d:
            helper, said = os.path.join(d, 'run-agent'), os.path.join(d, 'said')
            with open(helper, 'w') as f: f.write(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{said}"\nexit 5\n')
            os.chmod(helper, 0o755)
            self.addCleanup(setattr, agent_cli, 'RUN_AGENT', agent_cli.RUN_AGENT); agent_cli.RUN_AGENT = helper
            self.assertEqual(self.nobby('run', 'mail', '--', '/bin/echo', 'hello'), 5)
            with open(said) as f: self.assertEqual(f.read(), 'mail -- /bin/echo hello\n')
            self.assertEqual(self.nobby('run', 'mail', 'x', '--', '/bin/echo'), 2)
        self.assertEqual(self.handed, [])
        self.nobby('run', 'mail')
        self.assertEqual(self.handed, [('agent_cli', ['run', 'mail'])])

class Kind(unittest.TestCase):
    """Where an agent's kind is stored: one line of its unit (nobby_harness/agents)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.unit = os.path.join(self.tmp.name, 'agent-bot.service')

    def write(self, *lines):
        with open(self.unit, 'w') as f: f.write('\n'.join(('[Service]', *lines, 'ExecStart=/bin/true', '')))
        os.chmod(self.unit, 0o644)

    def read(self):
        with open(self.unit) as f: return f.read()

    def test_the_kind_is_read_from_the_unit_and_is_nothing_when_the_unit_says_none_or_one_the_harness_does_not_know(self):
        from nobby_harness import agents
        self.assertEqual(agents.kind_of('bot', self.tmp.name), '')                  # no unit
        self.write('Environment=NOBBY_AGENT=bot'); self.assertEqual(agents.kind_of('bot', self.tmp.name), '')
        self.write('Environment=NOBBY_AGENT=bot', 'Environment=NOBBY_AGENT_KIND=hermes'); self.assertEqual(agents.kind_of('bot', self.tmp.name), 'hermes')
        self.write('Environment=NOBBY_AGENT=bot', 'Environment=NOBBY_AGENT_KIND=../other'); self.assertEqual(agents.kind_of('bot', self.tmp.name), '')

    def test_an_agent_adopted_before_the_kind_was_kept_gets_the_line_once_under_its_name_and_nothing_else_changes(self):
        from nobby_harness import agents
        self.write('User=someone', 'Environment=NOBBY_AGENT=bot', 'MemoryMax=2G')
        before = self.read()
        self.assertTrue(agents.remember('bot', 'hermes', self.tmp.name))
        self.assertEqual(self.read(), before.replace('Environment=NOBBY_AGENT=bot\n', 'Environment=NOBBY_AGENT=bot\nEnvironment=NOBBY_AGENT_KIND=hermes\n'))
        self.assertEqual(os.stat(self.unit).st_mode & 0o777, 0o644)
        once = self.read(); self.assertTrue(agents.remember('bot', 'hermes', self.tmp.name)); self.assertEqual(self.read(), once)
        self.assertTrue(agents.remember('bot', 'openclaw', self.tmp.name)); self.assertEqual(self.read().count('NOBBY_AGENT_KIND='), 1)
        self.assertEqual(agents.kind_of('bot', self.tmp.name), 'openclaw')

    def test_a_unit_that_does_not_name_its_agent_and_an_agent_with_no_unit_are_left_alone(self):
        from nobby_harness import agents
        self.write('User=someone'); before = self.read()
        self.assertFalse(agents.remember('bot', 'hermes', self.tmp.name)); self.assertEqual(self.read(), before)
        self.assertFalse(agents.remember('nobody', 'hermes', self.tmp.name)); self.assertEqual(os.listdir(self.tmp.name), ['agent-bot.service'])
        # The kind is written as a line of the unit: one that is not a kind of the harness, a newline in it or not, is never written.
        before = self.read()
        for kind in ('other', 'hermes\nExecStartPre=/bin/true', ''):
            with self.assertRaises(KeyError): agents.remember('bot', kind, self.tmp.name)
        self.assertEqual(self.read(), before)

class AgentsOwn(Base):
    def test_each_command_reaches_its_part(self):
        # step and note are the command's own (agent_command.record); the other two are parts the owner's command has too.
        self.addCleanup(setattr, agent_command, 'record', agent_command.record)
        agent_command.record = lambda argv, err=None: self.handed.append(('agent_command', list(argv))) or 0
        for typed, part, known in ((('step', 'fetch', '--', '/bin/true'), 'agent_command', ['step', 'fetch', '--', '/bin/true']),
                                   (('note', 'done', 'n=1'), 'agent_command', ['note', 'done', 'n=1']),
                                   (('notify', 'Title', 'Message', '4'), 'notify_cli', ['Title', 'Message', '4']),
                                   (('ask', 'local', 'Hello'), 'model_cli', ['ask', 'local', 'Hello'])):
            self.handed.clear()
            self.assertEqual(self.agent(*typed), 0, typed)
            self.assertEqual(self.handed, [(part, known)], typed)

    def test_the_owners_checks_of_notifications_are_not_an_agents(self):
        self.assertEqual((self.agent('notify', '--check'), self.agent('notify', '--test'), self.agent('notify'), self.handed), (2, 2, 2, []))

    def test_help_and_version_and_a_command_it_has_not(self):
        self.assertEqual(self.agent('--help'), 0); self.assertIn('nobby-agent step NAME', self.out.getvalue())
        self.assertEqual(self.agent('--version'), 0); self.assertIn(f'nobby-agent {nobby_harness.__version__}', self.out.getvalue())
        self.assertEqual(self.agent('adopt', 'mail'), 2); self.assertIn('nobby-agent note NAME', self.err.getvalue())
        self.assertEqual(self.agent(), 2)

class Scripts(unittest.TestCase):
    """The files in bin themselves."""
    def run_it(self, name, *argv):
        env = {**os.environ, 'PYTHONPATH': REPO, 'NOBBY_OTEL': 'off'}
        return subprocess.run([os.path.join(REPO, 'bin', name), *argv], env=env, capture_output=True, text=True, timeout=60, cwd='/')

    def test_the_commands_are_nobby_nobby_agent_and_the_kept_name_and_no_other(self):
        self.assertEqual(sorted(os.listdir(os.path.join(REPO, 'bin'))), ['nobby', 'nobby-agent', 'nobby-telemetry'])
        for name in os.listdir(os.path.join(REPO, 'bin')): self.assertTrue(os.access(os.path.join(REPO, 'bin', name), os.X_OK), name)

    def test_nobby_help_and_version_run_as_anyone(self):
        r = self.run_it('nobby', 'help'); self.assertEqual((r.returncode, r.stderr), (0, '')); self.assertIn('nobby remove AGENT', r.stdout)
        r = self.run_it('nobby', '--version'); self.assertEqual((r.returncode, r.stdout), (0, f'nobby {nobby_harness.__version__}\n'))
        self.assertEqual(self.run_it('nobby').returncode, 2)

    def test_nobby_agent_runs_a_step_and_gives_the_commands_own_status(self):
        r = self.run_it('nobby-agent', 'step', 'try', '--', '/bin/sh', '-c', 'echo said; exit 4')
        self.assertEqual((r.returncode, r.stdout), (4, 'said\n'))
        self.assertEqual(self.run_it('nobby-agent', 'note', 'done').returncode, 0)

    def test_the_name_from_before_still_runs_a_step_and_a_note(self):
        r = self.run_it('nobby-telemetry', 'step', 'try', '--', '/bin/sh', '-c', 'echo said; exit 4')
        self.assertEqual((r.returncode, r.stdout), (4, 'said\n'))
        self.assertEqual(self.run_it('nobby-telemetry', 'note', 'done').returncode, 0)

class ManPages(unittest.TestCase):
    """The man pages name the commands there are (docs/design/commands.md): a page for nobby,
    one for each group, and one for nobby-agent."""
    DEBIAN = os.path.join(REPO, 'packaging', 'debian')

    def page(self, name):
        with open(os.path.join(self.DEBIAN, name + '.1')) as f: return f.read()

    def synopsis(self, name):
        text = self.page(name)
        return text[text.index('.SH SYNOPSIS'):text.index('.SH DESCRIPTION')]

    def test_every_page_the_package_installs_is_there_and_every_page_there_is_installed(self):
        listed = []
        for package in ('nobby-agents-harness', 'nobby-desktop'):                    # each binary package that installs a page
            with open(os.path.join(self.DEBIAN, f'{package}.manpages')) as f: listed += f.read().split()
        there = sorted(f'debian/{n}' for n in os.listdir(self.DEBIAN) if n.endswith('.1'))
        self.assertEqual(sorted(listed), there)
        self.assertEqual(there, sorted(f'debian/{n}.1' for n in ['nobby', 'nobby-agent', 'nobby-desktop'] + [f'nobby-{g}' for g in cli.GROUPS]))

    def test_the_page_of_nobby_has_every_command_of_an_agent_and_of_the_whole_machine(self):
        text = self.synopsis('nobby')
        for verb in list(cli.AGENT) + ['list', 'check', 'help', 'notify test']: self.assertIn(f'.B nobby {verb}\n', text, verb)
        for group in cli.GROUPS: self.assertIn(f'.BR nobby-{group} (1)', self.page('nobby'), group)

    def test_the_page_of_a_group_has_each_of_its_commands_as_it_is_typed(self):
        for group, (module, verbs, summary) in cli.GROUPS.items():
            text = self.synopsis(f'nobby-{group}')
            for verb in verbs: self.assertIn(f'.B nobby {group} {verb}\n', text, (group, verb))
            typed = set(re.findall(rf'^\.B nobby {group} (\S+)$', text, re.M))
            self.assertEqual(typed, set(verbs), group)

    def test_the_page_of_nobby_agent_has_each_of_its_commands(self):
        text = self.synopsis('nobby-agent')
        for line in agent_command.USAGE.splitlines(): self.assertIn(f'.B nobby-agent {line.split()[1]}\n', text, line)

    def test_no_page_names_a_command_that_is_gone(self):
        for name in os.listdir(self.DEBIAN):
            if not name.endswith('.1'): continue
            with open(os.path.join(self.DEBIAN, name)) as f: text = f.read()
            for gone in (r'nobby-(hosts|run-agent)', r'nobby-(approve|service|keys|model) [a-z]', r'nobby-agent (adopt|new|run|see|in|remove)\b',
                         r'stays\\-up', 'the way out', 'administrator'):
                self.assertIsNone(re.search(gone, text), (name, gone))

class Guides(unittest.TestCase):
    """The guides, the README and the examples name commands there are. The dated records in
    docs/design and docs/trials keep the names of their time and are not read here."""
    def texts(self):
        import glob
        paths = [os.path.join(REPO, 'README.md'), os.path.join(REPO, 'packaging', 'README.md'), os.path.join(REPO, 'examples', 'README.md')]
        paths += sorted(glob.glob(os.path.join(REPO, 'docs', '*.md'))) + sorted(glob.glob(os.path.join(REPO, 'examples', '*', 'README.md')))
        for path in paths:
            with open(path) as f: yield os.path.relpath(path, REPO), f.read()

    def test_every_nobby_command_a_guide_names_is_one_there_is(self):
        first = set(cli.AGENT) | set(cli.GROUPS) | {'list', 'check', 'help', 'notify'}
        for name, text in self.texts():
            for word, then in re.findall(r'`?(?:sudo )?nobby ([a-z]+)(?: ([a-z]+))?', text):
                self.assertIn(word, first, (name, word))
                if word in cli.GROUPS: self.assertNotIn(then, ('setup', 'give', 'token', 'yes', 'no'), (name, word, then))

    def test_no_guide_names_a_command_or_an_option_that_is_gone(self):
        for name, text in self.texts():
            for gone in (r'nobby-(hosts|run-agent)\b', r'nobby-(approve|service|keys|model) [a-z]', r'`nobby-(approve|service|keys|model)`',
                         r'nobby-agent (adopt|new|run|see|in|remove)\b', r'nobby-telemetry (step|note)', r'--stays-up', r'--long-running', r'--groups\b', r'--resolver', r'--as (KIND|openclaw|hermes)',
                         r'--limited\b', 'the way out', 'administrator'):
                self.assertIsNone(re.search(gone, text), (name, gone))

class Units(unittest.TestCase):
    """The harness's own units run as accounts the package creates. A unit that names an account
    that does not exist does not start: systemd fails it with status 217."""
    def test_every_user_and_group_a_unit_names_is_one_the_package_makes(self):
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.postinst')) as f: made = f.read()
        units = os.path.join(REPO, 'units')
        seen = 0
        for path in sorted(os.path.join(d, f) for d, _, files in os.walk(units) for f in files):      # the units, and the drop-ins in their directories
            name = os.path.relpath(path, units)
            with open(path) as f: lines = f.read().splitlines()
            for line in lines:
                key, _, value = line.partition('=')
                if key not in ('User', 'Group', 'SupplementaryGroups'): continue
                for account in value.split() or ['']:
                    seen += 1
                    self.assertRegex(account, r'\A[a-z][a-z0-9-]*(%i)?\Z', (name, line))          # one word: a name with a space is no account
                    if '%i' in account: continue                                                   # created by nobby services add, for each service
                    self.assertRegex(made, rf'(?m)^\s*(adduser|addgroup|getent (passwd|group)) .*\b{re.escape(account)}\b|^\s+{re.escape(account)}\s*$', (name, account))
        self.assertGreaterEqual(seen, 6)

if __name__ == '__main__':
    unittest.main()
