#!/usr/bin/env python3
"""Tests of nobby paths add and nobby paths remove (nobby_harness/paths_cli.py) and of
unit_file.set_paths().

Every directory the commands write in is created here. What the commands ask of systemd is
written down by mocks of user_set._systemctl and idmap._systemctl, and the state of a unit
is answered from a dictionary. Which paths need an ID-mapped mount is answered by a mock of
idmap.plan, from the paths a test names; idmap.write, idmap.of and idmap.remove are the
real ones, on a directory made here. So these prove which lines the unit gets, in which order,
which mount units are written and what is asked of systemd. They do not prove that a mount is
made or that an agent reaches a path: no systemd runs here.
Run: python3 tests/test_paths_cli.py
"""
import grp, io, json, os, shutil, sys, tempfile, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
TOP = tempfile.mkdtemp(prefix='nobby-paths-test-')
for var, d in (('NOBBY_AGENTS_ETC', 'etc'), ('NOBBY_AGENTS_STATE', 'state'), ('NOBBY_HARNESS_APPROVALS', 'approvals'), ('NOBBY_HARNESS_SERVICES_RUN', 'run')):
    os.environ[var] = os.path.join(TOP, d)
sys.path.insert(0, REPO)
from nobby_harness import agent_cli, approve_cli, change, cli, idmap, paths, paths_cli, telemetry_cli, unit_file, user_set, users


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TOP, ignore_errors=True)
        self.units, self.data = os.path.join(TOP, 'units'), os.path.join(TOP, 'data')
        for d in (self.units, self.data, paths.ETC, paths.STATE): os.makedirs(d)
        self.asked, self.state, self.mapped, self.mount_fails, self.transient, self.cannot = [], {}, [], None, [], {}
        self.unknown = False                         # whether mount information cannot be read
        self.differs, self.busy = None, set()        # what idmap.check() finds of a started mount; the mount points whose mount does not stop
        def systemctl(*argv, wait=None):
            self.asked.append(' '.join(argv))
            if argv[0] == 'stop': self.state[argv[1]] = 'inactive'
            if argv[0] == 'start': self.state[argv[1]] = 'active'
            return not (argv[0] == 'daemon-reload' and self.state.get('reload-fails'))
        def plan(grants, uid, gid):
            found = sorted({p for o, p in grants if p in self.mapped})
            return [(p, 1000, 1000) for p in found if not any(p != q and p.startswith(q + '/') for q in found)], []
        def start(names, points=(), *more):
            self.asked.append('start-mounts ' + ' '.join(names))
            return (names[0], self.mount_fails) if self.mount_fails else None
        for module, name, value in ((paths_cli, 'UNITS', self.units), (user_set, 'UNITS', self.units), (users, 'UNITS', self.units), (idmap, 'UNITS', self.units),
                                    (agent_cli, 'UNITS', self.units), (paths_cli, '_root', lambda: True), (user_set, '_systemctl', systemctl),
                                    (idmap, '_systemctl', lambda *a, wait=None: (self.asked.append('idmap ' + ' '.join(a)) or True, '')),
                                    (user_set, '_state', lambda what: self.state.get(what, 'inactive')), (user_set, '_transient', lambda agent: self.transient),
                                    (idmap, 'plan', plan), (idmap, 'start', start), (idmap, 'check', lambda *a: self.differs), (idmap, 'mounted', lambda point: None if self.unknown else point in self.busy), (idmap, 'foreign', lambda path, o, g, most=3: (0, [])),
                                    (users, 'resolve', lambda user: (4000, 4001, user)), (telemetry_cli, 'directory', lambda agent, units=None: None),
                                    (paths_cli, '_can', lambda uid, gid, how, path: how not in self.cannot.get(path, ''))):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, value)

    def place(self, name):
        path = os.path.join(self.data, name); os.makedirs(path, exist_ok=True); return path

    def copied(self, name='mail', extra=()):
        """An agent that runs from a copy: a state directory, its settings and its state granted."""
        grants = [('--ro', paths.etc(name)), ('--rw', paths.state(name)), *extra]
        with open(os.path.join(self.units, f'agent-{name}.service'), 'w') as f:
            f.write(agent_cli.unit_text(name, '/usr/bin/python3 agent.py', {'name': 'local', 'key': None}, grants, user=f'_nobby-agent-{name}', group=f'_nobby-agent-{name}'))
        os.chmod(f.name, 0o644)
        return f.name

    def in_place(self, name='bot', extra=()):
        """An agent adopted in place, with one mount unit for its code directory."""
        code = self.place('code'); self.mapped.append(code)
        mounts = [(code, 1000, 1000)]
        grants = [('--ro', paths.etc(name)), ('--ro', code), *extra]
        with open(os.path.join(self.units, f'agent-{name}.service'), 'w') as f:
            f.write(agent_cli.unit_text(name, '/usr/bin/python3 run.py', None, grants, user=f'_nobby-agent-{name}', group=f'_nobby-agent-{name}', state=False,
                                        workdir=code, mapped=idmap.lines(name, mounts, []), home='/home/someone'))
        os.chmod(f.name, 0o644)
        idmap.write(name, mounts, 4000, 4001)
        return f.name, code

    def run_it(self, *argv, answer='y\n'):
        out, err = io.StringIO(), io.StringIO()
        status = cli.main(['paths', *argv], out, err, io.StringIO(answer))
        return status, out.getvalue(), err.getvalue()

    def lines(self, unit):
        with open(unit) as f: return f.read().split('\n')

    def grants(self, name): return [(o, p) for o, p in unit_file.grants(name, self.units) if p and p.startswith('/')]


class Add(Base):
    def test_add_writes_one_line_after_the_paths_the_unit_has_and_before_the_model_and_the_command(self):
        unit, docs = self.copied(), self.place('docs')
        status, out, err = self.run_it('add', 'mail', '--ro', docs)
        self.assertEqual((status, err), (0, ''))
        lines = self.lines(unit); at = lines.index(f'    --ro {docs} \\')
        self.assertEqual(lines[at - 1], f'    --rw {paths.state("mail")} \\')
        self.assertEqual(lines[at + 1:at + 3], ['    --model local \\', '    -- /usr/bin/python3 agent.py'])
        self.assertEqual(self.asked, ['daemon-reload'])
        self.assertIn('--ro, added', out)

    def test_several_paths_of_both_options_are_added_in_one_command(self):
        self.copied(); a, b = self.place('a'), self.place('b')
        self.assertEqual(self.run_it('add', 'mail', '--ro', a, '--rw', b, '--yes', answer='')[0], 0)
        self.assertEqual(self.grants('mail')[2:], [('--ro', a), ('--rw', b)])

    def test_a_directory_is_written_before_a_path_inside_it_that_the_unit_already_has(self):
        top = self.place('top'); inner = self.place('top/inner')
        self.copied(extra=[('--ro', inner)])
        self.assertEqual(self.run_it('add', 'mail', '--rw', top)[0], 0)
        got = self.grants('mail')
        self.assertLess(got.index(('--rw', top)), got.index(('--ro', inner)))

    def test_rw_for_a_path_the_unit_has_read_only_sets_that_line_and_adds_none(self):
        docs = self.place('docs'); self.copied(extra=[('--ro', docs)])
        status, out, _ = self.run_it('add', 'mail', '--rw', docs)
        self.assertEqual(status, 0)
        self.assertEqual([g for g in self.grants('mail') if g[1] == docs], [('--rw', docs)])
        self.assertIn('--rw, in place of --ro', out)

    def test_ro_for_a_path_the_unit_has_writable_changes_nothing_and_asks_nothing(self):
        docs = self.place('docs'); unit = self.copied(extra=[('--rw', docs)]); before = self.lines(unit)
        status, out, _ = self.run_it('add', 'mail', '--ro', docs, answer='')
        self.assertEqual((status, self.lines(unit), self.asked), (0, before, []))
        self.assertIn('may write it already', out)

    def test_a_path_the_unit_has_with_the_same_option_changes_nothing_and_needs_no_root(self):
        docs = self.place('docs'); unit = self.copied(extra=[('--ro', docs)]); before = self.lines(unit)
        paths_cli._root = lambda: False
        status, out, _ = self.run_it('add', 'mail', '--ro', docs, answer='')
        self.assertEqual((status, self.lines(unit)), (0, before))
        self.assertIn('Nothing to change', out)

    def test_an_answer_other_than_yes_changes_nothing_and_exits_1(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit)
        status, out, _ = self.run_it('add', 'mail', '--ro', docs, answer='n\n')
        self.assertEqual((status, self.lines(unit), self.asked), (1, before, []))
        self.assertIn('Nothing was changed.', out)

    def test_a_path_that_is_relative_absent_or_has_a_space_is_refused_and_nothing_is_written(self):
        unit = self.copied(); before = self.lines(unit); spaced = self.place('with space')
        for path, said in (('docs', 'does not begin with /'), (os.path.join(self.data, 'none'), 'there is no'), (spaced, 'a space')):
            status, _, err = self.run_it('add', 'mail', '--ro', path)
            self.assertEqual(status, 1, path); self.assertIn(said, err); self.assertEqual(self.lines(unit), before)

    def test_add_refuses_a_path_with_a_character_systemd_interprets_at_the_preview_as_at_the_apply_and_names_it(self):
        unit = self.copied(); before = self.lines(unit)
        for name, said in (('a%b', 'a percent sign (%)'), ('%h', 'a percent sign (%)'), ('a$b', 'a dollar sign ($)'), ('a\\', 'a backslash (\\)'), ('a"b', 'a double quotation mark (")'),
                           ("a'b", "a single quotation mark (')"), ('a\tb', 'a tab'), ('a\x07b', 'the control character U+0007')):
            path = self.place(name)
            for more in (('--preview',), ()):
                status, out, err = self.run_it('add', 'mail', '--rw', path, *more)
                self.assertEqual((status, self.lines(unit), self.asked), (1, before, []), (name, more))
                self.assertIn(f'has {said} in its name, which nobby does not write into a unit. Nothing was changed.', err)
            self.assertIn(self.data + '/', err)                  # the path is named
        status, doc, _ = Preview.doc(self, 'add', 'mail', '--ro', self.place('a%b'), '--preview', '--json')
        self.assertEqual((status, doc['error']['code']), (1, 'refused')); self.assertIn('a percent sign (%)', doc['error']['message'])

    def test_add_writes_a_path_with_a_hyphen_an_underscore_a_dot_a_plus_an_at_sign_a_comma_and_a_colon(self):
        unit, path = self.copied(), self.place('a-b_c.d+e@f,g:h')
        status, out, err = self.run_it('add', 'mail', '--rw', path)
        self.assertEqual((status, err), (0, '')); self.assertIn(f'    --rw {path} \\', self.lines(unit))

    def test_a_path_the_unit_has_already_with_such_a_character_does_not_stop_the_change_of_another_path(self):
        # A unit on disk is not examined: an earlier release wrote the first path, and the command writes its line again as it is.
        unit, docs = self.copied(extra=[('--ro', '/srv/a%b')]), self.place('docs')
        status, out, err = self.run_it('add', 'mail', '--ro', docs)
        self.assertEqual((status, err), (0, ''))
        self.assertIn('    --ro /srv/a%b \\', self.lines(unit)); self.assertIn(f'    --ro {docs} \\', self.lines(unit))
        self.assertEqual(self.run_it('remove', 'mail', '/srv/a%b')[0], 0); self.assertNotIn('    --ro /srv/a%b \\', self.lines(unit))

    def test_without_root_a_change_is_refused(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit)
        paths_cli._root = lambda: False
        status, _, err = self.run_it('add', 'mail', '--ro', docs)
        self.assertEqual((status, self.lines(unit)), (1, before)); self.assertIn('Run it as root', err)

    def test_a_running_agent_is_not_stopped_and_the_command_to_restart_it_is_printed(self):
        self.copied(); docs = self.place('docs'); self.state['agent-mail.service'] = 'active'
        status, out, _ = self.run_it('add', 'mail', '--ro', docs)
        self.assertEqual((status, self.asked), (0, ['daemon-reload']))
        self.assertIn('sudo systemctl restart agent-mail.service', out)

    def test_a_path_the_user_of_an_agent_with_a_copy_cannot_read_or_write_is_named_before_the_question(self):
        self.copied(); b, c = self.place('b'), self.place('c')
        self.cannot = {b: '-r -w', c: '-w'}
        status, out, _ = self.run_it('add', 'mail', '--ro', b, '--rw', c, answer='n\n')
        self.assertEqual(status, 1)
        asked = out[:out.index('Change it?')]
        self.assertIn(f'cannot read {b}', asked); self.assertIn(f'cannot write {c}', asked)

    def test_a_path_the_user_of_an_agent_with_a_copy_cannot_reach_is_refused_with_the_directory_and_nothing_is_written(self):
        unit = self.copied(); before = self.lines(unit); a = self.place('closed/a')
        self.cannot = {a: '-e -r -w', os.path.dirname(a): '-x'}
        status, out, err = self.run_it('add', 'mail', '--rw', a, '--yes', answer='')
        self.assertEqual((status, self.lines(unit), self.asked), (1, before, []))
        self.assertIn(f'cannot reach {a}', err); self.assertIn(f'it cannot search {os.path.dirname(a)}', err); self.assertIn('the agent would not start', err)
        self.assertIn(f'sudo setfacl -m u:_nobby-agent-mail:x {os.path.dirname(a)}', err); self.assertIn(f'sudo setfacl -R -m u:_nobby-agent-mail:rwX {a}', err)

    def test_a_path_the_user_can_use_gets_no_such_line(self):
        self.copied(); a = self.place('a')
        self.assertNotIn('cannot', self.run_it('add', 'mail', '--rw', a)[1])

    def test_when_daemon_reload_fails_the_unit_is_put_back_and_the_status_is_1(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit); self.state['reload-fails'] = True
        status, out, _ = self.run_it('add', 'mail', '--ro', docs)
        self.assertEqual((status, self.lines(unit)), (1, before))

    def test_a_unit_the_harness_did_not_write_is_not_changed_and_the_line_to_add_is_printed(self):
        docs = self.place('docs')
        with open(os.path.join(self.units, 'agent-own.service'), 'w') as f: f.write('[Service]\nExecStart=/usr/bin/true\n')
        status, _, err = self.run_it('add', 'own', '--ro', docs)
        self.assertEqual(status, 1); self.assertIn(f'    --ro {docs} \\', err)
        self.assertEqual(self.lines(f.name), ['[Service]', 'ExecStart=/usr/bin/true', ''])

    def test_an_agent_with_no_unit_and_a_wrong_command_line_have_their_own_exit_status(self):
        self.assertEqual(self.run_it('add', 'none', '--ro', self.place('docs'))[0], 1)
        self.copied()
        for argv in (['add', 'mail'], ['add', 'mail', '--ro'], ['add', '--ro', '/srv'], ['remove', 'mail'], ['add', 'mail', '--other', '/srv'], ['add', 'Mail', '--ro', '/srv'], ['set', 'mail']):
            self.assertEqual(self.run_it(*argv)[0], 2, argv)


class NoSandbox(Base):
    """docs/design/agent-configuration.md, "A unit that runs no sandbox": nobby paths changes nothing and says so."""
    def test_for_a_unit_that_runs_no_sandbox_nothing_is_changed_and_one_sentence_says_why(self):
        import systemd_mock
        systemd_mock.install(self, self.units)
        unit = os.path.join(self.units, 'agent-gw.service')
        with open(unit, 'w') as f: f.write('[Service]\nUser=someone\nExecStart=/usr/bin/some-program --serve\nRestart=always\n')
        before = self.lines(unit)
        for argv in (('add', 'gw', '--ro', self.place('docs')), ('remove', 'gw', self.place('other'))):
            status, out, err = self.run_it(*argv)
            self.assertEqual((status, out), (1, ''), argv)
            self.assertIn('the unit of the agent "gw" runs no libexec/sandbox, so there is no sandbox path to grant or to remove. '
                          'Its access to files is what its unit and its user allow. Nothing was changed.', err)
        self.assertEqual((self.lines(unit), self.asked), (before, []))

    def test_when_systemd_does_not_answer_the_unit_is_read_as_before(self):
        unit, docs = self.copied(), self.place('docs')                                           # no answer of systemd in this test: not known is not "no sandbox"
        self.assertEqual(self.run_it('add', 'mail', '--ro', docs)[0], 0)


class Packaged(Base):
    """docs/design/unit-location.md, decision 1: a change to a packaged unit is written as a copy of it in the directory
    nobby writes in. The package's file is in a second directory here; systemd is a mock, so that it then uses the copy is
    not tested here."""
    def setUp(self):
        super().setUp()
        self.lib = os.path.join(TOP, 'lib'); os.makedirs(self.lib)
        self.dirs = (self.units, os.path.join(TOP, 'run-units'), self.lib)
        for module, name, value in ((paths_cli, 'UNITS', self.dirs), (user_set, 'UNITS', self.dirs), (agent_cli, 'UNIT_DIRS', self.dirs)):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, value)
        made = self.copied('pk')
        self.package, self.copy = os.path.join(self.lib, 'agent-pk.service'), os.path.join(self.units, 'agent-pk.service')
        os.rename(made, self.package); os.chmod(self.package, 0o640)
        self.was, self.docs = self.lines(self.package), self.place('docs')
        self.said = (f"This agent's unit is {self.package}. nobby changes no file there.\nIt copies the unit to {self.copy} and changes the copy. systemd then uses the copy,\n"
                     "and a change to that file no longer changes this agent's unit.\n")

    def test_add_writes_a_copy_with_the_line_and_the_packages_file_is_as_it_was(self):
        status, out, err = self.run_it('add', 'pk', '--ro', self.docs)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.lines(self.package), self.was)
        self.assertEqual([l for l in self.lines(self.copy) if l != f'    --ro {self.docs} \\'], self.was)
        self.assertIn(f'    --ro {self.docs} \\', self.lines(self.copy))
        self.assertEqual(os.stat(self.copy).st_mode & 0o777, 0o640, 'the mode of the file it is a copy of')
        self.assertEqual(sorted(os.listdir(self.units)), ['agent-pk.service'], 'no temporary file is left')
        self.assertEqual(self.asked, ['daemon-reload'])
        self.assertIn(f'This changes the paths of the agent "pk" in {self.copy}, a copy of {self.package}:\n', out)
        self.assertLess(out.index(self.said), out.index('Change it? [y/N]: '), 'both files are named before the question')
        self.assertIn(f'{self.copy} is a copy of {self.package} with the change, and systemd uses it now (nobby show pk).', out)
        self.assertIsNone(unit_file.packaged('pk', self.dirs))
        # The next change is to the copy, as to any unit in that directory: no sentence, and the package's file is not read.
        status, out, err = self.run_it('remove', 'pk', self.docs)
        self.assertEqual(status, 0); self.assertNotIn('copy', out)
        self.assertEqual((self.lines(self.copy), self.lines(self.package)), (self.was, self.was))

    def test_a_package_under_usr_lib_is_named_as_one(self):
        said = unit_file.copy_said('x', ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system'))
        self.assertEqual(said, [])                                                           # no such unit: nothing is said
        real, exists = unit_file.packaged, os.path.lexists
        self.addCleanup(setattr, unit_file, 'packaged', real)
        unit_file.packaged = lambda agent, units=None: '/usr/lib/systemd/system/agent-x.service'
        self.assertEqual(unit_file.copy_said('x', unit_file.UNITS), [
            "This agent's unit is /usr/lib/systemd/system/agent-x.service, which a package installed. nobby changes no file there.",
            'It copies the unit to /etc/systemd/system/agent-x.service and changes the copy. systemd then uses the copy,',
            "and an upgrade of the package no longer changes this agent's unit."])

    def test_an_answer_that_is_not_yes_and_a_preview_write_nothing(self):
        status, out, _ = self.run_it('add', 'pk', '--ro', self.docs, answer='n\n')
        self.assertEqual(status, 1); self.assertIn(self.said, out)
        status, out, _ = self.run_it('add', 'pk', '--ro', self.docs, '--preview')
        self.assertEqual(status, 0); self.assertIn(self.said, out)
        self.assertEqual((os.listdir(self.units), self.lines(self.package), self.asked), ([], self.was, []))

    def test_the_preview_document_states_the_copy_and_its_hash_is_the_one_the_apply_compares(self):
        status, out, _ = self.run_it('add', 'pk', '--ro', self.docs, '--preview', '--json')
        doc = json.loads(out)
        self.assertEqual((doc['unit']['path'], doc['unit']['copy_of'], doc['unit']['changed']), (self.copy, self.package, True))
        self.assertEqual([e for e in doc['effects']['effects']], [{'effect': 'copy_unit', 'detail': f'{self.package} to {self.copy}'},
                                                                  {'effect': 'write_unit', 'detail': self.copy}, {'effect': 'daemon_reload', 'detail': None}])
        self.assertEqual(os.listdir(self.units), [])
        status, out, _ = self.run_it('add', 'pk', '--ro', self.docs, '--yes', '--json', '--expect', doc['unit']['sha256'])
        self.assertEqual((status, json.loads(out)['result']['changed']), (0, True))
        self.assertEqual(self.lines(self.copy), doc['unit']['text'].split('\n'))
        # With the copy made, the same command is another change: it has no copy among its effects, so the earlier hash is refused.
        status, out, _ = self.run_it('add', 'pk', '--rw', self.place('more'), '--yes', '--json', '--expect', doc['unit']['sha256'])
        self.assertEqual((status, json.loads(out)['error']['code']), (1, 'preview_changed'))

    def test_a_preview_with_nothing_to_change_names_the_packages_file_and_no_copy(self):
        status, out, _ = self.run_it('remove', 'pk', self.docs, '--preview', '--json')
        doc = json.loads(out)
        self.assertEqual((status, doc['unit']['path'], doc['unit']['copy_of'], doc['unit']['changed']), (0, self.package, None, False))
        self.assertEqual(self.run_it('remove', 'pk', self.docs)[0], 0)
        self.assertEqual(os.listdir(self.units), [])

    def test_when_the_reload_fails_the_copy_is_deleted(self):
        self.state['reload-fails'] = True
        status, out, _ = self.run_it('add', 'pk', '--ro', self.docs, '--yes')
        self.assertEqual(status, 1)
        self.assertIn(f'It was not changed: systemctl daemon-reload failed. The copy was deleted, and the unit is {self.package} as before.', out)
        self.assertEqual((os.listdir(self.units), self.lines(self.package), self.asked), ([], self.was, ['daemon-reload', 'daemon-reload']))
        self.assertEqual(unit_file.packaged('pk', self.dirs), self.package)

    def test_a_packages_file_that_changed_after_the_change_was_computed_is_not_copied(self):
        real = unit_file.replace
        def changed_first(agent, was, text, units=None):
            with open(self.package, 'a') as f: f.write('# an upgrade of the package\n')
            return real(agent, was, text, units)
        self.addCleanup(setattr, unit_file, 'replace', real); unit_file.replace = changed_first
        status, out, err = self.run_it('add', 'pk', '--ro', self.docs, '--yes')
        self.assertEqual(status, 1)
        self.assertIn(f'{self.package} changed after this change was computed from it', err)
        self.assertEqual((os.listdir(self.units), self.asked), ([], []))

    def test_a_unit_written_in_the_first_directory_in_the_meantime_is_not_written_over(self):
        real = unit_file.replace
        def written_first(agent, was, text, units=None):
            with open(self.copy, 'w') as f: f.write('[Service]\nExecStart=/bin/true\n')
            return real(agent, was, text, units)
        self.addCleanup(setattr, unit_file, 'replace', real); unit_file.replace = written_first
        self.assertEqual(self.run_it('add', 'pk', '--ro', self.docs, '--yes')[0], 1)
        self.assertEqual(self.lines(self.copy), ['[Service]', 'ExecStart=/bin/true', ''])

    def test_an_agent_in_place_whose_mount_cannot_be_made_has_no_copy_left(self):
        made, code = self.in_place('ip')
        package, copy = os.path.join(self.lib, 'agent-ip.service'), os.path.join(self.units, 'agent-ip.service')
        os.rename(made, package)
        with open(package) as f: text = f.read()
        with open(package, 'w') as f: f.write(text.replace(f'    --ro {code} \\\n', ''))        # its code directory is named by WorkingDirectory= alone
        was = self.lines(package); self.assertNotIn(f'    --ro {code} \\', was)
        photos = self.place('photos'); self.mapped.append(photos)
        self.mount_fails = 'the filesystem does not support it'
        status, out, _ = self.run_it('add', 'ip', '--ro', photos, '--yes')
        self.assertEqual(status, 1)
        self.assertFalse(os.path.exists(copy)); self.assertEqual(self.lines(package), was)
        self.mount_fails = None; self.state['reload-fails'] = True                                 # the unit is written, then the reload fails
        status, out, _ = self.run_it('add', 'ip', '--ro', photos, '--yes')
        self.assertEqual(status, 1)
        self.assertFalse(os.path.exists(copy)); self.assertEqual(self.lines(package), was)
        self.assertIn('The unit and its mount units are as they were.', out)
        self.state['reload-fails'] = False
        status, out, _ = self.run_it('add', 'ip', '--ro', photos, '--yes')
        self.assertEqual(status, 0)
        self.assertIn(f'    --ro {photos} \\', self.lines(copy)); self.assertEqual(self.lines(package), was)
        # The code directory and HOME are read from the package's file: the copy keeps both, and the mount for the code is written again.
        self.assertIn('Environment=HOME=/home/someone', self.lines(copy))
        self.assertEqual(len(idmap.of('ip')), 2, 'a mount for the code directory and one for the new path')
        self.assertIn(f'{copy} is a copy of {package} with the change, and systemd uses it now (nobby show ip).', out)


class Remove(Base):
    def test_remove_takes_the_line_out_and_leaves_every_other_line(self):
        docs = self.place('docs'); unit = self.copied(extra=[('--ro', docs)]); before = self.lines(unit)
        status, out, _ = self.run_it('remove', 'mail', docs)
        self.assertEqual(status, 0)
        self.assertEqual(self.lines(unit), [l for l in before if l != f'    --ro {docs} \\'])
        self.assertEqual(self.asked, ['daemon-reload'])

    def test_a_path_the_unit_does_not_grant_changes_nothing_and_exits_0(self):
        unit = self.copied(); before = self.lines(unit)
        status, out, _ = self.run_it('remove', 'mail', self.place('docs'), answer='')
        self.assertEqual((status, self.lines(unit)), (0, before)); self.assertIn('grants no such path', out)

    def test_the_settings_the_state_and_the_code_directory_are_not_removed(self):
        unit, code = self.in_place(); before = self.lines(unit)
        for path in (paths.etc('bot'), paths.state('bot'), code, os.path.join(code, 'src')):
            status, _, err = self.run_it('remove', 'bot', path)
            self.assertEqual((status, self.lines(unit)), (1, before), path)
            self.assertIn('which the agent runs from', err); self.assertIn('sudo nobby remove bot', err)

    def test_a_path_that_nobby_approvals_on_granted_is_not_removed_and_that_command_is_named(self):
        requests, rules = paths.approvals('mail', 'requests'), paths.etc(approve_cli.RULES)
        unit = self.copied(extra=[('--rw', requests), ('--ro', rules)]); before = self.lines(unit)
        for path in (requests, rules):
            status, _, err = self.run_it('remove', 'mail', path)
            self.assertEqual((status, self.lines(unit)), (1, before)); self.assertIn('sudo nobby approvals off mail', err)

    def test_the_directory_of_the_telemetry_plugin_is_not_removed_and_that_command_is_named(self):
        plugin = self.place('plugin'); unit = self.copied(extra=[('--ro', plugin)]); before = self.lines(unit)
        telemetry_cli.directory = lambda agent, units=None: plugin
        status, _, err = self.run_it('remove', 'mail', plugin)
        self.assertEqual((status, self.lines(unit)), (1, before)); self.assertIn('sudo nobby telemetry off mail', err)


class InPlace(Base):
    def units_of(self, name='bot'): return [os.path.basename(f) for f in idmap.of(name)]

    def test_a_path_that_needs_no_mount_changes_one_line_and_stops_nothing(self):
        unit, code = self.in_place(); docs = self.place('docs'); self.state['agent-bot.service'] = 'active'
        mounts = self.units_of()
        status, out, _ = self.run_it('add', 'bot', '--ro', docs)
        self.assertEqual((status, self.asked, self.units_of()), (0, ['daemon-reload'], mounts))
        self.assertIn(f'    --ro {docs} \\', self.lines(unit))

    def test_a_path_that_needs_a_mount_stops_the_agent_writes_the_mount_units_again_and_starts_it(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        self.state.update({'agent-bot.service': 'active', 'agent-bot.timer': 'active'})
        status, out, err = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(len(self.units_of()), 2)
        lines = self.lines(unit)
        bind = [l for l in lines if l.startswith('BindPaths=')]
        self.assertEqual(len(bind), 1); self.assertIn(f':{code}', bind[0]); self.assertIn(f':{private}', bind[0])
        self.assertEqual(len([l for l in lines if l.startswith('RequiresMountsFor=')]), 1)
        self.assertEqual([l for l in lines if l.startswith('Environment=HOME=')], ['Environment=HOME=/home/someone'])
        self.assertIn(f'    --rw {private} \\', lines)
        order = [a for a in self.asked if not a.startswith('idmap')]
        self.assertEqual(order[:2], ['stop agent-bot.timer', 'stop agent-bot.service'])
        self.assertEqual(order[-3:], ['daemon-reload', 'start agent-bot.service', 'start agent-bot.timer'])
        self.assertLess(order.index(next(a for a in order if a.startswith('start-mounts'))), order.index('daemon-reload'))
        self.assertIn('a new mount', out); self.assertIn('agent-bot.service was restarted.', out)

    def test_an_agent_that_was_not_running_is_not_started(self):
        self.in_place(); private = self.place('private'); self.mapped.append(private)
        self.assertEqual(self.run_it('add', 'bot', '--rw', private)[0], 0)
        self.assertFalse([a for a in self.asked if a.startswith(('start agent', 'stop agent'))])

    def test_removing_the_path_of_a_mount_writes_the_units_that_remain(self):
        private = self.place('private')
        unit, code = self.in_place(); self.mapped.append(private)
        self.assertEqual(self.run_it('add', 'bot', '--rw', private)[0], 0)
        self.assertEqual(self.run_it('remove', 'bot', private)[0], 0)
        self.assertEqual(len(self.units_of()), 1)
        lines = self.lines(unit)
        self.assertNotIn(private, '\n'.join(lines))
        self.assertEqual([l for l in lines if l.startswith('Environment=HOME=')], ['Environment=HOME=/home/someone'])
        self.assertEqual(len([l for l in lines if l.startswith('BindPaths=')]), 1)

    def test_when_a_mount_cannot_be_made_the_unit_and_the_earlier_mount_units_are_as_they_were(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        before, earlier = self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}
        self.state['agent-bot.service'] = 'active'; self.mount_fails = 'the filesystem does not support it'
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, self.lines(unit)), (1, before))
        self.assertEqual({f: self.lines(f) for f in idmap.of('bot')}, earlier)
        self.assertEqual(self.state['agent-bot.service'], 'active')
        self.assertIn('It was not changed', out); self.assertIn('What was running was restarted.', out)

    # Issue 91: the recovery is checked, and what was not restored is stated.
    def test_an_earlier_mount_that_does_not_stop_changes_nothing_and_its_mount_point_is_not_used_again(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        before, earlier = self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}
        self.state['agent-bot.service'] = 'active'; self.busy = {idmap.where('bot', 1)}
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        name = os.path.basename(idmap.of('bot')[0])
        self.assertEqual((status, self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}), (1, before, earlier))
        self.assertIn(f'It was not changed: {name} could not be stopped, and its mount is still there.', out)
        self.assertFalse([a for a in self.asked if a.startswith('start-mounts')])            # no new mount was written or started
        self.assertIn('The unit and its mount units are as they were. What was running was restarted.', out)
        self.assertEqual(self.state['agent-bot.service'], 'active')

    def test_mount_information_that_cannot_be_read_changes_nothing_and_no_mount_unit_is_deleted(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        before, earlier = self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}
        self.state['agent-bot.service'] = 'active'; self.unknown = True
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}), (1, before, earlier))
        self.assertIn('stopped could not be verified', out); self.assertIn('No mount unit is removed or replaced on that basis', out)
        self.assertNotIn('could not be stopped, and', out)
        self.assertFalse([a for a in self.asked if a.startswith('start-mounts')])

    def test_when_the_earlier_mounts_are_not_restored_that_is_said_and_the_agent_is_left_stopped(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private); before = self.lines(unit)
        self.state['agent-bot.service'] = 'active'; self.state['agent-bot.timer'] = 'active'
        self.mount_fails = 'the filesystem does not support it'; self.differs = 'what is mounted there is not it'
        status, text, _ = self.run_it('add', 'bot', '--rw', private, '--yes', '--json', answer=''); doc = json.loads(text)
        name = os.path.basename(idmap.of('bot')[0])
        out = '\n'.join(doc['result']['output'])
        self.assertEqual((status, self.lines(unit)), (1, before))
        self.assertNotIn('are as they were', out); self.assertNotIn('was restarted', out)
        self.assertIn(f'Not restored:\n  {name}: what is mounted there is not it\nThe agent is left stopped, and its timer with it', out)
        self.assertIn(f'systemctl status agent-bot.service {name}', out)
        self.assertEqual((self.state['agent-bot.service'], self.state['agent-bot.timer']), ('inactive', 'inactive'))
        self.assertEqual(doc['result']['not_restored'], [f'{name}: what is mounted there is not it'])
        failed = [s for s in doc['result']['steps'] if s['status'] == 'failed']
        self.assertEqual(len(failed), 1); self.assertIn('Not restored: ', failed[0]['message']); self.assertIn('The agent is left stopped.', failed[0]['message'])

    def test_a_failed_reload_in_the_recovery_is_reported_and_not_ignored(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        self.state['agent-bot.service'] = 'active'; self.mount_fails = 'the filesystem does not support it'
        real = idmap._systemctl
        idmap._systemctl = lambda *a, wait=None: (False, 'timed out') if a == ('daemon-reload',) else real(*a)
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual(status, 1); self.assertIn('Not restored:\n  systemctl daemon-reload failed: timed out, so systemd may not have read the units', out)
        self.assertEqual(self.state['agent-bot.service'], 'inactive')

    def test_an_exception_while_the_unit_is_written_runs_the_recovery(self):
        # Through commit 324f09f this left the agent stopped with the new mounts and the old unit, and nothing was put back.
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        before, earlier = self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}
        self.state['agent-bot.service'] = 'active'
        def breaks(*a, **k): raise OSError(28, 'No space left on device', unit)
        self.addCleanup(setattr, unit_file, 'replace', unit_file.replace); unit_file.replace = breaks
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}), (1, before, earlier))
        self.assertIn(f'It was not changed: {unit}: No space left on device.', out)
        self.assertIn('The unit and its mount units are as they were. What was running was restarted.', out)
        unit_file.replace = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('not expected'))
        status, out, _ = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, self.lines(unit), {f: self.lines(f) for f in idmap.of('bot')}), (1, before, earlier))
        self.assertIn('RuntimeError: not expected', out)

    def test_a_command_of_nobby_run_in_progress_refuses_a_change_of_mounts(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private); before = self.lines(unit)
        self.transient = ['agent-bot.run-1.service']
        status, _, err = self.run_it('add', 'bot', '--rw', private)
        self.assertEqual((status, self.lines(unit)), (1, before)); self.assertIn('agent-bot.run-1.service is running', err)


class WhatSystemdReports(Base):
    """The review of 0.8.6 at 082294b: the user and group a change is made for are those systemd reports, and
    a change is refused while systemd has not read the unit's files since they changed."""
    def setUp(self):
        super().setUp()
        self.shown, self.planned = {}, []
        plan = idmap.plan
        def planned(grants, uid, gid): self.planned.append((uid, gid)); return plan(grants, uid, gid)
        for module, name, value in ((users, '_asks_systemd', lambda units: True), (users, '_shown', lambda names: self.shown), (idmap, 'plan', planned),
                                    (users, 'resolve', lambda user: {'old-user': (4000, 4001, 'old-user'), 'new-user': (5000, 5001, 'new-user')}.get(user, (4000, 4001, user)))):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, value)

    def loaded(self, agent, user, group, reload='no'):
        self.shown[agent] = {'Id': f'agent-{agent}.service', 'LoadState': 'loaded', 'User': user, 'Group': group, 'DropInPaths': '', 'NeedDaemonReload': reload}

    def everything(self, unit):
        with open(unit) as f: text = f.read()
        return text, sorted(os.listdir(self.units)), dict(self.state)

    def test_with_a_reload_pending_systemd_is_reloaded_first_and_the_mounts_are_made_for_the_user_it_then_reports(self):
        more = self.place('more'); self.mapped.append(more)
        unit, code = self.in_place()
        self.loaded('bot', 'old-user', 'old-user', reload='yes')       # what systemd last read; the file names another user
        reloads = []
        def reload(): reloads.append(len(self.planned)); self.loaded('bot', 'new-user', 'new-user'); return True
        self.addCleanup(setattr, users, '_reload', users._reload); users._reload = reload
        status, out, err = self.run_it('add', 'bot', '--rw', more, '--preview')
        self.assertEqual((status, reloads), (0, []))                   # a preview reloads nothing, and shows the plan for what systemd reports now
        self.assertEqual(set(self.planned), {(4000, 4001)}); self.planned.clear()
        status, out, err = self.run_it('add', 'bot', '--rw', more, '--yes')
        self.assertEqual((status, reloads), (0, [0]), err)             # reloaded once, before any mount was planned
        self.assertEqual(set(self.planned), {(5000, 5001)})            # for new-user, which the agent runs as from here on

    def test_a_reload_that_fails_is_refused_and_nothing_is_changed(self):
        more = self.place('more'); self.mapped.append(more)
        unit, code = self.in_place(); self.state['agent-bot.service'] = 'active'
        self.loaded('bot', 'old-user', 'old-user', reload='yes')
        self.addCleanup(setattr, users, '_reload', users._reload); users._reload = lambda: False
        before = self.everything(unit)
        status, out, err = self.run_it('add', 'bot', '--rw', more, '--yes')
        self.assertEqual(status, 1); self.assertIn('systemctl daemon-reload failed', err); self.assertIn('Nothing was changed.', err)
        self.assertEqual((self.everything(unit), self.asked, self.planned), (before, [], []))

    def test_the_mounts_are_made_for_the_group_the_unit_assigns_and_not_for_the_users_own_group(self):
        unit, code = self.in_place(); more = self.place('more'); self.mapped.append(more)
        mine = grp.getgrgid(os.getgid())
        self.loaded('bot', 'new-user', mine.gr_name)                   # Group= names another group than the primary group of new-user
        self.assertEqual(self.run_it('add', 'bot', '--rw', more, '--yes')[0], 0)
        self.assertEqual(set(self.planned), {(5000, mine.gr_gid)})

class Preview(Base):
    """--preview, --expect and --json (nobby_harness/change.py)."""
    def doc(self, *argv):
        status, out, err = self.run_it(*argv, answer='')
        self.assertEqual(out.count('\n'), 1, out)
        return status, json.loads(out), err

    def test_preview_prints_the_change_writes_nothing_asks_nothing_and_needs_no_root(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit)
        paths_cli._root = lambda: False
        status, out, err = self.run_it('add', 'mail', '--ro', docs, '--preview', answer='')
        self.assertEqual((status, err, self.lines(unit), self.asked), (0, '', before, []))
        self.assertIn('--ro, added', out); self.assertNotIn('Change it?', out)

    def plan_of(self, doc):
        """The hash a preview document's own sections give: what the document states is what is hashed (issue 90)."""
        return change.plan(doc['command'], files=[(doc['unit']['path'], doc['unit']['text'])],
                           mounts=[{k: m[k] for k in ('path', 'owner', 'group', 'new')} for m in doc['mounts']['mounts']],
                           effects=doc['effects']['effects'], replaces_mounts=doc['mounts']['replaced'], changed=True)

    def test_an_agent_that_became_active_since_the_preview_is_not_stopped_and_the_error_code_is_preview_changed(self):
        # Through commit 00dc7b6 the hash was of the unit's text: this apply stopped and started the agent, which the preview had not stated.
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private); before = self.lines(unit)
        doc = self.doc('add', 'bot', '--rw', private, '--preview', '--json')[1]
        self.assertEqual([e['effect'] for e in doc['effects']['effects']], ['replace_mounts', 'write_unit', 'daemon_reload'])
        self.assertEqual(doc['unit']['sha256'], self.plan_of(doc))
        self.state['agent-bot.service'] = 'active'
        status, got, err = self.doc('add', 'bot', '--rw', private, '--yes', '--expect', doc['unit']['sha256'], '--json')
        self.assertEqual((status, got['error']['code'], self.lines(unit), self.asked, self.state['agent-bot.service']), (1, 'preview_changed', before, [], 'active'))
        again = self.doc('add', 'bot', '--rw', private, '--preview', '--json')[1]
        self.assertEqual([e['effect'] for e in again['effects']['effects']], ['stop', 'replace_mounts', 'write_unit', 'daemon_reload', 'start'])
        self.assertNotEqual(again['unit']['sha256'], doc['unit']['sha256']); self.assertEqual(again['unit']['text'], doc['unit']['text'])
        self.assertEqual(self.doc('add', 'bot', '--rw', private, '--yes', '--expect', again['unit']['sha256'], '--json')[0], 0)
        self.assertIn('stop agent-bot.service', self.asked)

    def edited_after_the_comparison(self, text):
        """The unit gets `text` appended once the hash has been compared: from inside the first call that follows it."""
        real, done = unit_file.replace, []
        def late(agent, was, new, units=None):
            if not done:
                done.append(1)
                with open(unit_file.path(agent, units), 'a') as f: f.write(text)
            return real(agent, was, new, units)
        self.addCleanup(setattr, unit_file, 'replace', real); unit_file.replace = late

    def test_the_unit_written_is_the_text_that_was_previewed_and_not_one_computed_again(self):
        unit, docs = self.copied(), self.place('docs')
        doc = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')[1]
        self.assertEqual(self.doc('add', 'mail', '--ro', docs, '--yes', '--expect', doc['unit']['sha256'], '--json')[0], 0)
        with open(unit) as f: self.assertEqual(f.read(), doc['unit']['text'])

    def test_a_unit_edited_after_the_hash_was_compared_is_not_written_over_and_not_merged(self):
        # Through commit e8f9006 the unit was read and computed again after the comparison: the edit and the new paths were written together.
        unit, docs = self.copied(), self.place('docs')
        doc = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')[1]
        self.edited_after_the_comparison('# edited by its owner\n')
        with open(unit) as f: before = f.read()
        status, got, _ = self.doc('add', 'mail', '--ro', docs, '--yes', '--expect', doc['unit']['sha256'], '--json')
        self.assertEqual((status, got['error']['code']), (1, 'preview_changed')); self.assertIn('changed after this change was computed from it', got['error']['message'])
        with open(unit) as f: self.assertEqual(f.read(), before + '# edited by its owner\n')
        self.assertFalse([a for a in self.asked if 'daemon-reload' in a])

    def test_the_same_with_a_change_of_mounts_puts_the_earlier_mounts_back_and_leaves_the_edited_unit(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        earlier = {f: self.lines(f) for f in idmap.of('bot')}; self.state['agent-bot.service'] = 'active'
        doc = self.doc('add', 'bot', '--rw', private, '--preview', '--json')[1]
        self.edited_after_the_comparison('# edited by its owner\n')
        with open(unit) as f: before = f.read()
        status, out, _ = self.run_it('add', 'bot', '--rw', private, '--yes', '--expect', doc['unit']['sha256'], answer='')
        self.assertEqual(status, 1); self.assertIn('it changed after this change was computed from it, and was not written', out)
        with open(unit) as f: self.assertEqual(f.read(), before + '# edited by its owner\n')
        self.assertEqual({f: self.lines(f) for f in idmap.of('bot')}, earlier)
        self.assertIn('What was running was restarted.', out)

    def test_a_timer_that_became_active_since_the_preview_changes_the_hash_too(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private)
        first = self.doc('add', 'bot', '--rw', private, '--preview', '--json')[1]['unit']['sha256']
        self.state['agent-bot.timer'] = 'active'
        self.assertNotEqual(self.doc('add', 'bot', '--rw', private, '--preview', '--json')[1]['unit']['sha256'], first)

    def test_the_preview_document_has_the_text_the_unit_would_have_and_its_sha256(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit)
        status, doc, _ = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')
        self.assertEqual((status, doc['status'], doc['command'], self.lines(unit)), (0, 'ok', 'paths add', before))
        self.assertEqual(doc['changes']['changes'], [{'path': docs, 'option': '--ro', 'change': 'added'}])
        self.assertEqual(doc['unit']['sha256'], self.plan_of(doc)); self.assertTrue(doc['unit']['changed'])
        self.assertEqual([e['effect'] for e in doc['effects']['effects']], ['write_unit', 'daemon_reload'])
        self.assertEqual(self.run_it('add', 'mail', '--ro', docs, '--yes', answer='')[0], 0)
        self.assertEqual('\n'.join(self.lines(unit)), doc['unit']['text'])

    def test_expect_with_the_sha256_of_the_preview_writes_the_previewed_unit(self):
        unit, docs = self.copied(), self.place('docs')
        sha = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')[1]['unit']['sha256']
        status, doc, _ = self.doc('add', 'mail', '--ro', docs, '--yes', '--expect', sha, '--json')
        self.assertEqual((status, doc['result']['changed'], [s['step'] for s in doc['result']['steps']]), (0, True, ['write_unit', 'daemon_reload']))
        self.assertTrue(all(s['status'] == 'done' for s in doc['result']['steps']))
        self.assertEqual('\n'.join(self.lines(unit)), self.doc('add', 'mail', '--ro', docs, '--preview', '--json')[1]['unit']['text'])    # the unit now holds what was previewed

    def test_a_unit_changed_since_the_preview_is_not_written_and_the_error_code_is_preview_changed(self):
        unit, docs = self.copied(), self.place('docs')
        sha = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')[1]['unit']['sha256']
        with open(unit, 'a') as f: f.write('# edited since the preview\n')
        before = self.lines(unit)
        status, doc, err = self.doc('add', 'mail', '--ro', docs, '--yes', '--expect', sha, '--json')
        self.assertEqual((status, doc['status'], doc['error']['code'], self.lines(unit), self.asked), (1, 'error', 'preview_changed', before, []))
        self.assertIn('Nothing was written', err)
        status, out, err = self.run_it('add', 'mail', '--ro', docs, '--yes', '--expect', sha, answer='')
        self.assertEqual((status, out, self.lines(unit)), (1, '', before)); self.assertIn('is not the one that was previewed', err)

    def test_a_refusal_in_json_mode_is_an_error_document_with_the_sentence(self):
        unit = self.copied(); before = self.lines(unit)
        status, doc, err = self.doc('remove', 'mail', paths.etc('mail'), '--preview', '--json')
        self.assertEqual((status, doc['error']['code'], self.lines(unit)), (1, 'refused', before))
        self.assertIn('which the agent runs from', doc['error']['message']); self.assertEqual(err.strip(), doc['error']['message'])

    def test_the_preview_of_a_change_of_mounts_names_the_mounts_and_stops_nothing(self):
        unit, code = self.in_place(); private = self.place('private'); self.mapped.append(private); before = self.lines(unit)
        self.state['agent-bot.service'] = 'active'; mounts = [os.path.basename(f) for f in idmap.of('bot')]
        status, doc, _ = self.doc('add', 'bot', '--rw', private, '--preview', '--json')
        self.assertEqual((status, self.lines(unit), self.asked, [os.path.basename(f) for f in idmap.of('bot')]), (0, before, [], mounts))
        self.assertTrue(doc['mounts']['replaced'])
        self.assertEqual([(m['path'], m['new']) for m in doc['mounts']['mounts']], [(code, False), (private, True)])
        self.assertEqual([e['effect'] for e in doc['effects']['effects']], ['stop', 'replace_mounts', 'write_unit', 'daemon_reload', 'start'])
        self.assertIn(f':{private}', doc['unit']['text'])
        self.assertEqual(self.run_it('add', 'bot', '--rw', private, '--yes', '--expect', doc['unit']['sha256'], answer='')[0], 0)
        self.assertEqual('\n'.join(self.lines(unit)), doc['unit']['text'])

    def test_a_preview_with_nothing_to_change_says_so_and_expect_still_holds_the_unit_to_its_hash(self):
        docs = self.place('docs'); unit = self.copied(extra=[('--ro', docs)])
        status, doc, _ = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')
        self.assertEqual((status, doc['unit']['changed'], doc['changes']['changes'][0]['change']), (0, False, 'present'))
        self.assertEqual(self.run_it('add', 'mail', '--ro', docs, '--yes', '--expect', doc['unit']['sha256'], answer='')[0], 0)
        self.assertEqual(self.run_it('add', 'mail', '--ro', docs, '--yes', '--expect', 'b' * 64, answer='')[0], 1)

    def test_when_the_test_as_the_agents_user_cannot_be_run_the_access_section_is_unavailable(self):
        self.copied(); docs = self.place('docs')
        paths_cli._can = lambda uid, gid, how, path: None; paths_cli._root = lambda: False
        status, doc, _ = self.doc('add', 'mail', '--ro', docs, '--preview', '--json')
        self.assertEqual((status, doc['status'], doc['access']), (0, 'partial', {'status': 'unavailable', 'reason': 'permission_denied', 'paths': None}))

    def test_json_without_yes_or_preview_and_expect_with_preview_are_wrong_command_lines(self):
        self.copied(); docs = self.place('docs')
        for extra in (['--json'], ['--preview', '--expect', 'a' * 64], ['--yes', '--expect', 'abc'], ['--yes', '--expect']):
            self.assertEqual(self.run_it('add', 'mail', '--ro', docs, *extra, answer='')[0], 2, extra)

    def test_a_failed_daemon_reload_in_json_mode_is_a_result_with_a_failed_step_and_exit_status_1(self):
        unit, docs = self.copied(), self.place('docs'); before = self.lines(unit); self.state['reload-fails'] = True
        status, doc, _ = self.doc('add', 'mail', '--ro', docs, '--yes', '--json')
        self.assertEqual((status, doc['status'], self.lines(unit)), (1, 'ok', before))
        self.assertEqual([(s['step'], s['status']) for s in doc['result']['steps']], [('write_unit', 'done'), ('daemon_reload', 'failed')])
        self.assertEqual(doc['result']['exit_status'], 1)


class SetPaths(Base):
    def test_set_paths_with_the_entries_the_unit_has_writes_nothing(self):
        unit = self.copied(); stamp = os.stat(unit).st_mtime_ns
        self.assertEqual(unit_file.set_paths('mail', self.grants('mail'), self.units), '')
        self.assertEqual(os.stat(unit).st_mtime_ns, stamp)

    def test_set_paths_refuses_an_entry_with_a_space_and_a_unit_of_another_form(self):
        unit = self.copied(); before = self.lines(unit)
        self.assertIsNone(unit_file.set_paths('mail', [('--ro', '/a b')], self.units)); self.assertEqual(self.lines(unit), before)
        for path in ('/a%b', '/a$b', '/a\\', '/a"b', "/a'b"):
            self.assertIsNone(unit_file.set_paths('mail', self.grants('mail') + [('--ro', path)], self.units), path); self.assertEqual(self.lines(unit), before)
        with open(os.path.join(self.units, 'agent-own.service'), 'w') as f: f.write('[Service]\nExecStart=/usr/bin/true\n')
        self.assertIsNone(unit_file.set_paths('own', [('--ro', '/srv')], self.units))

    def test_put_back_writes_the_text_set_paths_returned(self):
        unit = self.copied(); before = self.lines(unit)
        text = unit_file.set_paths('mail', [('--ro', '/srv')], self.units)
        self.assertNotEqual(self.lines(unit), before)
        unit_file.put_back('mail', text, self.units); self.assertEqual(self.lines(unit), before)

    def test_a_unit_with_no_path_gets_them_after_the_options_that_take_no_value(self):
        with open(os.path.join(self.units, 'agent-d.service'), 'w') as f:
            f.write('[Unit]\nDescription=x\n\n[Service]\nUser=u\nGroup=u\nExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n    --daemon \\\n    --model local \\\n    -- /bin/true\n')
        unit_file.set_paths('d', [('--ro', '/srv')], self.units)
        self.assertEqual(self.lines(f.name)[7:10], ['    --daemon \\', '    --ro /srv \\', '    --model local \\'])


if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
