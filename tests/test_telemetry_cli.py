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
from nobby_harness import agent_cli, agents, keys_cli, telemetry_cli as feature, unit_file

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.units, self.home = os.path.join(self.tmp.name, 'units'), os.path.join(self.tmp.name, 'home', '.hermes')
        os.makedirs(self.units); os.makedirs(self.home)
        self.folder = os.path.join(self.home, 'plugins', 'nobby')
        self.config = os.path.join(self.home, 'config.yaml')
        with open(self.config, 'w') as f: f.write('plugins:\n  clone_timeout_seconds: 300\n  enabled: []\n  disabled:\n    - another\nmodel:\n  default: m\n')
        self.asked, self.ran, self.apart, self.running, self.fails = [], [], [], True, set()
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
        def apart(agent, argv):          # the same command for an agent that is stopped, in its own unit
            self.apart.append(argv[1:]); status = inside(agent, argv); self.ran.pop()
            return status
        saved = [(feature, n, getattr(feature, n)) for n in ('_systemctl', '_inside', '_apart', '_owner', '_sleep', 'SOURCE')]
        saved += [(unit_file, 'UNITS', unit_file.UNITS), (agent_cli, 'UNITS', agent_cli.UNITS), (agents, 'UNITS', agents.UNITS), (os, 'geteuid', os.geteuid)]
        self.addCleanup(lambda: [setattr(o, n, v) for o, n, v in saved])
        feature._systemctl, feature._inside, feature._apart, feature._sleep = systemctl, inside, apart, (lambda s: None)
        feature._owner, feature.SOURCE = (lambda agent, home=None: (os.getuid(), os.getgid())), os.path.join(REPO, 'plugins')
        unit_file.UNITS = agent_cli.UNITS = agents.UNITS = self.units
        os.geteuid = lambda: 0
        self.unit = unit_file.path('bot')
        self.write_unit()

    def write_unit(self, kind='hermes', grants=None):
        text = agent_cli.unit_text('bot', f'{self.home}/hermes-agent/.hermes/bin/hermes gateway run', None,
                                   grants or [('--ro', '/etc/nobby-agents/bot'), ('--rw', self.home)], stays=True, memory='1G', kind=kind)
        with open(self.unit, 'w') as f: f.write(text)

    def write_text(self, text):
        with open(self.unit, 'w') as f: f.write(text)

    def read(self, path):
        with open(path) as f: return f.read()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        return feature.main(list(argv), out, err), out.getvalue(), err.getvalue()

    def did(self, word): return [a for a in self.asked if a[0] == word]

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
        self.assertEqual((status, err, self.ran, self.apart), (0, '', [], [['plugins', 'enable', 'nobby']]))
        self.assertEqual((self.did('restart'), self.did('start')), ([], []))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, 'plugin.yaml'))); self.assertIn(('--ro', self.folder), unit_file.grants('bot'))
        self.assertIn('was not started', out); self.assertIn('when it is next started it loads the plugin', out)
        self.assertEqual(feature.status('bot'), 'on')
        status, out, err = self.cli('on', 'bot')
        self.assertEqual((status, len(self.apart)), (0, 1)); self.assertIn('It was on already', out)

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
        self.assertEqual((status, self.ran, self.apart, self.did('restart')), (0, [], [['plugins', 'remove', 'nobby']], []))
        self.assertEqual((self.read(self.unit), self.read(self.config), os.path.exists(self.folder)), (before, settings, False))
        self.assertIn('removed the plugin from its own settings', out); self.assertEqual(feature.status('bot'), 'off')

    def test_settings_that_name_a_plugin_whose_directory_is_missing_get_the_files_back_so_that_the_agents_own_command_can_remove_the_entry(self):
        settings = self.read(self.config)
        self.cli('on', 'bot'); self.running = False; shutil.rmtree(self.folder)
        seen = []
        apart = feature._apart
        def looking(agent, argv): seen.append(sorted(os.listdir(self.folder))); return apart(agent, argv)
        feature._apart = looking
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
