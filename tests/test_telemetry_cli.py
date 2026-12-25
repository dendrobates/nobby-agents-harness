#!/usr/bin/env python3
"""Tests of nobby telemetry on and off (nobby_harness/telemetry_cli.py): the harness's
plugin installed in an adopted agent of a kind that takes one, and removed
(docs/design/commands.md, docs/design/hermes-plugin.md).

Hermes Agent is a mock: a directory created here is its own directory, and its own commands are a
function that changes that directory's settings the way Hermes Agent 0.23.5 did in the trial
machine. systemd is a mock that records each request. Nothing leaves this
machine. Run: python3 tests/test_telemetry_cli.py
"""
import io, os, shutil, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
from nobby_harness import agent_cli, agents, keys_cli, systemd_reload, telemetry_cli as feature, unit_file

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.units, self.home = os.path.join(self.tmp.name, 'units'), os.path.join(self.tmp.name, 'home', '.hermes')
        os.makedirs(self.units); os.makedirs(self.home)
        self.folder = os.path.join(self.home, 'plugins', 'nobby')
        self.config = os.path.join(self.home, 'config.yaml')
        self.write_config()
        self.asked, self.ran, self.running, self.fails = [], [], True, set()
        def systemctl(*argv):
            self.asked.append(argv)
            return (0 if self.running else 3) if argv[0] == 'is-active' else 0
        def inside(agent, argv):
            self.ran.append((agent, argv))
            if argv[1:] and argv[2] in self.fails: return 1, 'it said why\nand this is its last line'
            with open(self.config) as f: text = f.read()
            if argv[1:] == ['plugins', 'enable', 'nobby']: text = text.replace('  enabled: []\n', '  enabled:\n    - nobby\n')
            if argv[1:] == ['plugins', 'remove', 'nobby']:
                text = text.replace('  enabled:\n    - nobby\n', '  enabled: []\n'); shutil.rmtree(self.folder, ignore_errors=True)
            with open(self.config, 'w') as f: f.write(text)
            return 0, 'done'
        saved = [(feature, n, getattr(feature, n)) for n in ('_systemctl', '_own_command', '_owner', 'SOURCE')]
        saved += [(unit_file, 'UNITS', unit_file.UNITS), (agent_cli, 'UNITS', agent_cli.UNITS), (agents, 'UNITS', agents.UNITS), (os, 'geteuid', os.geteuid)]
        self.addCleanup(lambda: [setattr(o, n, v) for o, n, v in saved])
        self.loads = True                                         # whether systemctl daemon-reload succeeds
        def reload(): self.asked.append(('daemon-reload',)); return self.loads
        self.addCleanup(setattr, systemd_reload, 'reload', systemd_reload.reload); systemd_reload.reload = reload
        feature._systemctl, feature._own_command = systemctl, inside          # the agent's own command: in a transient unit, running agent or not
        feature._owner, feature.SOURCE = (lambda agent, home=None: (os.getuid(), os.getgid())), os.path.join(REPO, 'plugins')
        unit_file.UNITS = agent_cli.UNITS = agents.UNITS = self.units
        os.geteuid = lambda: 0
        self.unit = unit_file.path('bot')
        self.write_unit()

    def write_config(self):
        with open(self.config, 'w') as f: f.write('plugins:\n  clone_timeout_seconds: 300\n  enabled: []\n  disabled:\n    - another\nmodel:\n  default: m\n')

    def write_unit(self, kind='hermes', grants=None):
        text = agent_cli.unit_text('bot', f'{self.home}/hermes-agent/.hermes/bin/hermes gateway run', None,
                                   grants or [('--ro', '/etc/nobby-agents/bot'), ('--rw', self.home)], stays=True, memory='1G', kind=kind)
        with open(self.unit, 'w') as f: f.write(text)

    def write_text(self, text):
        with open(self.unit, 'w') as f: f.write(text)

    def read(self, path):
        with open(path) as f: return f.read()

    def cli(self, *argv, answer=''):
        out, err = io.StringIO(), io.StringIO()
        return feature.main(list(argv), out, err, io.StringIO(answer)), out.getvalue(), err.getvalue()

    def did(self, word): return [a for a in self.asked if a[0] == word]

class OwnCommand(unittest.TestCase):
    def test_the_agents_own_command_is_run_in_a_transient_unit_for_that_agent_with_no_input(self):
        # docs/design/agent-configuration.md, decision 16: the one way of nobby keys, nobby network and nobby telemetry.
        from nobby_harness import own_command
        asked = []
        self.addCleanup(setattr, own_command, 'run', own_command.run)
        own_command.run = lambda agent, argv, text=None: (asked.append((agent, argv, text)), (4, 'said'))[1]
        self.assertEqual(feature._own_command('bot', ['/x/hermes', 'plugins', 'enable', 'nobby']), (4, 'said'))
        self.assertEqual(asked, [('bot', ['/x/hermes', 'plugins', 'enable', 'nobby'], None)])
        self.assertEqual(keys_cli._own_command('bot', ['/x/hermes', 'auth'], 'in'), (4, 'said'))
        self.assertEqual(asked[1], ('bot', ['/x/hermes', 'auth'], 'in'))

class On(Base):
    def test_on_installs_the_plugin_grants_its_directory_read_only_restarts_the_agent_and_enables_it(self):
        before = self.read(self.unit)
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, err), (0, ''))
        for name in ('plugin.yaml', '__init__.py'):
            self.assertEqual(self.read(os.path.join(self.folder, name)), self.read(os.path.join(REPO, 'plugins', 'hermes', name)))
        # The grant is last, after the one that makes Hermes Agent's own directory writable.
        self.assertEqual(self.read(self.unit), before.replace('    -- ', f'    --ro {self.folder} \\\n    -- '))
        self.assertEqual(unit_file.grants('bot')[-2:], [('--rw', self.home), ('--ro', self.folder)])
        self.assertEqual([a[0] for a in self.asked], ['is-active', 'daemon-reload', 'restart'], 'restarted once, after it was enabled and granted')
        self.assertEqual(self.ran, [('bot', [f'{self.home}/hermes-agent/.hermes/bin/hermes', 'plugins', 'enable', 'nobby'])])
        self.assertEqual(feature.status('bot'), 'on')
        self.assertIn('no content', out); self.assertIn('It can turn the plugin off in its own settings', out)

    def test_on_again_changes_nothing_and_does_not_restart_the_agent(self):
        self.cli('on', 'bot'); once = self.read(self.unit); self.asked.clear()
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, self.read(self.unit), self.did('restart')), (0, once, []))
        self.assertIn('It was on already', out); self.assertEqual(len(self.ran), 1, 'its own command is not run a second time')

    def test_for_an_agent_that_is_stopped_the_plugin_is_enabled_in_a_transient_unit_and_the_agent_is_not_started(self):
        self.running = False
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, err, [argv[1:] for _, argv in self.ran]), (0, '', [['plugins', 'enable', 'nobby']]))
        self.assertEqual((self.did('restart'), self.did('start')), ([], []))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, 'plugin.yaml'))); self.assertIn(('--ro', self.folder), unit_file.grants('bot'))
        self.assertIn('was not started', out); self.assertIn('when it is next started it loads the plugin', out)
        self.assertEqual(feature.status('bot'), 'on')
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, len(self.ran)), (0, 1)); self.assertIn('It was on already', out)

    def test_when_the_agents_own_command_fails_for_an_agent_that_is_stopped_it_says_so_and_exits_with_1(self):
        self.running = False; self.fails.add('enable')
        status, out, err = self.cli('on', 'bot')
        self.assertEqual(status, 1); self.assertIn('did not enable the plugin: and this is its last line', out)
        self.assertIn('To try again:  sudo nobby telemetry on bot', out); self.assertEqual(feature.status('bot'), 'partly')

    def test_when_the_agents_own_command_fails_it_prints_its_output_and_exits_with_1(self):
        self.fails.add('enable')
        status, out, err = self.cli('on', 'bot')
        self.assertEqual(status, 1); self.assertIn('did not enable the plugin: and this is its last line', out)
        self.assertEqual((len(self.ran), self.did('restart')), (1, []), 'it is not restarted for a plugin that was not enabled')

    def test_the_kind_is_read_from_the_unit_and_said_once_for_an_agent_adopted_before(self):
        self.write_unit(kind=None)
        status, out, err = self.cli('on', 'bot')
        self.assertEqual(status, 1); self.assertIn('does not know what kind of agent "bot" is', err); self.assertFalse(os.path.exists(self.folder))
        self.assertEqual(self.cli('on', 'bot', '--kind', 'hermes')[0], 0)
        self.assertIn('Environment=NOBBY_AGENT_KIND=hermes\n', self.read(self.unit))
        self.assertEqual(self.cli('on', 'bot')[0], 0)

    def test_a_kind_with_no_plugin_a_unit_it_does_not_change_and_an_agent_with_no_such_directory_are_refused_and_nothing_is_written(self):
        for change, said in ((lambda: self.write_unit(kind='openclaw'), 'has no telemetry plugin for OpenClaw'),
                             (lambda: self.write_unit(grants=[('--rw', '/var/lib/x')]), 'own directory is not among the grants'),
                             (lambda: self.write_text('[Service]\nEnvironment=NOBBY_AGENT=bot\nEnvironment=NOBBY_AGENT_KIND=hermes\nExecStart=/bin/true\n'), 'is not one this command changes')):
            change(); before = self.read(self.unit)
            status, out, err = self.cli('on', 'bot')
            self.assertEqual((status, out, self.read(self.unit), os.path.exists(self.folder), self.asked), (1, '', before, False, []), said)
            self.assertIn(said, err)
        self.assertEqual(self.cli('on', 'nobody')[0], 1)

    def test_on_refuses_a_plugin_directory_with_a_character_systemd_interprets_and_writes_nothing(self):
        home = os.path.join(self.tmp.name, 'a%b', '.hermes'); os.makedirs(home)
        self.write_unit(grants=[('--ro', '/etc/nobby-agents/bot'), ('--rw', home)]); before = self.read(self.unit)
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, out, self.read(self.unit), os.listdir(home), self.asked, self.ran), (1, '', before, [], [], []))
        self.assertIn(f'{home}/plugins/nobby has a percent sign (%) in its name, which nobby does not write into a unit: it is the directory of the plugin. Nothing was changed', err)

    def test_a_symbolic_link_the_agent_created_in_the_path_is_not_followed(self):
        elsewhere = os.path.join(self.tmp.name, 'elsewhere'); os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.home, 'plugins'))
        status, out, err = self.cli('on', 'bot')
        self.assertEqual(status, 1); self.assertIn('a symbolic link in the path is not followed', err)
        self.assertEqual(os.listdir(elsewhere), [])
        os.unlink(os.path.join(self.home, 'plugins')); os.makedirs(os.path.join(self.home, 'plugins')); os.symlink(elsewhere, self.folder)
        self.assertEqual(self.cli('on', 'bot')[0], 1); self.assertEqual(os.listdir(elsewhere), [])

    def test_it_needs_root_and_a_right_command_line(self):
        for argv in ((), ('on',), ('on', 'bot', 'more'), ('status', 'bot'), ('off', 'bot', '--kind', 'hermes'), ('on', 'bot', '--kind')):
            self.assertEqual(self.cli(*argv)[0], 2, argv)
        os.geteuid = lambda: 1000
        status, out, err = self.cli('on', 'bot'); self.assertEqual(status, 1); self.assertIn('run it with sudo', err)

class NotReloaded(Base):
    """systemctl daemon-reload fails after the unit was changed: what was written stays, the agent is not restarted,
    the command says what systemd has not loaded and exits 1."""
    SAID = "systemctl daemon-reload failed, so systemd has not loaded the change to agent-bot.service. The agent was not restarted.\nRun:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-bot.service\n"

    def test_on_does_not_restart_the_agent_which_would_load_the_plugin_from_a_directory_it_can_write(self):
        self.loads = False
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, err, self.did('restart')), (1, '', []))
        self.assertEqual(unit_file.grants('bot')[-1], ('--ro', self.folder))                 # the grant is written
        self.assertTrue(out.endswith(self.SAID + 'Then: sudo nobby telemetry on bot\n'), out)
        self.assertNotIn('the agent was restarted', out); self.assertNotIn('systemd uses it now', out)
        self.loads = True; self.asked.clear()                                                # the owner reloaded and restarted: on then has nothing to change
        status, out, _ = self.cli('on', 'bot')
        self.assertEqual((status, self.did('restart')), (0, [])); self.assertIn('It was on already', out)

    def test_off_removes_the_grant_and_nothing_else(self):
        before = self.read(self.unit)
        self.cli('on', 'bot'); self.asked.clear(); self.ran.clear(); self.loads = False
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, err, self.did('restart'), self.ran), (1, '', [], []))
        self.assertEqual((self.read(self.unit), os.path.isdir(self.folder)), (before, True))
        self.assertTrue(out.endswith(f'--ro {self.folder} is removed\n' + self.SAID + 'The plugin was not removed. Then: sudo nobby telemetry off bot\n'), out)
        self.assertNotIn('is turned off', out)


class Off(Base):
    def test_off_removes_the_grant_restarts_the_agent_and_removes_the_plugin_with_the_agents_own_command(self):
        before, settings = self.read(self.unit), self.read(self.config)
        self.cli('on', 'bot'); self.asked.clear(); self.ran.clear()
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual((self.read(self.unit), self.read(self.config), os.path.exists(self.folder)), (before, settings, False))
        self.assertEqual([a[0] for a in self.asked], ['daemon-reload', 'is-active', 'restart'])
        self.assertEqual([argv[1:] for _, argv in self.ran], [['plugins', 'remove', 'nobby']])
        self.assertEqual(feature.status('bot'), 'off'); self.assertIn('removed the plugin from its own settings', out)

    def test_off_for_an_agent_that_is_stopped_runs_the_agents_own_command_in_a_transient_unit_and_leaves_nothing(self):
        before, settings = self.read(self.unit), self.read(self.config)
        self.cli('on', 'bot'); self.running = False; self.ran.clear(); self.asked.clear()
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, [argv[1:] for _, argv in self.ran], self.did('restart')), (0, [['plugins', 'remove', 'nobby']], []))
        self.assertEqual((self.read(self.unit), self.read(self.config), os.path.exists(self.folder)), (before, settings, False))
        self.assertIn('removed the plugin from its own settings', out); self.assertEqual(feature.status('bot'), 'off')

    def test_settings_that_name_a_plugin_whose_directory_is_missing_get_the_files_back_so_that_the_agents_own_command_can_remove_the_entry(self):
        settings = self.read(self.config)
        self.cli('on', 'bot'); self.running = False; shutil.rmtree(self.folder)
        seen = []
        own = feature._own_command
        def looking(agent, argv): seen.append(sorted(os.listdir(self.folder))); return own(agent, argv)
        feature._own_command = looking
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, seen), (0, [['__init__.py', 'plugin.yaml']]))          # there when its own command ran
        self.assertEqual((self.read(self.config), os.path.exists(self.folder), feature.status('bot')), (settings, False, 'off'))

    def test_off_says_so_when_the_agents_own_command_fails_for_an_agent_that_is_stopped_and_still_removes_the_directory(self):
        self.cli('on', 'bot'); self.running = False; self.fails.add('remove')
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, os.path.exists(self.folder)), (0, False))
        self.assertIn('own command did not remove the plugin from its settings. It may still name a plugin that no longer exists.', out)

    def test_off_when_nothing_is_on_changes_nothing(self):
        before = self.read(self.unit)
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, self.read(self.unit), self.did('restart')), (0, before, []))
        self.assertIn('it had no grant for the plugin', out)

class Packaged(Base):
    """An agent whose unit a package installed (docs/design/unit-location.md): its unit file is in the second directory."""
    def setUp(self):
        super().setUp()
        self.lib = os.path.join(self.tmp.name, 'lib'); os.makedirs(self.lib)
        self.packaged = os.path.join(self.lib, 'agent-bot.service'); os.rename(self.unit, self.packaged)
        self.addCleanup(setattr, agent_cli, 'UNIT_DIRS', agent_cli.UNIT_DIRS)
        unit_file.UNITS = agents.UNITS = agent_cli.UNIT_DIRS = (self.units, self.lib)
        self.said = (f"This agent's unit is {self.packaged}. nobby changes no file there.\nIt copies the unit to {self.unit} and changes the copy. systemd then uses the copy,\n"
                     "and a change to that file no longer changes this agent's unit.\n")
        self.made = f'{self.unit} is a copy of {self.packaged} with the change, and systemd uses it now (nobby show bot).\n'

    def nothing(self, before):
        self.assertEqual((self.read(self.packaged), os.listdir(self.units), os.listdir(self.home), self.asked, self.ran), (before, [], ['config.yaml'], [], []))

    def test_on_asks_first_and_an_answer_that_is_not_yes_copies_no_plugin_and_changes_nothing(self):
        # Through release 0.8.6 only nobby_harness/cli.py refused a packaged agent, for the first word after the verb: with --kind hermes there, on()
        # copied the plugin, enabled it, printed that the grant was present and restarted the agent with the plugin directory writable to it.
        before = self.read(self.packaged)
        for words in (('on', '--kind', 'hermes', 'bot'), ('on', 'bot', '--kind', 'hermes'), ('on', 'bot')):
            for answer in ('', 'n\n'):
                status, out, err = self.cli(*words, answer=answer)
                self.assertEqual((status, out, err), (1, self.said + 'Change it? [y/N]: \nNothing was changed.\n', ''), words); self.nothing(before)

    def test_on_with_yes_writes_a_copy_with_the_grant_last_and_the_packages_file_is_as_it_was(self):
        before = self.read(self.packaged)
        for words, answer in ((('on', 'bot'), 'y\n'), (('on', '--kind', 'hermes', 'bot', '--yes'), ''), (('on', 'bot', '--yes', '--kind', 'hermes'), '')):
            if os.path.exists(self.unit): os.remove(self.unit)
            shutil.rmtree(self.folder, ignore_errors=True); self.write_config()
            status, out, err = self.cli(*words, answer=answer)
            self.assertEqual((status, err), (0, ''), words)
            self.assertEqual(self.read(self.packaged), before)
            self.assertEqual(self.read(self.unit), before.replace('    -- ', f'    --ro {self.folder} \\\n    -- '))
            self.assertTrue(out.startswith(self.said)); self.assertEqual('Change it? [y/N]: ' in out, bool(answer))
            self.assertIn(f'  unit      {self.unit}    --ro {self.folder}\n' + self.made, out)
            self.assertTrue(os.path.isfile(os.path.join(self.folder, 'plugin.yaml')))
        self.assertEqual(sorted(os.listdir(self.units)), ['agent-bot.service'])

    def test_the_kind_given_is_stored_in_the_copy(self):
        self.write_unit(kind=None); os.rename(self.unit, self.packaged); before = self.read(self.packaged)
        self.assertNotIn('NOBBY_AGENT_KIND', before)
        status, out, err = self.cli('on', 'bot', '--kind', 'hermes', '--yes')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.read(self.packaged), before)
        self.assertIn('Environment=NOBBY_AGENT_KIND=hermes\n', self.read(self.unit))
        self.assertEqual(self.cli('off', 'bot', '--yes')[0], 0, 'off finds the kind in the copy')

    def test_nobby_telemetry_on_asks_through_nobby_too(self):
        from nobby_harness import cli
        before = self.read(self.packaged)
        for words in (('on', '--kind', 'hermes', 'bot'), ('on', 'bot', '--kind', 'hermes')):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual((cli.main(['telemetry', *words], out, err, io.StringIO('n\n')), out.getvalue(), err.getvalue()),
                             (1, self.said + 'Change it? [y/N]: \nNothing was changed.\n', ''), words); self.nothing(before)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(['telemetry', 'on', 'bot'], out, err, io.StringIO('y\n')), 0); self.assertTrue(os.path.exists(self.unit))

    def test_on_for_a_packaged_unit_that_has_the_grant_asks_nothing_and_makes_no_copy(self):
        self.write_unit(grants=[('--ro', '/etc/nobby-agents/bot'), ('--rw', self.home), ('--ro', self.folder)]); os.rename(self.unit, self.packaged)
        before = self.read(self.packaged)
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, err), (0, '')); self.assertNotIn('Change it?', out); self.assertIn(f'  unit      {self.packaged}    --ro {self.folder}    already present', out)
        self.assertEqual((self.read(self.packaged), os.listdir(self.units)), (before, []))

    def test_off_asks_first_for_a_packaged_unit_that_has_the_grant_and_writes_a_copy_without_it(self):
        self.write_unit(grants=[('--ro', '/etc/nobby-agents/bot'), ('--rw', self.home), ('--ro', self.folder)]); os.rename(self.unit, self.packaged)
        before = self.read(self.packaged)
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, out, err), (1, self.said + 'Change it? [y/N]: \nNothing was changed.\n', '')); self.nothing(before)
        status, out, err = self.cli('off', 'bot', answer='yes\n')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.read(self.packaged), before)
        self.assertEqual(self.read(self.unit), before.replace(f'    --ro {self.folder} \\\n', ''))
        self.assertIn(f'--ro {self.folder} is removed\n' + self.made, out)

    def test_off_for_a_packaged_unit_without_the_grant_asks_nothing_and_makes_no_copy(self):
        before = self.read(self.packaged)
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, err), (0, '')); self.assertNotIn('Change it?', out); self.assertIn(f'  unit      {self.packaged}    it had no grant for the plugin', out)
        self.assertEqual((self.read(self.packaged), os.listdir(self.units)), (before, []))

    def test_a_packaged_unit_that_does_not_have_the_form_the_harness_writes_is_not_asked_about_and_not_copied(self):
        with open(self.packaged, 'a') as f: f.write('ExecStart=/bin/true\n')                 # a second ExecStart=: unit_file changes no such unit
        before = self.read(self.packaged)
        self.assertIsNone(unit_file.grants('bot'))
        for verb in ('on', 'off'):
            status, out, err = self.cli(verb, 'bot')
            self.assertEqual((status, out), (1, ''), verb); self.assertIn('nobby telemetry: the unit of "bot" is not', err)    # refused before the question is reached
        self.assertEqual((self.read(self.packaged), os.listdir(self.units)), (before, []))

    def test_a_copy_of_the_packaged_unit_in_the_first_directory_is_changed(self):
        shutil.copy(self.packaged, self.unit)
        status, out, err = self.cli('on', '--kind', 'hermes', 'bot')
        self.assertEqual((status, err), (0, '')); self.assertIn(f'    --ro {self.folder} \\\n', self.read(self.unit)); self.assertNotIn('Change it?', out)

class NotChanged(Base):
    """unit_file.add() and unit_file.remove() return None for a unit they do not change."""
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, unit_file, 'add', unit_file.add); self.addCleanup(setattr, unit_file, 'remove', unit_file.remove)

    def test_on_does_not_report_the_grant_as_present_and_does_not_restart_the_agent_when_the_unit_was_not_changed(self):
        unit_file.add = lambda *a, **k: None; before = self.read(self.unit)
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, err, self.read(self.unit), self.did('restart')), (1, '', before, []))
        self.assertNotIn('already present', out); self.assertNotIn('It was on already', out)
        self.assertIn(f'  unit      {self.unit}    not changed: it is not one this command changes\n', out)
        self.assertIn(f'The agent was not restarted. Until its unit has this line last among its sandbox grants, the agent can write the plugin\'s files:\n    --ro {self.folder} \\\n', out)

    def test_off_removes_nothing_and_restarts_nothing_when_the_unit_was_not_changed(self):
        self.cli('on', 'bot'); self.asked.clear(); self.ran.clear(); before = self.read(self.unit)
        unit_file.remove = lambda *a, **k: None
        status, out, err = self.cli('off', 'bot')
        self.assertEqual((status, err, self.read(self.unit), self.asked, self.ran, os.path.isdir(self.folder)), (1, '', before, [], [], True))
        self.assertIn(f'is not one this command changes. Nothing was changed. Remove this line from its sandbox grants:\n    --ro {self.folder} \\\n', out)

class Folder(Base):
    def test_folder_is_the_plugins_directory_when_any_part_of_the_plugin_is_installed_and_none_otherwise(self):
        self.assertIsNone(feature.directory('bot')); self.assertIsNone(feature.directory('nobody'))
        self.cli('on', 'bot'); self.assertEqual(feature.directory('bot'), self.folder)
        with open(self.config, 'w') as f: f.write(self.read(self.config).replace('  enabled:\n    - nobby\n', '  enabled: []\n'))
        self.assertEqual(feature.directory('bot'), self.folder)          # partly: the files and the grant are still there
        self.write_unit(kind='openclaw'); self.assertIsNone(feature.directory('bot'))

class Status(Base):
    def test_status_is_a_dash_for_an_agent_with_no_plugin_to_have_and_never_raises(self):
        self.assertEqual(feature.status('bot'), 'off')
        self.write_unit(kind='openclaw'); self.assertEqual(feature.status('bot'), '-')
        self.write_unit(kind=None); self.assertEqual(feature.status('bot'), '-')
        self.assertEqual(feature.status('nobody'), '-')

    def test_an_agent_that_turned_the_plugin_off_in_its_own_settings_is_partly(self):
        self.cli('on', 'bot')
        with open(self.config, 'w') as f: f.write(self.read(self.config).replace('  enabled:\n    - nobby\n', '  enabled: []\n'))
        self.assertEqual(feature.status('bot'), 'partly')


class TheOwnerOfThePlugin(unittest.TestCase):
    """The plugin's files are given to the owner of the directory they are written into: for an
    agent adopted in place that is not the agent's user (nobby_harness/idmap.py)."""
    def test_it_is_the_owner_of_the_agents_own_directory_on_disk(self):
        with tempfile.TemporaryDirectory() as home:
            st = os.stat(home)
            self.assertEqual(feature._owner('any', home), (st.st_uid, st.st_gid))

    def test_a_directory_that_is_not_there_is_refused(self):
        with self.assertRaises(feature.Refused): feature._owner('any', '/nowhere/at/all')


if __name__ == '__main__':
    unittest.main()
