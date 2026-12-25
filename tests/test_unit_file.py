#!/usr/bin/env python3
"""Tests of nobby_harness/unit_file.py: a sandbox grant added to an agent's unit and removed
again, and of nobby approvals on and off, which use it (docs/design/commands.md).

The units are files in a directory made here, and systemd is not called. Nothing leaves
this machine. Run: python3 tests/test_unit_file.py
"""
import io, os, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
TOP = tempfile.mkdtemp(prefix='nobby-unit-file-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
os.environ['NOBBY_HARNESS_APPROVALS'] = os.path.join(TOP, 'approvals')
from nobby_harness import agent_cli, approval, approve_cli, paths, systemd_reload, unit_file

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, unit_file, 'UNITS', unit_file.UNITS); unit_file.UNITS = self.tmp.name
        self.unit = unit_file.path('mail')

    def write(self, text, mode=0o644):
        with open(self.unit, 'w') as f: f.write(text)
        os.chmod(self.unit, mode)

    def read(self):
        with open(self.unit) as f: return f.read()

    def written(self): self.write(agent_cli.unit_text('mail', '/usr/bin/python3 agent.py', None))

class TheUser(Base):
    """User= and Group=, set by nobby user set."""
    def test_both_lines_are_set_and_nothing_else_changes_and_the_earlier_text_puts_it_back(self):
        self.written(); before = self.read()
        self.assertEqual(unit_file.set_user('mail', '_nobby-agent-mail', 'g'), before)
        self.assertEqual(self.read(), before.replace('User=nobby-agents', 'User=_nobby-agent-mail').replace('Group=nobby-agents', 'Group=g'))
        unit_file.put_back('mail', before)
        self.assertEqual(self.read(), before)

    def test_the_values_it_has_already_write_nothing(self):
        self.written(); os.chmod(self.unit, 0o444); at = os.stat(self.unit).st_mtime_ns
        self.assertEqual(unit_file.set_user('mail', 'nobby-agents', 'nobby-agents'), '')
        self.assertEqual(os.stat(self.unit).st_mtime_ns, at)

    def test_a_unit_without_a_group_line_gets_one_after_the_user(self):
        self.written(); self.write(self.read().replace('Group=nobby-agents\n', ''))
        self.assertIsNotNone(unit_file.set_user('mail', 'u', 'g'))
        self.assertIn('User=u\nGroup=g\n', self.read())

    def test_a_unit_the_harness_did_not_write_or_with_no_user_line_or_two_is_left(self):
        for text in ('[Service]\nUser=x\nExecStart=/usr/bin/true\n', None):
            if text: self.write(text)
            self.assertIsNone(unit_file.set_user('mail', 'u', 'g'))
        self.written(); whole = self.read()
        for text in (whole.replace('User=nobby-agents\n', ''), whole.replace('User=nobby-agents\n', 'User=a\nUser=b\n')):
            self.write(text); self.assertIsNone(unit_file.set_user('mail', 'u', 'g')); self.assertEqual(self.read(), text)

    R = '/run/nobby-agents-harness/idmap/mail'
    MAPPED = ([f'RequiresMountsFor={R}/1'], ['TemporaryFileSystem=/home/p:mode=0755', f'BindPaths={R}/1:/home/p/a'], '/home/p')

    def test_the_lines_for_mapped_directories_are_written_after_the_description_and_after_the_group(self):
        self.written()
        unit_file.set_user('mail', 'u', 'g', mapped=self.MAPPED, root=self.R)
        text = self.read()
        self.assertIn(f'Description=Agent: mail\n{unit_file.MAPPED_UNIT[0]}\n{unit_file.MAPPED_UNIT[1]}\nRequiresMountsFor={self.R}/1\n\n[Service]', text)
        self.assertIn(f'Group=g\n{unit_file.MAPPED_SERVICE[0]}\n{unit_file.MAPPED_SERVICE[1]}\nTemporaryFileSystem=/home/p:mode=0755\nBindPaths={self.R}/1:/home/p/a\nEnvironment=HOME=/home/p\n', text)
        self.assertIsNotNone(unit_file.grants('mail'))                       # still a unit the harness changes

    def test_they_replace_the_ones_written_before_and_none_takes_them_out(self):
        self.written(); plain = self.read()
        unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=self.MAPPED, root=self.R); once = self.read()
        self.assertEqual(unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=self.MAPPED, root=self.R), '')
        unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=([f'RequiresMountsFor={self.R}/1 {self.R}/2'], [f'BindPaths={self.R}/1:/a {self.R}/2:/b'], None), root=self.R)
        text = self.read()
        self.assertEqual((text.count('RequiresMountsFor='), text.count('BindPaths='), text.count('TemporaryFileSystem='), text.count('Environment=HOME=')), (1, 1, 0, 0))
        unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=([], [], None), root=self.R)
        self.assertEqual(self.read(), plain)
        unit_file.set_user('mail', 'nobby-agents', 'nobby-agents')           # without mapped the lines are left as they are
        self.assertEqual(self.read(), plain)

    def test_lines_of_those_kinds_that_the_owner_wrote_are_kept(self):
        self.written()
        self.write(self.read().replace('[Service]\n', '[Service]\nTemporaryFileSystem=/var/cache/x\nBindPaths=/srv/a:/srv/b\nEnvironment=HOME=/srv/home\n').replace('Description=Agent: mail\n', 'Description=Agent: mail\nRequiresMountsFor=/srv/a\n'))
        unit_file.set_user('mail', 'u', 'g', mapped=self.MAPPED, root=self.R)
        unit_file.set_user('mail', 'u', 'g', mapped=([], [], None), root=self.R)
        for line in ('TemporaryFileSystem=/var/cache/x\n', 'BindPaths=/srv/a:/srv/b\n', 'Environment=HOME=/srv/home\n', 'RequiresMountsFor=/srv/a\n'): self.assertIn(line, self.read())
        self.assertNotIn(self.R, self.read())

    def test_the_unit_nobby_adopt_writes_for_an_agent_in_place_has_the_same_lines(self):
        self.write(agent_cli.unit_text('mail', '/usr/bin/true', None, state=False, mapped=(self.MAPPED[0], self.MAPPED[1]), home='/home/p')); adopted = self.read()
        self.assertEqual(unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=self.MAPPED, root=self.R), '')
        unit_file.set_user('mail', 'nobby-agents', 'nobby-agents', mapped=([], [], None), root=self.R)
        self.assertEqual(self.read(), agent_cli.unit_text('mail', '/usr/bin/true', None, state=False))
        self.assertNotEqual(self.read(), adopted)

    def test_the_mode_of_the_unit_is_kept(self):
        self.written(); os.chmod(self.unit, 0o640)
        unit_file.set_user('mail', 'u', 'g')
        self.assertEqual(os.stat(self.unit).st_mode & 0o777, 0o640)

    def test_whether_the_unit_has_a_state_directory(self):
        self.written(); self.assertTrue(unit_file.state_directory('mail'))
        self.write(agent_cli.unit_text('mail', '/usr/bin/true', None, state=False)); self.assertFalse(unit_file.state_directory('mail'))
        self.assertFalse(unit_file.state_directory('no-such-agent'))


class Grants(Base):
    def test_a_grant_is_added_last_before_the_command_and_nothing_else_changes(self):
        self.written(); before = self.read()
        self.assertEqual(unit_file.add('mail', '--ro', '/etc/x.conf'), 'added')
        after = self.read()
        self.assertEqual(after, before.replace('    -- /usr/bin/python3 agent.py', '    --ro /etc/x.conf \\\n    -- /usr/bin/python3 agent.py'))
        self.assertEqual(unit_file.grants('mail')[-1], ('--ro', '/etc/x.conf'))
        self.assertEqual(os.stat(self.unit).st_mode & 0o777, 0o644)

    def test_a_grant_that_is_there_is_not_added_twice(self):
        self.written(); unit_file.add('mail', '--ro', '/etc/x.conf'); once = self.read()
        self.assertEqual((unit_file.add('mail', '--ro', '/etc/x.conf'), self.read()), ('there', once))
        self.assertEqual(unit_file.add('mail', '--rw', '/etc/x.conf'), 'added')        # another option is another grant

    def test_a_grant_is_taken_out_and_the_unit_is_as_it_was(self):
        self.written(); before = self.read()
        unit_file.add('mail', '--ro', '/etc/x.conf')
        self.assertEqual((unit_file.remove('mail', '--ro', '/etc/x.conf'), self.read()), ('removed', before))
        self.assertEqual((unit_file.remove('mail', '--ro', '/etc/x.conf'), self.read()), ('absent', before))

    def test_the_units_of_new_and_of_adopt_for_a_daemon_agent_are_ones_it_changes(self):
        self.write(agent_cli.unit_text('mail', '/x/gateway run', None, [('--ro', '/etc/a'), ('--tmp', '/home/u'), ('--rw', '/home/u/.x')],
                                       stays=True, memory='1G', groups='g', kind='hermes'))
        self.assertEqual(unit_file.grants('mail'), [('--daemon', None), ('--cgroup', None), ('--ro', '/etc/a'), ('--tmp', '/home/u'), ('--rw', '/home/u/.x')])
        self.assertEqual(unit_file.add('mail', '--ro', '/home/u/.x/plugins/nobby'), 'added')
        self.assertEqual(unit_file.grants('mail')[-2:], [('--rw', '/home/u/.x'), ('--ro', '/home/u/.x/plugins/nobby')])

    def test_a_unit_the_harness_did_not_write_and_an_agent_with_no_unit_are_left_alone(self):
        for text in ('[Service]\nExecStart=/usr/bin/python3 agent.py\n',                                           # no sandbox
                     '[Service]\nExecStart=/x/sandbox \\\n    --ro "/etc/a b" \\\n    -- /bin/true\n',                # a quoted path
                     '[Service]\nExecStart=/x/sandbox \\\n    --ro /etc/a \\\n# a note\n    -- /bin/true\n',          # something between
                     '[Service]\nExecStart=/x/sandbox \\\n    --ro /etc/a \\\n    -- /bin/true\nExecStart=/bin/true\n',   # two commands
                     '[Service]\nExecStart=/x/sandbox \\\n    --ro /etc/a \\\n'):                                      # no command
            self.write(text)
            self.assertEqual((unit_file.add('mail', '--ro', '/etc/x'), unit_file.remove('mail', '--ro', '/etc/a'), unit_file.grants('mail'), self.read()),
                             (None, None, None, text))
        self.assertEqual((unit_file.add('nobody', '--ro', '/etc/x'), unit_file.grants('nobody')), (None, None))
        self.assertEqual(os.listdir(self.tmp.name), ['agent-mail.service'])

    def test_a_path_with_a_space_or_a_backslash_is_not_written(self):
        self.written(); before = self.read()
        for value in ('/etc/a b', '/etc/a\\', '/etc/a\n    --rw /', ''):
            self.assertEqual((unit_file.add('mail', '--ro', value), self.read()), (None, before), value)

    def test_add_writes_no_path_with_a_percent_sign_a_dollar_sign_or_a_quotation_mark(self):
        self.written(); before = self.read()
        for value in ('/etc/a%b', '/etc/%h', '/etc/a$b', '/etc/${HOME}', '/etc/a"b', "/etc/a'b", '/etc/a\tb', '/etc/a\x07b'):
            self.assertEqual((unit_file.add('mail', '--ro', value), self.read()), (None, before), value)

    def test_add_writes_a_path_with_a_hyphen_an_underscore_a_dot_a_plus_an_at_sign_a_comma_and_a_colon(self):
        self.written()
        self.assertEqual(unit_file.add('mail', '--ro', '/etc/a-b_c.d+e@f,g:h'), 'added')
        self.assertIn('    --ro /etc/a-b_c.d+e@f,g:h \\\n    -- ', self.read())

class Refuses(unittest.TestCase):
    """unit_file.refuses(): the characters of a path that no command writes into a unit."""
    def test_refuses_names_the_character_and_the_path_for_each_character_systemd_interprets(self):
        for path, what in (('/d/a%b', 'a percent sign (%)'), ('/d/a$b', 'a dollar sign ($)'), ('/d/a\\', 'a backslash (\\)'), ('/d/a"b', 'a double quotation mark (")'),
                           ("/d/a'b", "a single quotation mark (')"), ('/d/a b', 'a space'), ('/d/a\tb', 'a tab'), ('/d/a\nb', 'a line feed'), ('/d/a\rb', 'a carriage return'),
                           ('/d/a\x07b', 'the control character U+0007'), ('/d/a\x7fb', 'the control character U+007F'), ('/d/a\u00a0b', 'the whitespace character U+00A0'),
                           ('/d/a\udc80b', 'a byte that is not UTF-8')):
            for mapped in (False, True):
                said = unit_file.refuses(path, mapped=mapped)
                self.assertIn(f' has {what} in its name, which nobby does not write into a unit', said, repr(path))
                self.assertTrue(said.isprintable(), repr(said)); said.encode()           # the reason can be printed, whatever the path has
        self.assertTrue(unit_file.refuses('/d/a%b').startswith('/d/a%b has '))
        self.assertTrue(unit_file.refuses('/d/a\nb').startswith('/d/a\\nb has '))

    def test_refuses_names_the_first_such_character_of_a_path_that_has_two(self):
        self.assertIn('a dollar sign', unit_file.refuses('/d/a$b%c')); self.assertIn('a percent sign', unit_file.refuses('/d/a%b$c:d', mapped=True))

    def test_a_path_with_a_hyphen_an_underscore_a_dot_a_plus_an_at_sign_a_comma_or_a_letter_that_is_not_ascii_is_not_refused(self):
        for path in ('/', '/srv/a-b_c.d+e@f,g', '/srv/caf\u00e9/=~#!&()[]{};*?<>|^'):
            self.assertIsNone(unit_file.refuses(path), path); self.assertIsNone(unit_file.refuses(path, mapped=True), path)

    def test_a_colon_is_refused_only_in_a_path_that_gets_an_id_mapped_mount(self):
        self.assertIsNone(unit_file.refuses('/srv/2026-12-23T10:00'))
        said = unit_file.refuses('/srv/2026-12-23T10:00', mapped=True)
        self.assertTrue(said.startswith('/srv/2026-12-23T10:00 has a colon (:) in its name and needs an ID-mapped mount'), said)

class Approvals(Base):
    """nobby approvals on and off: the two grants in the agent's unit."""
    def setUp(self):
        super().setUp()
        os.makedirs(paths.ETC, exist_ok=True)
        c = approve_cli
        saved = (c._user_of, c._group, c._reread, os.geteuid, os.chown)
        self.addCleanup(lambda: (setattr(c, '_user_of', saved[0]), setattr(c, '_group', saved[1]), setattr(c, '_reread', saved[2]),
                                 setattr(os, 'geteuid', saved[3]), setattr(os, 'chown', saved[4])))
        self.reread = []
        c._user_of, c._group, c._reread = (lambda agent: ('_nobby-agent-' + agent, os.getuid())), (lambda: (os.getgid(), ['owner'])), (lambda agent, out: self.reread.append(agent))
        self.loads = True                                         # whether systemctl daemon-reload succeeds
        self.addCleanup(setattr, systemd_reload, 'reload', systemd_reload.reload); systemd_reload.reload = lambda: self.loads
        os.geteuid, os.chown = (lambda: 0), (lambda *a: None)
        self.two = [('--rw', approval.directory('mail', 'requests')), ('--ro', paths.etc('approvals.conf'))]

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        return approve_cli.main(list(argv), out, err), out.getvalue(), err.getvalue()

    def test_when_systemd_does_not_reload_the_grants_stay_written_the_agent_is_not_restarted_and_the_status_is_1(self):
        self.written(); self.loads = False
        status, out, err = self.cli('on', 'mail')
        self.assertEqual((status, err, self.reread), (1, '', []))
        self.assertEqual(unit_file.grants('mail')[-2:], self.two)
        self.assertTrue(out.endswith("systemctl daemon-reload failed, so systemd has not loaded the change to agent-mail.service. The agent was not restarted.\nRun:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-mail.service\n"), out)
        status, out, err = self.cli('off', 'mail')
        self.assertEqual((status, err, self.reread), (1, '', []))
        self.assertTrue(out.endswith("systemctl daemon-reload failed, so systemd has not loaded the change to agent-mail.service. The agent was not restarted.\nRun:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-mail.service\n"), out)
        self.loads = True                                         # once systemd reloads: on writes, reloads and restarts as before
        self.assertEqual((self.cli('on', 'mail')[0], self.reread), (0, ['mail']))

    def test_on_writes_the_two_grants_into_the_unit_and_has_systemd_read_it_again(self):
        self.written()
        status, out, err = self.cli('on', 'mail')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(unit_file.grants('mail')[-2:], self.two)
        self.assertIn('added to its unit', out); self.assertEqual(self.reread, ['mail'])
        self.assertTrue(os.path.isdir(approval.directory('mail', 'requests')))

    def test_on_again_changes_nothing_and_does_not_start_the_agent_again(self):
        self.written(); self.cli('on', 'mail'); once = self.read(); self.reread.clear()
        status, out, err = self.cli('on', 'mail')
        self.assertEqual((status, self.read(), self.reread), (0, once, [])); self.assertIn('has the two grants already', out)

    def test_off_takes_the_two_grants_out_and_keeps_the_requests(self):
        self.written(); before = self.read(); self.cli('on', 'mail'); self.reread.clear()
        status, out, err = self.cli('off', 'mail')
        self.assertEqual((status, err, self.read(), self.reread), (0, '', before, ['mail']))
        self.assertTrue(os.path.isdir(approval.directory('mail', 'requests'))); self.assertIn('are retained', out)
        status, out, err = self.cli('off', 'mail')
        self.assertEqual(status, 0); self.assertIn('has neither grant', out)

    def test_a_unit_the_harness_did_not_write_is_left_alone_and_the_two_lines_are_printed(self):
        self.write('[Service]\nExecStart=/usr/bin/python3 agent.py\n'); before = self.read()
        status, out, err = self.cli('on', 'mail')
        self.assertEqual((status, self.read(), self.reread), (0, before, []))
        for option, path in self.two: self.assertIn(f'    {option} {path} \\', out)
        status, out, err = self.cli('off', 'mail')
        self.assertEqual((status, self.read()), (0, before)); self.assertIn('Remove these two lines', out)

    def test_off_needs_root(self):
        os.geteuid = lambda: 1000
        self.written(); status, out, err = self.cli('off', 'mail')
        self.assertEqual(status, 1); self.assertIn('run it with sudo', err)

if __name__ == '__main__':
    unittest.main()
