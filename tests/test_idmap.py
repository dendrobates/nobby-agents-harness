#!/usr/bin/env python3
"""Tests of nobby_harness/idmap.py: which paths of an agent adopted in place get an ID-mapped
mount, the mount units and the lines of the agent's unit.

The files are made in a directory created here, and who owns each is what a test says: the
module's two stat functions are replaced. systemctl is not run. So these prove what would be
written. They do not prove that systemd accepts a mount unit or that the kernel maps an owner:
docs/trials/agent-identity.md has the runs. Run: python3 tests/test_idmap.py
"""
import os, shutil, subprocess, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
from nobby_harness import idmap

P, PG, A, AG = 1500, 1501, 4000, 4001          # the owner of the directories and its group; the agent's user and group


class Base(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix='nobby-idmap-test-'); self.addCleanup(shutil.rmtree, self.top)
        os.chmod(self.top, 0o755)
        self.units = os.path.join(self.top, 'units'); os.makedirs(self.units)
        self.owners, self.asked = {}, []
        def fake(real):
            def stat_(path, *a, **k):
                st = real(path, *a, **k); uid, gid = self.owners.get(str(path), (P, PG))
                return type('Stat', (), {'st_uid': uid, 'st_gid': gid, 'st_mode': st.st_mode, 'st_dev': st.st_dev, 'st_ino': st.st_ino})()
            return stat_
        for name, stand_in in (('_stat', fake(idmap._stat)), ('_lstat', fake(idmap._lstat)), ('UNITS', self.units),
                               ('_systemctl', lambda *argv, **more: (self.asked.append(list(argv)), (True, ''))[1])):
            self.addCleanup(setattr, idmap, name, getattr(idmap, name)); setattr(idmap, name, stand_in)

    def make(self, *parts, mode=0o755, file=False):
        path = os.path.join(self.top, *parts)
        if file: open(path, 'w').close()
        else: os.makedirs(path, exist_ok=True)
        os.chmod(path, mode)
        return path


class Names(unittest.TestCase):
    def test_a_unit_is_named_as_systemd_escape_names_a_path(self):
        for path, name in (('/run/nobby-agents-harness/idmap/mail/1', 'run-nobby\\x2dagents\\x2dharness-idmap-mail-1'),
                           ('/run/nobby-agents-harness/idmap/a-1/2', 'run-nobby\\x2dagents\\x2dharness-idmap-a\\x2d1-2'),
                           ('/', '-'), ('/.x/y', '\\x2ex-y'), ('/a//b/', 'a-b'), ('/a/b.c_d:e', 'a-b.c_d:e')):
            self.assertEqual(idmap.escape(path), name)

    @unittest.skipUnless(shutil.which('systemd-escape'), 'no systemd-escape on this machine')
    def test_the_same_as_systemd_escape_on_this_machine(self):
        for path in ('/run/nobby-agents-harness/idmap/mail/1', '/run/nobby-agents-harness/idmap/a-1/12', '/.x/y z', '/a/b.c_d:e/é'):
            said = subprocess.run(['systemd-escape', '--path', path], capture_output=True, text=True).stdout.strip()
            self.assertEqual(idmap.escape(path), said, path)

    def test_the_mount_of_an_agent_is_in_a_directory_of_its_own_so_that_no_other_agents_name_begins_it(self):
        self.assertEqual(idmap.where('a', 1), '/run/nobby-agents-harness/idmap/a/1')
        self.assertFalse(idmap.unit('a-1', 1).startswith(idmap.escape('/run/nobby-agents-harness/idmap/a') + '-'))


class Plan(Base):
    def test_a_path_every_user_can_read_gets_no_mount_for_ro_and_one_for_rw(self):
        d = self.make('code')
        self.assertEqual(idmap.plan([('--ro', d)], A, AG), ([], []))
        self.assertEqual(idmap.plan([('--rw', d)], A, AG), ([(d, P, PG)], []))

    def test_a_path_its_user_cannot_read_gets_a_mount_that_maps_its_owner_and_group(self):
        d = self.make('code', mode=0o700); self.owners[d] = (1700, 27)
        self.assertEqual(idmap.plan([('--ro', d)], A, AG), ([(d, 1700, 27)], []))

    def test_without_root_a_path_whose_owner_cannot_be_read_is_refused_and_not_left_out_of_the_plan(self):
        # Left out, the preview of a user without root had no mount where root's plan has one.
        d = self.make('home', 'bot'); real = idmap._stat
        def closed(path, *a, **k):
            if str(path) == d: raise PermissionError(13, 'Permission denied', path)
            return real(path, *a, **k)
        idmap._stat = closed
        for name, value in (('_euid', lambda: 1000),): self.addCleanup(setattr, idmap, name, getattr(idmap, name)); setattr(idmap, name, value)
        with self.assertRaises(idmap.Refused) as e: idmap.plan([('--ro', d)], A, AG)
        self.assertIn(f'{d} cannot be read by the user who runs this command', str(e.exception)); self.assertIn('sudo', str(e.exception))
        idmap._euid = lambda: 0
        self.assertEqual(idmap.plan([('--ro', d)], A, AG), ([], []))                 # root: as before
        idmap._euid = lambda: 1000
        self.assertEqual(idmap.plan([('--ro', os.path.join(self.top, 'not-there'))], A, AG), ([], []))    # a path that is not there: as before

    def test_a_path_the_agents_user_owns_and_an_option_that_is_not_a_path_get_none(self):
        d = self.make('code', mode=0o700); self.owners[d] = (A, AG)
        self.assertEqual(idmap.plan([('--rw', d), ('--tmp', d), ('--daemon', None), ('--ro', '/nowhere/x')], A, AG), ([], []))

    def test_a_path_root_owns_is_not_mapped_and_rw_for_it_is_refused(self):
        d = self.make('code', mode=0o700); self.owners[d] = (0, 0)
        self.assertEqual(idmap.plan([('--ro', d)], A, AG), ([], []))
        with self.assertRaises(idmap.Refused) as e: idmap.plan([('--rw', d)], A, AG)
        self.assertIn('is owned by root, and the agent may write it (--rw)', str(e.exception))

    def test_the_group_root_is_not_mapped_the_owners_primary_group_is(self):
        me = os.getuid(); d = self.make('code', mode=0o700); self.owners[d] = (me, 0)
        import pwd
        mine = pwd.getpwuid(me).pw_gid
        if mine == 0:
            with self.assertRaises(idmap.Refused): idmap.plan([('--rw', d)], A, AG)
        else: self.assertEqual(idmap.plan([('--rw', d)], A, AG)[0], [(d, me, mine)])
        self.owners[d] = (3999999, 0)                    # an owner with no entry in the user database
        with self.assertRaises(idmap.Refused) as e: idmap.plan([('--rw', d)], A, AG)
        self.assertIn('is in the group root', str(e.exception))

    def test_a_path_to_map_that_is_or_lies_below_a_symbolic_link_root_does_not_own_is_refused(self):
        # The owner of a granted path made it a link to another user's closed directory; the mount mapped that
        # user to the agent, which then read and wrote that user's files (an outside review of f2be888, run on
        # Ubuntu 26.10).
        Q = 1600                                                                       # the other user
        other = self.make('home-q', 'private', mode=0o700); self.owners[other] = (Q, Q)
        home = self.make('home-p', mode=0o700)
        os.symlink(other, os.path.join(home, 'work')); os.symlink(os.path.join(self.top, 'home-q'), os.path.join(home, 'via'))
        for path in (os.path.join(home, 'work'), os.path.join(home, 'via', 'private')):
            self.owners[path] = (Q, Q)                                                 # what stat() gives through the link
            for option in ('--ro', '--rw'):
                with self.assertRaises(idmap.Refused) as e: idmap.plan([(option, path)], A, AG)
                self.assertIn('is a symbolic link that root does not own', str(e.exception)); self.assertIn(other, str(e.exception))
        self.assertEqual(idmap.link(os.path.join(home, 'via', 'private')), os.path.join(home, 'via'))
        # A link root owns is the administrator's, and a path that needs no mount is not examined.
        self.owners[os.path.join(home, 'via')] = (0, 0)
        self.assertEqual(idmap.plan([('--rw', os.path.join(home, 'via', 'private'))], A, AG)[0], [(os.path.join(home, 'via', 'private'), Q, Q)])
        self.owners[os.path.join(home, 'work')] = (A, AG); self.assertEqual(idmap.plan([('--rw', os.path.join(home, 'work'))], A, AG), ([], []))
        real = self.make('home-p', 'data', mode=0o700); self.assertIsNone(idmap.link(real))

    def test_a_path_inside_a_mapped_directory_gets_no_mount_of_its_own(self):
        d = self.make('home', mode=0o700); inner = self.make('home', 'inner', mode=0o700); beside = self.make('home2', mode=0o700)
        self.assertEqual(idmap.plan([('--ro', inner), ('--rw', d), ('--rw', beside)], A, AG)[0], [(d, P, PG), (beside, P, PG)])

    def test_the_first_directory_above_that_other_users_cannot_enter_is_covered(self):
        home = self.make('home', mode=0o750); d = self.make('home', 'a', 'proj', mode=0o700); e = self.make('home', 'b', mode=0o700)
        self.assertEqual(idmap.plan([('--rw', d), ('--rw', e)], A, AG), ([(d, P, PG), (e, P, PG)], [home]))

    def test_a_file_is_mapped_when_its_user_cannot_read_it(self):
        f = self.make('key', mode=0o600, file=True); g = self.make('open', mode=0o644, file=True)
        self.assertEqual(idmap.plan([('--ro', f), ('--ro', g)], A, AG)[0], [(f, P, PG)])


class Foreign(Base):
    def test_entries_with_another_owner_or_group_are_counted_and_the_first_named(self):
        d = self.make('proj'); a = self.make('proj', 'a', file=True); b = self.make('proj', 'sub'); c = self.make('proj', 'sub', 'c', file=True)
        self.assertEqual(idmap.foreign(d, P, PG), (0, []))
        self.owners[a] = (P, 27); self.owners[c] = (0, 0)
        count, first = idmap.foreign(d, P, PG)
        self.assertEqual((count, sorted(first)), (2, sorted([a, c])))
        self.assertEqual(idmap.foreign(d, P, PG, most=1)[0], 2); self.assertEqual(len(idmap.foreign(d, P, PG, most=1)[1]), 1)


class Units(Base):
    def test_the_mount_unit_binds_the_path_with_the_mapping_and_asserts_the_source(self):
        d = self.make('proj', mode=0o700)
        text = idmap.text('mail', 1, d, P, PG, A, AG)
        for line in (f'AssertPathIsDirectory={d}\nAssertPathIsSymbolicLink=!{d}\n\n[Mount]\n', f'What={d}\n', 'Where=/run/nobby-agents-harness/idmap/mail/1\n', 'Type=none\n',
                     f'Options=bind,nosuid,nodev,X-mount.idmap=u:{P}:{A}:1 g:{PG}:{AG}:1\n'): self.assertIn(line, text)
        for word in ('After=', 'Before=', 'DefaultDependencies', '[Install]'): self.assertNotIn(word, text)
        f = self.make('key', mode=0o600, file=True)
        self.assertIn(f'AssertPathExists={f}\nAssertPathIsSymbolicLink=!{f}\n', idmap.text('mail', 2, f, P, PG, A, AG))

    def test_the_lines_of_the_agents_unit(self):
        self.assertEqual(idmap.lines('mail', [], []), ([], []))
        unit, service = idmap.lines('mail', [('/home/p/a', P, PG), ('/home/p/b', P, PG)], ['/home/p'])
        self.assertEqual(unit, ['RequiresMountsFor=/run/nobby-agents-harness/idmap/mail/1 /run/nobby-agents-harness/idmap/mail/2'])
        self.assertEqual(service, ['TemporaryFileSystem=/home/p:mode=0755',
                                   'BindPaths=/run/nobby-agents-harness/idmap/mail/1:/home/p/a /run/nobby-agents-harness/idmap/mail/2:/home/p/b'])

    def test_write_makes_one_file_for_each_mount_and_of_finds_them_and_no_other_agents(self):
        d, e = self.make('a', mode=0o700), self.make('b', mode=0o700)
        names = idmap.write('mail', [(d, P, PG), (e, P, PG)], A, AG)
        self.assertEqual(names, [idmap.unit('mail', 1), idmap.unit('mail', 2)])
        idmap.write('mail-2', [(d, P, PG)], A, AG)
        self.assertEqual(idmap.of('mail'), [os.path.join(self.units, n) for n in names])
        self.assertEqual(len(idmap.of('mail-2')), 1); self.assertEqual(idmap.of('none'), [])
        self.assertEqual(os.stat(idmap.of('mail')[0]).st_mode & 0o777, 0o644)

    def test_write_refuses_an_agent_that_has_mount_units_and_a_path_a_unit_cannot_carry(self):
        d = self.make('a', mode=0o700); idmap.write('mail', [(d, P, PG)], A, AG)
        with self.assertRaises(idmap.Refused): idmap.write('mail', [(d, P, PG)], A, AG)
        for bad in ('with space', 'with:colon', 'with%percent'):
            with self.assertRaises(idmap.Refused): idmap.write('other', [(self.make(bad), P, PG)], A, AG)
        self.assertEqual(idmap.of('other'), [])

    def test_plan_refuses_a_path_to_map_that_write_refuses_with_the_reason_write_gives(self):
        # Through release 0.8.6 plan() returned such a path, a preview succeeded, and write() refused it at the apply.
        for bad, said in (('with:colon', 'has a colon (:) in its name and needs an ID-mapped mount'), ('with%percent', 'a percent sign (%)'), ('with$dollar', 'a dollar sign ($)'),
                          ('with space', 'a space'), ('with"quote', 'a double quotation mark (")'), ('with\\', 'a backslash (\\)')):
            d = self.make(bad, mode=0o700)
            with self.assertRaises(idmap.Refused) as planned: idmap.plan([('--ro', d)], A, AG)
            with self.assertRaises(idmap.Refused) as written: idmap.write('other', [(d, P, PG)], A, AG)
            self.assertEqual(str(planned.exception), str(written.exception)); self.assertIn(said, str(planned.exception)); self.assertIn(d, str(planned.exception))
        self.assertEqual(idmap.of('other'), [])

    def test_plan_leaves_a_path_with_a_colon_that_needs_no_mount_and_maps_one_with_ordinary_characters(self):
        open_to_all, private = self.make('with:colon', mode=0o755), self.make('a-b_c.d+e@f,g', mode=0o700)
        self.assertEqual(idmap.plan([('--ro', open_to_all), ('--rw', private)], A, AG)[0], [(private, P, PG)])
        self.assertEqual(len(idmap.write('other', [(private, P, PG)], A, AG)), 1)

    def test_start_reloads_and_starts_each_and_names_the_one_that_fails(self):
        self.assertIsNone(idmap.start(['a.mount', 'b.mount']))
        self.assertEqual(self.asked, [['daemon-reload'], ['start', 'a.mount'], ['start', 'b.mount']])
        idmap._systemctl = lambda *argv, **more: (argv != ('start', 'b.mount'), 'no')
        self.addCleanup(setattr, idmap, 'reason', idmap.reason); idmap.reason = lambda name: 'wrong fs type'
        self.assertEqual(idmap.start(['a.mount', 'b.mount']), ('b.mount', 'wrong fs type'))

    def test_start_reads_each_mount_back_and_fails_one_that_was_made_without_the_mapping(self):
        info = os.path.join(self.top, 'mountinfo'); self.addCleanup(setattr, idmap, 'MOUNTINFO', idmap.MOUNTINFO); idmap.MOUNTINFO = info
        with open(info, 'w') as f:
            f.write('36 25 8:1 /home/p/a /run/m/x/1 rw,nosuid,nodev,relatime,idmapped shared:1 - ext4 /dev/sda1 rw\n'
                    '37 25 0:40 /d /run/m/x/2 rw,relatime shared:2 - ramfs none rw\n'
                    '38 25 8:1 /old /run/m/x/3 rw,idmapped - ext4 /dev/sda1 rw\n39 25 8:1 /new /run/m/x/3 rw,relatime - ext4 /dev/sda1 rw\n')
        self.assertEqual((idmap.mapped('/run/m/x/1'), idmap.mapped('/run/m/x/2'), idmap.mapped('/run/m/x/3'), idmap.mapped('/run/m/x/9')), (True, False, False, False))
        self.assertIsNone(idmap.start(['a.mount'], ['/run/m/x/1']))
        name, why = idmap.start(['a.mount', 'b.mount'], ['/run/m/x/1', '/run/m/x/2'])
        self.assertEqual(name, 'b.mount'); self.assertIn('made without the ID mapping', why)

    def test_remove_also_removes_the_mount_points_systemd_made(self):
        self.addCleanup(setattr, idmap, 'ROOT', idmap.ROOT); idmap.ROOT = os.path.join(self.top, 'idmap')
        d = self.make('a', mode=0o700); idmap.write('mail', [(d, P, PG), (d + '2', P, PG)], A, AG)
        os.makedirs(os.path.join(idmap.ROOT, 'mail', '1')); open(os.path.join(idmap.ROOT, 'mail', '2'), 'w').close()
        idmap.remove('mail')
        self.assertFalse(os.path.exists(os.path.join(idmap.ROOT, 'mail')))

    def test_remove_stops_each_and_deletes_its_file(self):
        d = self.make('a', mode=0o700); names = idmap.write('mail', [(d, P, PG)], A, AG); idmap.write('other', [(d, P, PG)], A, AG)
        gone = idmap.remove('mail')
        self.assertEqual((gone, self.asked), ([os.path.join(self.units, names[0])], [['stop', names[0]], ['reset-failed', names[0]]]))     # a unit whose start failed is not left in systemctl --failed
        self.assertEqual((idmap.of('mail'), len(idmap.of('other'))), ([], 1))
        self.assertEqual(idmap.remove('mail'), [])



class Recovery(Base):
    """Issue 91: a mount that does not stop, a mount that is not what its unit states, and what restore() reports."""
    def setUp(self):
        super().setUp()
        self.info = os.path.join(self.top, 'mountinfo'); open(self.info, 'w').close()
        self.addCleanup(setattr, idmap, 'MOUNTINFO', idmap.MOUNTINFO); idmap.MOUNTINFO = self.info
        self.addCleanup(setattr, idmap, 'ROOT', idmap.ROOT); idmap.ROOT = os.path.join(self.top, 'run')
        self.fails = set()
        idmap._systemctl = lambda *argv, **more: (self.asked.append(list(argv)), (' '.join(argv) not in self.fails, 'no' if ' '.join(argv) in self.fails else ''))[1]
        self.addCleanup(setattr, idmap, 'reason', idmap.reason); idmap.reason = lambda name: ''

    def mount(self, *points, options='rw,idmapped'):
        with open(self.info, 'a') as f:
            for p in points: f.write(f'36 25 0:32 / {p} {options} shared:1 - ext4 /dev/x rw\n')

    def test_what_a_mount_unit_states_is_read_back_from_its_text(self):
        d = self.make('code')
        self.assertEqual(idmap.parse(idmap.text('mail', 2, d, 1700, 27, A, AG)), (d, idmap.where('mail', 2), 1700, 27, A, AG))
        for other in ('', '[Mount]\nWhat=/a\n', '[Mount]\nWhat=/a\nWhere=/b\nOptions=bind\n', '# What=/a\n# Where=/b\n# Options=X-mount.idmap=u:1:2:1 g:3:4:1\n'):
            self.assertIsNone(idmap.parse(other))

    def test_a_mount_is_at_a_point_when_mountinfo_has_it_and_that_is_not_known_when_it_cannot_be_read(self):
        self.mount('/run/m/1')
        self.assertEqual((idmap.mounted('/run/m/1'), idmap.mounted('/run/m/2'), idmap.mounted('/run/m')), (True, False, False))
        idmap.MOUNTINFO = os.path.join(self.top, 'none'); self.assertIsNone(idmap.mounted('/run/m/1'))

    def test_a_started_mount_is_compared_with_its_source_and_its_mapping(self):
        source, other, point = self.make('code'), self.make('other'), self.make('point')
        self.owners[source] = (1700, 27)
        real = idmap._stat
        seen = {'of': source, 'as': (A, AG)}             # what is mounted at the point, and its owner there
        def through(path, *a, **k):
            if str(path) != point: return real(path, *a, **k)
            st = real(seen['of'], *a, **k)
            return type('Stat', (), {'st_uid': seen['as'][0], 'st_gid': seen['as'][1], 'st_mode': st.st_mode, 'st_dev': st.st_dev, 'st_ino': st.st_ino})()
        idmap._stat = through
        args = (point, source, 1700, 27, A, AG)
        self.assertIn('without the ID mapping', idmap.check(*args))                       # not mounted at all, or not mapped
        self.mount(point, options='rw'); self.assertIn('without the ID mapping', idmap.check(*args))
        self.mount(point); self.assertIsNone(idmap.check(*args))
        seen['of'] = other; self.assertEqual(idmap.check(*args), f'what is mounted at {point} is not {source}')     # an earlier mount still at the point
        seen['of'] = source; seen['as'] = (4999, AG)
        self.assertIn(f'with another mapping than its unit states: its owner there is UID 4999, GID {AG}, and the agent is UID {A}, GID {AG}', idmap.check(*args))
        seen['as'] = (A, 65534); self.assertIn('another mapping', idmap.check(*args))
        self.owners[source] = (1700, 0); self.assertIsNone(idmap.check(*args))            # the group of the source is not the mapped one: not compared
        # The source has another owner than the unit maps, or is reached through a link root does not own: the path
        # changed after the plan. Both were accepted, with no comparison of the mapping (an outside review of f2be888).
        seen['as'] = (A, AG); self.owners[source] = (1800, 27)
        self.assertIn(f'is owned by UID 1800, and its mount unit maps UID 1700 to the agent', idmap.check(*args))
        self.owners[source] = (1700, 27); self.assertIsNone(idmap.check(*args))
        via = os.path.join(self.top, 'via'); os.symlink(source, via); self.owners[via] = (1700, 27)
        seen['of'] = via; self.assertIn(f'{via} is a symbolic link that root does not own', idmap.check(point, via, 1700, 27, A, AG))
        seen['of'] = source; os.rmdir(source); self.assertIn('could not be read after the mount was started', idmap.check(*args))

    def test_start_compares_each_mount_when_it_is_given_what_was_written(self):
        d = self.make('code', mode=0o700); self.owners[d] = (1700, 27)
        names = idmap.write('mail', [(d, 1700, 27)], A, AG)
        said = []
        self.addCleanup(setattr, idmap, 'check', idmap.check); idmap.check = lambda *a: said.append(a) or 'what is mounted there is not it'
        self.assertEqual(idmap.start(names, [idmap.where('mail', 1)], [(d, 1700, 27)], A, AG), (names[0], 'what is mounted there is not it'))
        self.assertEqual(said, [(idmap.where('mail', 1), d, 1700, 27, A, AG)])
        idmap.check = lambda *a: None
        self.assertIsNone(idmap.start(names, [idmap.where('mail', 1)], [(d, 1700, 27)], A, AG))

    def test_a_mount_that_is_still_there_after_the_stop_keeps_its_unit_and_the_others_are_removed(self):
        a, b = self.make('a', mode=0o700), self.make('b', mode=0o700); self.owners[a] = self.owners[b] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27), (b, 1700, 27)], A, AG)
        first, second = idmap.of('mail')
        self.mount(idmap.where('mail', 2))                                               # a process keeps it: systemctl stop did not unmount it
        self.assertEqual((idmap.remove('mail'), idmap.of('mail')), ([first], [second]))
        self.assertEqual([c for c in self.asked if c[0] == 'stop'], [['stop', os.path.basename(first)], ['stop', os.path.basename(second)]])
        self.assertEqual([c for c in self.asked if c[0] == 'reset-failed'], [['reset-failed', os.path.basename(first)]])      # only for the unit that was deleted
        with self.assertRaises(idmap.Refused): idmap.write('mail', [(a, 1700, 27)], A, AG)        # its mount point is not used again
        open(self.info, 'w').close()
        self.assertEqual((idmap.remove('mail'), idmap.of('mail')), ([second], []))

    def test_a_unit_is_deleted_only_when_its_mount_is_confirmed_gone_and_not_when_that_is_not_known(self):
        # Through commit 54ae70a mount information that could not be read, and a unit with no mount point in it, counted as a stopped mount.
        a, b = self.make('a', mode=0o700), self.make('b', mode=0o700); self.owners[a] = self.owners[b] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27), (b, 1700, 27)], A, AG); first, second = idmap.of('mail')
        idmap.MOUNTINFO = os.path.join(self.top, 'unreadable')                         # the stop failed or not: nothing says which
        self.assertEqual((idmap.stopped(first), idmap.remove('mail'), idmap.of('mail')), (None, [], [first, second]))
        self.assertEqual(idmap.why_left(first), f'whether the mount of {os.path.basename(first)} stopped could not be verified: {idmap.MOUNTINFO} could not be read')
        self.assertIn('No mount unit is removed or replaced on that basis', idmap.said_left([first, second]))
        idmap.MOUNTINFO = self.info
        with open(second) as f: text = f.read()
        with open(second, 'w') as f: f.write(text.replace('Where=', '# Where='))        # edited by hand: its mount point is not stated
        self.assertEqual((idmap.point_of(second), idmap.stopped(second)), (None, None))
        self.assertEqual((idmap.remove('mail'), idmap.of('mail')), ([first], [second]))
        self.assertEqual(idmap.why_left(second), f'{os.path.basename(second)} states no mount point, so whether its mount stopped could not be verified')
        with open(second, 'w') as f: f.write(text.replace('Options=', 'Options=ro,'))    # not the form nobby writes, and its mount point is stated: that is enough here
        self.assertEqual((idmap.stopped(second), idmap.remove('mail'), idmap.of('mail')), (True, [second], []))

    def test_restore_counts_an_earlier_unit_it_cannot_compare_as_not_restored(self):
        a = self.make('a', mode=0o700); self.owners[a] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27)], A, AG); file = idmap.of('mail')[0]
        with open(file) as f: earlier = {file: f.read().replace('X-mount.idmap=', 'X-mount.other=')}
        idmap.remove('mail')
        self.addCleanup(setattr, idmap, 'check', idmap.check); idmap.check = lambda *a: self.fail('there is nothing to compare it with')
        self.assertEqual(idmap.restore('mail', earlier), [f'{os.path.basename(file)}: it does not have the form nobby writes, so its mount could not be compared with it'])

    def test_restore_writes_reloads_starts_and_compares_and_reports_nothing_when_all_is_as_it_was(self):
        a = self.make('a', mode=0o700); self.owners[a] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27)], A, AG); file = idmap.of('mail')[0]
        with open(file) as f: earlier = {file: f.read()}
        idmap.remove('mail'); self.asked.clear()
        checked = []
        self.addCleanup(setattr, idmap, 'check', idmap.check); idmap.check = lambda *args: checked.append(args) and None
        self.assertEqual(idmap.restore('mail', earlier), [])
        with open(file) as f: self.assertEqual(f.read(), earlier[file])
        self.assertEqual(self.asked, [['daemon-reload'], ['start', os.path.basename(file)]])
        self.assertEqual(checked, [(idmap.where('mail', 1), a, 1700, 27, A, AG)])

    def test_restore_tries_every_step_and_reports_each_that_failed(self):
        a, b = self.make('a', mode=0o700), self.make('b', mode=0o700); self.owners[a] = self.owners[b] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27), (b, 1700, 27)], A, AG); first, second = idmap.of('mail')
        earlier = {}
        for file in (first, second):
            with open(file) as f: earlier[file] = f.read()
        idmap.remove('mail')
        self.addCleanup(setattr, idmap, 'check', idmap.check); idmap.check = lambda point, *rest: 'what is mounted there is not it' if point == idmap.where('mail', 2) else None
        self.fails = {'daemon-reload'}
        self.assertEqual(idmap.restore('mail', earlier), ['systemctl daemon-reload failed: no, so systemd may not have read the units', f'{os.path.basename(second)}: what is mounted there is not it'])
        idmap.remove('mail'); self.fails = {f'start {os.path.basename(first)}'}; idmap.check = lambda *a: None
        self.assertEqual(idmap.restore('mail', earlier), [f'{os.path.basename(first)} could not be started: no'])
        self.assertTrue(os.path.exists(second))                                           # the second was still written and started

    def test_restore_reports_a_new_mount_unit_that_could_not_be_stopped(self):
        a, b = self.make('a', mode=0o700), self.make('b', mode=0o700); self.owners[a] = self.owners[b] = (1700, 27)
        idmap.write('mail', [(a, 1700, 27), (b, 1700, 27)], A, AG); first, second = idmap.of('mail')
        with open(first) as f: earlier = {first: f.read()}                                # the agent had one mount; the second is the new one
        self.mount(idmap.where('mail', 2))
        self.addCleanup(setattr, idmap, 'check', idmap.check); idmap.check = lambda *a: None
        self.assertEqual(idmap.restore('mail', earlier), [f'{os.path.basename(second)} could not be stopped: its mount is still there, so {second} is left'])

if __name__ == '__main__':
    unittest.main()
