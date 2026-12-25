# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Where nobby reads an agent's unit file (docs/design/unit-location.md). Three temporary directories are given in
place of /etc/systemd/system, /run/systemd/system and /usr/lib/systemd/system, in that order. systemd is not asked
anything a test depends on: systemctl show answers for units it does not have, and those keys are not compared.
Not tested here: an installed machine, a Debian package that installs a unit, and systemd's own choice of file."""
import contextlib, io, json, os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import agent_cli, agent_state, agents, cli, hosts_cli, unit_file, user_set, users
import systemd_mock

UNIT = """[Unit]
Description=Agent {name}

[Service]
Type=oneshot
User={user}
Group={user}
Environment=NOBBY_AGENT={name}
ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\
    --ro /etc/nobby-agents/{name} \\
    --rw /var/lib/nobby-agents/{name} \\
    -- /usr/bin/python3 /usr/share/agents/{name}/run.py
"""

class Location(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.etc, self.run, self.lib = (os.path.join(self.tmp.name, d) for d in ('etc', 'run', 'lib'))
        for d in (self.etc, self.lib): os.mkdir(d)                     # the directory under /run does not exist on every machine
        self.dirs = (self.etc, self.run, self.lib)
        systemd_mock.install(self, self.dirs)

    def as_installed(self):
        """The commands read the three directories and write in the first, as on an installed machine."""
        for module, name, value in ((agent_cli, 'UNITS', self.etc), (agent_cli, 'UNIT_DIRS', self.dirs), (user_set, 'UNITS', self.dirs)):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, value)

    def put(self, where, name, user='nobby-agents', text=None):
        path = os.path.join(where, f'agent-{name}.service')
        with open(path, 'w') as f: f.write(text if text is not None else UNIT.format(name=name, user=user))
        return path

    def dropin(self, where, name, file, text):
        d = os.path.join(where, f'agent-{name}.service.d'); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, file), 'w') as f: f.write(text)
        return os.path.join(d, file)

    def everything(self):
        found = []
        for d in self.dirs:
            for top, _, files in os.walk(d):
                for f in files:
                    with open(os.path.join(top, f)) as h: found.append(os.path.relpath(os.path.join(top, f), self.tmp.name) + ':' + h.read())
        return sorted(found)

    def test_the_unit_of_an_agent_is_the_file_in_the_first_directory_that_has_one(self):
        packaged, own = self.put(self.lib, 'mail'), self.put(self.etc, 'own')
        self.assertEqual((unit_file.find('mail', self.dirs), unit_file.find('own', self.dirs), unit_file.find('none', self.dirs)), (packaged, own, None))
        os.mkdir(self.run); generated = self.put(self.run, 'mail')
        self.assertEqual(unit_file.find('mail', self.dirs), generated)                    # /run before /usr/lib
        copy = self.put(self.etc, 'mail', user='_nobby-agent-mail')
        self.assertEqual(unit_file.find('mail', self.dirs), copy)                         # /etc before both
        self.assertEqual(users.of('mail', self.dirs), '_nobby-agent-mail')

    def test_nobby_writes_in_the_first_directory_and_a_unit_in_another_is_a_packaged_one(self):
        packaged, own = self.put(self.lib, 'mail'), self.put(self.etc, 'own')
        self.assertEqual(unit_file.path('mail', self.dirs), os.path.join(self.etc, 'agent-mail.service'))
        self.assertEqual((unit_file.packaged('mail', self.dirs), unit_file.packaged('own', self.dirs), unit_file.packaged('none', self.dirs)), (packaged, None, None))
        self.put(self.etc, 'mail')
        self.assertIsNone(unit_file.packaged('mail', self.dirs))                          # the administrator's copy is not a package's

    def test_one_directory_given_is_read_alone_and_the_installed_machine_has_three(self):
        self.assertEqual(unit_file.dirs(self.etc), (self.etc,))
        self.assertEqual(unit_file.dirs(), ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system'))
        self.assertEqual(unit_file.dirs('/etc/systemd/system'), unit_file.UNIT_DIRS)
        self.assertEqual(unit_file.absent('x', self.etc), f'no {self.etc}/agent-x.service')
        self.assertEqual(unit_file.absent('x'), 'no agent-x.service in /etc/systemd/system, /run/systemd/system or /usr/lib/systemd/system')

    def test_the_agents_of_a_machine_are_those_with_a_unit_in_any_directory_each_once(self):
        for name in ('mail', 'digest'): self.put(self.lib, name)
        self.put(self.etc, 'own'); self.put(self.etc, 'mail')
        open(os.path.join(self.lib, 'agent-mail.timer'), 'w').close(); open(os.path.join(self.lib, 'other.service'), 'w').close()
        self.assertEqual(unit_file.names(self.dirs), ['digest', 'mail', 'own'])
        self.assertEqual(agent_state.names(self.dirs), ['digest', 'mail', 'own'])
        os.rmdir(self.run) if os.path.isdir(self.run) else None
        gone = (os.path.join(self.tmp.name, 'absent'), self.run, self.lib)
        with self.assertRaises(agent_state.Unreadable): agent_state.names(gone)          # the first directory cannot be listed

    def test_dropins_are_read_from_every_directory_by_name_and_the_earlier_directory_decides_for_one_name(self):
        self.put(self.lib, 'mail')
        a = self.dropin(self.lib, 'mail', '10-a.conf', '[Service]\nUser=from-package\n')
        b = self.dropin(self.etc, 'mail', '20-b.conf', '[Service]\nMemoryMax=1G\n')
        self.assertEqual(unit_file.dropins('mail', self.dirs), [a, b])
        self.assertEqual(users.of('mail', self.dirs), 'from-package')
        c = self.dropin(self.etc, 'mail', '10-a.conf', '[Service]\nUser=from-administrator\n')
        self.assertEqual(unit_file.dropins('mail', self.dirs), [c, b])
        self.assertEqual(users.of('mail', self.dirs), 'from-administrator')

    def test_the_user_of_a_packaged_agent_and_the_agents_that_share_it(self):
        for name in ('mail', 'digest'): self.put(self.lib, name)
        self.put(self.etc, 'own', user='_nobby-agent-own')
        self.assertEqual(users.every(self.dirs), {'nobby-agents': ['digest', 'mail'], '_nobby-agent-own': ['own']})
        self.assertEqual(users.agents_of('nobby-agents', self.dirs, but='mail'), ['digest'])

    def test_list_json_and_show_json_have_a_packaged_agent_with_its_grants_and_the_file_systemd_uses(self):
        packaged = self.put(self.lib, 'mail'); self.put(self.lib, 'digest'); self.put(self.etc, 'own')
        with open(os.path.join(self.lib, 'agent-mail.timer'), 'w') as f: f.write('[Timer]\nOnCalendar=hourly\n')         # the package's timer, in the package's directory
        self.assertEqual([agent_state.row(n, self.dirs)['name'] for n in agent_state.names(self.dirs)], ['digest', 'mail', 'own'])
        s = agent_state.sections('mail', self.dirs)
        self.assertEqual((s['agent']['unit_file'], s['agent']['mode'], s['agent']['unit']), (packaged, 'scheduled', 'agent-mail.service'))
        self.assertEqual(s['grants']['paths'], [{'option': '--ro', 'path': '/etc/nobby-agents/mail'}, {'option': '--rw', 'path': '/var/lib/nobby-agents/mail'}])
        self.assertEqual((s['identity']['user'], s['identity']['shared_with']), ('nobby-agents', ['digest', 'own']))
        self.assertEqual(agent_state.sections('own', self.dirs)['agent']['unit_file'], os.path.join(self.etc, 'agent-own.service'))
        self.assertEqual(agent_state.sections('own', self.dirs)['agent']['mode'], 'manual')                    # no timer and no path unit starts it
        with self.assertRaises(agent_state.NotFound): agent_state.sections('none', self.dirs)

    def test_the_kind_and_the_grants_of_a_packaged_agent_are_read(self):
        self.put(self.lib, 'gate', text=UNIT.format(name='gate', user='u').replace('Environment=NOBBY_AGENT=gate', 'Environment=NOBBY_AGENT=gate\nEnvironment=NOBBY_AGENT_KIND=hermes'))
        self.assertEqual(agents.kind_of('gate', self.dirs), 'hermes')
        self.assertEqual(unit_file.grants('gate', self.dirs), [('--ro', '/etc/nobby-agents/gate'), ('--rw', '/var/lib/nobby-agents/gate')])
        self.assertFalse(unit_file.state_directory('gate', self.dirs))

    def test_adding_or_removing_one_grant_of_a_packaged_unit_writes_a_copy_and_what_writes_nothing_makes_none(self):
        packaged = self.put(self.lib, 'mail'); self.dropin(self.lib, 'mail', '10-a.conf', '[Service]\nMemoryMax=1G\n')
        with open(packaged) as f: was = f.read()
        before = self.everything()
        # The unit has no such grant, the unit has the grant already, a path that is not written, and the kind of an agent: no copy.
        self.assertEqual(unit_file.remove('mail', '--ro', '/srv/x', self.dirs), 'absent')
        self.assertEqual(unit_file.add('mail', '--ro', '/etc/nobby-agents/mail', self.dirs), 'there')
        self.assertIsNone(unit_file.add('mail', '--ro', '/srv/a b', self.dirs))
        self.assertFalse(agents.remember('mail', 'hermes', self.dirs[0]))
        self.assertEqual(self.everything(), before)
        self.assertEqual(os.listdir(self.etc), [])                                        # not a temporary file either
        copy = os.path.join(self.etc, 'agent-mail.service')
        self.assertEqual(unit_file.add('mail', '--ro', '/srv/x', self.dirs), 'added')
        with open(copy) as f: self.assertEqual(f.read(), was.replace('    -- ', '    --ro /srv/x \\\n    -- '))
        os.remove(copy)
        self.assertEqual(unit_file.remove('mail', '--ro', '/etc/nobby-agents/mail', self.dirs), 'removed')
        with open(copy) as f: self.assertEqual(f.read(), was.replace('    --ro /etc/nobby-agents/mail \\\n', ''))
        with open(packaged) as f: self.assertEqual(f.read(), was)
        self.assertEqual(os.listdir(self.etc), ['agent-mail.service'])

    def test_a_change_of_the_user_or_the_paths_of_a_packaged_unit_is_written_as_a_copy_in_the_first_directory(self):
        packaged = self.put(self.lib, 'mail'); os.chmod(packaged, 0o604)
        with open(packaged) as f: was = f.read()
        # Computing the text writes nothing.
        texts = unit_file.user_text('mail', 'u', 'g', self.dirs)
        self.assertEqual(texts, (was, was.replace('User=nobby-agents', 'User=u').replace('Group=nobby-agents', 'Group=g')))
        paths = unit_file.paths_text('mail', [('--ro', '/etc/nobby-agents/mail'), ('--rw', '/srv/x')], self.dirs)
        self.assertEqual(paths[0], was); self.assertIn('    --rw /srv/x \\\n', paths[1])
        self.assertEqual(os.listdir(self.etc), [])
        # set_user() returns the text of the package's file and writes the copy, with that file's mode.
        self.assertEqual(unit_file.set_user('mail', 'u', 'g', self.dirs), was)
        copy = os.path.join(self.etc, 'agent-mail.service')
        with open(copy) as f: self.assertEqual(f.read(), texts[1])
        with open(packaged) as f: self.assertEqual(f.read(), was)
        self.assertEqual((os.stat(copy).st_mode & 0o777, os.listdir(self.etc)), (0o604, ['agent-mail.service']))
        self.assertEqual((unit_file.find('mail', self.dirs), unit_file.packaged('mail', self.dirs), unit_file.others('mail', self.dirs)), (copy, None, [packaged]))
        # What undoes that write deletes the copy; without copy_of the text is written back, as for any unit.
        unit_file.put_back('mail', was, self.dirs, copy_of=packaged)
        self.assertEqual((os.listdir(self.etc), unit_file.packaged('mail', self.dirs)), ([], packaged))
        unit_file.put_back('mail', was, self.dirs, copy_of=packaged)                      # a copy that is not there: nothing, and no error
        # replace() compares with the file systemd uses: the package's, then the copy.
        self.assertFalse(unit_file.replace('mail', was + 'x', texts[1], self.dirs)); self.assertEqual(os.listdir(self.etc), [])
        self.assertTrue(unit_file.replace('mail', was, texts[1], self.dirs))
        self.assertFalse(unit_file.replace('mail', was, paths[1], self.dirs), 'the copy has another text than the package\'s file now')
        self.assertTrue(unit_file.replace('mail', texts[1], paths[1], self.dirs))
        with open(packaged) as f: self.assertEqual(f.read(), was)
        self.assertEqual(unit_file.set_user('mail', 'u', 'g', self.dirs), paths[1])
        self.assertEqual(unit_file.set_user('mail', 'u', 'g', self.dirs), '', 'no line changes: nothing is written')

    def test_what_is_said_before_a_copy_names_both_files_and_calls_only_a_file_under_usr_lib_a_packages(self):
        self.put(self.lib, 'mail'); self.put(self.etc, 'own')
        said = unit_file.copy_said('mail', self.dirs)
        self.assertEqual(said, [f"This agent's unit is {self.lib}/agent-mail.service. nobby changes no file there.",
                                f'It copies the unit to {self.etc}/agent-mail.service and changes the copy. systemd then uses the copy,',
                                "and a change to that file no longer changes this agent's unit."])
        self.assertEqual((unit_file.copy_said('own', self.dirs), unit_file.copy_said('none', self.dirs)), ([], []))

    def test_nobby_remove_refuses_a_packaged_agent_and_writes_nothing(self):
        packaged = self.put(self.lib, 'mail')
        self.as_installed()
        before = self.everything()
        for words in (['remove', 'mail'], ['remove', 'mail', '--purge', '--yes']):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(cli.main(words, out, err, io.StringIO('yes\n')), 1, words)
            self.assertEqual(out.getvalue(), '', words)
            self.assertEqual(err.getvalue(), f'nobby: the unit of the agent "mail" is {packaged}. nobby deletes a unit in {self.etc} only. Nothing was removed. '
                             'Remove that unit with what installed it.\n', words)
        self.assertEqual(self.everything(), before)
        self.assertEqual(agent_cli.packaged_said('a', '/usr/lib/systemd/system/agent-a.service'),
                         f'the unit of the agent "a" is /usr/lib/systemd/system/agent-a.service, which a package installed. nobby deletes a unit in {self.etc} only. '
                         'Nothing was removed. Remove that unit with what installed it. To find the package that owns it: dpkg-query -S /usr/lib/systemd/system/agent-a.service')
        self.assertNotIn('copy', agent_cli.packaged_said('a', '/usr/lib/systemd/system/agent-a.service'))
        with self.assertRaises(agent_cli.Refused): agent_cli.remove('mail', True, True, io.StringIO(), io.StringIO())
        self.assertEqual(self.everything(), before)

    def test_nobby_user_set_and_nobby_paths_reach_their_own_code_for_a_packaged_agent(self):
        # nobby_harness/cli.py refuses a packaged agent for the commands of CHANGES before their code runs: nobby remove alone.
        packaged = self.put(self.lib, 'mail')
        self.as_installed()
        self.addCleanup(setattr, user_set, '_root', user_set._root); user_set._root = lambda: True
        out, err = io.StringIO(), io.StringIO()
        cli.main(['user', 'set', 'mail', '--user', 'root'], out, err, io.StringIO('n\n'))
        self.assertNotIn('copy its unit first', err.getvalue())
        self.assertEqual(cli.CHANGES, (('remove',),))
        self.assertEqual(os.listdir(self.etc), [])

    # Issue 92: a unit of the same name outside the directory nobby writes in.
    def test_the_units_of_the_same_name_elsewhere_are_found_for_an_agent_whose_unit_nobby_writes(self):
        own, lower = self.put(self.etc, 'mail'), self.put(self.lib, 'mail')
        self.assertEqual(unit_file.others('mail', self.dirs), [lower])
        timer = os.path.join(self.lib, 'agent-mail.timer'); open(timer, 'w').close()
        os.mkdir(self.run); generated = self.put(self.run, 'mail')
        self.assertEqual(unit_file.others('mail', self.dirs), [generated, lower, timer])
        self.put(self.etc, 'own'); self.put(self.lib, 'packaged')
        self.assertEqual((unit_file.others('own', self.dirs), unit_file.others('packaged', self.dirs), unit_file.others('none', self.dirs)), ([], [], []))
        self.assertEqual(unit_file.others('mail', self.etc), [])                          # one directory given: it alone is read
        self.assertIsNone(unit_file.packaged('mail', self.dirs))                          # which is why remove did not refuse it before

    def test_a_timer_alone_elsewhere_and_a_masked_unit_elsewhere_are_found_and_one_directory_under_two_names_is_read_once(self):
        self.put(self.etc, 'mail'); timer = os.path.join(self.lib, 'agent-mail.timer'); open(timer, 'w').close()
        self.assertEqual(unit_file.others('mail', self.dirs), [timer])
        self.put(self.etc, 'gone'); masked = os.path.join(self.lib, 'agent-gone.service'); os.symlink('/dev/null', masked)
        self.assertEqual(unit_file.others('gone', self.dirs), [masked])
        link = os.path.join(self.tmp.name, 'lib-link'); os.symlink(self.lib, link)
        self.assertEqual(unit_file.others('mail', (self.etc, link, self.lib)), [os.path.join(link, 'agent-mail.timer')])
        etc_link = os.path.join(self.tmp.name, 'etc-link'); os.symlink(self.etc, etc_link)
        self.assertEqual(unit_file.others('mail', (self.etc, etc_link)), [])              # the directory nobby writes in, under another name

    def test_on_an_installed_machine_the_directories_are_systemds_own_answer_or_the_documented_list(self):
        for name, value in (('_searched', None), ('_unit_paths', lambda: ['/a', '/b'])):
            self.addCleanup(setattr, unit_file, name, getattr(unit_file, name)); setattr(unit_file, name, value)
        self.assertEqual(unit_file.search_path(), ('/a', '/b'))
        unit_file._searched = None; unit_file._unit_paths = lambda: None
        self.assertEqual(unit_file.search_path(), unit_file.SEARCH)
        for d in ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system', '/usr/local/lib/systemd/system', '/run/systemd/transient',
                  '/run/systemd/generator', '/etc/systemd/system.control'): self.assertIn(d, unit_file.SEARCH)
        calls = []
        unit_file._searched = None; unit_file._unit_paths = lambda: calls.append(1) or ['/a']
        unit_file.search_path(); unit_file.search_path(); self.assertEqual(len(calls), 1)

    def test_remove_refuses_an_agent_with_a_unit_of_its_name_elsewhere_before_it_stops_or_deletes_anything(self):
        own, lower = self.put(self.etc, 'mail'), self.put(self.lib, 'mail')
        self.dropin(self.etc, 'mail', '20-hosts.conf', '[Service]\nIPAddressDeny=any\n')
        self.as_installed()
        started = []
        real = agent_cli.subprocess.run
        self.addCleanup(setattr, agent_cli.subprocess, 'run', real); agent_cli.subprocess.run = lambda *a, **k: started.append(a) or real(['true'])
        before = self.everything()
        said = (f'the agent "mail" has its unit in {self.etc}, and a unit of the same name is at {lower}. Removing the agent would leave that unit in effect, '
                f'without the limits its own unit and drop-ins set. Nothing was removed. Remove that unit with what installed it, then run this command again.')
        for words in (['remove', 'mail'], ['remove', 'mail', '--purge', '--yes'], ['remove', 'mail', '--preview']):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(cli.main(words, out, err, io.StringIO('yes\n')), 1, words)
            self.assertEqual((out.getvalue(), err.getvalue()), ('', f'nobby: {said}\n'), words)
        out = io.StringIO()
        self.assertEqual(cli.main(['remove', 'mail', '--preview', '--json'], out, io.StringIO(), io.StringIO()), 1)
        doc = json.loads(out.getvalue()); self.assertEqual((doc['status'], doc['error']['code']), ('error', 'refused')); self.assertIn(said, doc['error']['message'])
        out = io.StringIO()
        self.assertEqual(cli.main(['remove', 'mail', '--yes', '--expect', 'a' * 64, '--json'], out, io.StringIO(), io.StringIO()), 1)
        self.assertEqual(json.loads(out.getvalue())['error']['code'], 'refused')          # the refusal, and not preview_changed
        self.assertEqual((self.everything(), started), (before, []))
        os.remove(lower)                                                                 # the other unit removed with what installed it: then it is an agent as any other
        self.assertEqual(unit_file.others('mail', self.dirs), [])

    def test_the_refusal_names_each_unit_and_the_package_query_only_for_one_under_usr_lib(self):
        self.assertEqual(agent_cli.elsewhere('a', ['/run/systemd/system/agent-a.service'], 'removed').count('dpkg-query'), 0)
        two = agent_cli.elsewhere('a', ['/run/systemd/system/agent-a.service', '/usr/lib/systemd/system/agent-a.service', '/usr/lib/systemd/system/agent-a.timer'], 'removed')
        self.assertIn('units of the same name are at /run/systemd/system/agent-a.service, /usr/lib/systemd/system/agent-a.service, /usr/lib/systemd/system/agent-a.timer.', two)
        self.assertIn('would leave those units in effect', two); self.assertIn('Remove those units with what installed them', two)
        self.assertTrue(two.endswith('To find the package that owns one: dpkg-query -S /usr/lib/systemd/system/agent-a.service'))
        for word in ('copy', 'package installed', 'generator', 'transient', 'rm ', 'mask'): self.assertNotIn(word, two)

    def test_show_show_json_and_check_state_the_unit_in_effect_and_the_others_of_its_name(self):
        own, lower = self.put(self.etc, 'mail'), self.put(self.lib, 'mail'); self.put(self.etc, 'own')
        self.assertEqual(agent_state.sections('mail', self.dirs)['agent']['other_unit_files'], [lower])
        self.assertEqual(agent_state.sections('own', self.dirs)['agent']['other_unit_files'], [])
        self.as_installed()
        about = '\n'.join(agent_cli.about('mail'))
        self.assertIn(f'{own} is in effect. Of the same name: {lower}\n', about)
        self.assertIn('systemd uses the first and not that file: a change to that file, as an upgrade of a package makes, does not change this agent.\n', about)
        self.assertIn(f'nobby has no command that goes back. By hand: compare the files, then sudo rm {own} && sudo systemctl daemon-reload.\n', about)
        self.assertIn(f'What {own} sets and that file does not is then no longer in effect: the agent\'s user and its paths, where nobby changed them.', about)
        for word in ('is in effect', 'goes back', 'sudo rm'): self.assertNotIn(word, '\n'.join(agent_cli.about('own')))
        out = io.StringIO(); self.assertEqual(agent_cli.check_units(out), 0)
        self.assertEqual(out.getvalue(), f'note   the agent "mail" has its unit in {self.etc}, which is the one in effect, and {lower} has the same name. '
                                         f'A change to that file, as an upgrade of a package makes, does not change this agent, and '
                                         f'nobby remove mail is refused while it is there (nobby show mail)\n')
        os.remove(lower); out = io.StringIO(); agent_cli.check_units(out)
        self.assertEqual(out.getvalue(), 'ok     no agent has a unit of its name in another directory\n')

    def test_new_and_adopt_refuse_the_name_of_a_packaged_agent(self):
        packaged = self.put(self.lib, 'mail')
        self.as_installed()
        before = self.everything()
        for run in (lambda: agent_cli.new('mail', 'python', False, False, io.StringIO()),
                    lambda: agent_cli.main(['adopt', 'mail', '--no-model', '--yes', '--', '/bin/true'], io.StringIO(), io.StringIO(), io.StringIO())):
            try: got = run()
            except agent_cli.Refused as e: got = str(e)
            if isinstance(got, str): self.assertEqual(got, f'there is an agent "mail" already: {packaged}. Nothing was changed.')
            else: self.assertEqual(got, 1)
        self.assertEqual(self.everything(), before)

    def test_the_network_commands_read_a_packaged_unit_and_write_their_dropin_in_the_first_directory(self):
        packaged = self.put(self.lib, 'mail')
        self.addCleanup(setattr, hosts_cli, 'DROPINS', hosts_cli.DROPINS); hosts_cli.DROPINS = self.dirs
        self.assertEqual(hosts_cli.unit('mail'), packaged)
        self.assertEqual(hosts_cli.dropin('mail'), os.path.join(self.etc, 'agent-mail.service.d', hosts_cli.DROPIN))
        hosts_cli._agent('mail')                                                          # found: no Refused
        with self.assertRaises(hosts_cli.Refused) as e: hosts_cli._agent('none')
        self.assertIn(f'no agent-none.service in {self.etc}, {self.run} or {self.lib}', str(e.exception))

    def test_a_single_directory_behaves_as_before(self):
        own = self.put(self.etc, 'own')
        self.assertEqual((unit_file.find('own', self.etc), unit_file.path('own', self.etc), unit_file.packaged('own', self.etc)), (own, own, None))
        self.assertEqual(unit_file.add('own', '--ro', '/srv/x', self.etc), 'added')
        self.assertIn(('--ro', '/srv/x'), unit_file.grants('own', self.etc))

if __name__ == '__main__': unittest.main()
