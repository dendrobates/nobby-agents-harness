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
                return type('Stat', (), {'st_uid': uid, 'st_gid': gid, 'st_mode': st.st_mode})()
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
        for line in (f'AssertPathIsDirectory={d}\n', f'What={d}\n', 'Where=/run/nobby-agents-harness/idmap/mail/1\n', 'Type=none\n',
                     f'Options=bind,nosuid,nodev,X-mount.idmap=u:{P}:{A}:1 g:{PG}:{AG}:1\n'): self.assertIn(line, text)
        for word in ('After=', 'Before=', 'DefaultDependencies', '[Install]'): self.assertNotIn(word, text)
        f = self.make('key', mode=0o600, file=True)
        self.assertIn(f'AssertPathExists={f}\n', idmap.text('mail', 2, f, P, PG, A, AG))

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
        self.assertEqual((gone, self.asked), ([os.path.join(self.units, names[0])], [['stop', names[0]]]))
        self.assertEqual((idmap.of('mail'), len(idmap.of('other'))), ([], 1))
        self.assertEqual(idmap.remove('mail'), [])


if __name__ == '__main__':
    unittest.main()
