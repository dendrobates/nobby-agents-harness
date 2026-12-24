#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Tests of nobby_harness/users.py and of nobby user list (nobby_harness/user_cli.py).

No user is created on this machine. /etc/sysusers.d and the units directory are temporary
directories, and systemd-sysusers is a script that writes down the file it was given; a user
then exists for these tests when a test says so. The users of this machine are read where a
test needs one that exists: the one running the tests."""
import io, os, pwd, grp, shutil, stat, sys, tempfile, unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')))
from nobby_harness import user_cli, users

ME = pwd.getpwuid(os.getuid()).pw_name


class Base(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix='nobby-users-test-'); self.addCleanup(shutil.rmtree, self.top)
        self.units, self.sys, self.bin, self.ran = (os.path.join(self.top, d) for d in ('units', 'sysusers.d', 'bin', 'ran'))
        os.makedirs(self.units); os.makedirs(self.bin)
        for name, value in (('UNITS', self.units), ('SYSUSERS', self.sys)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, value)
        path = os.environ['PATH']; os.environ['PATH'] = self.bin + os.pathsep + path; self.addCleanup(os.environ.__setitem__, 'PATH', path)
        self.tool(f'printf "%s\\n" "$*" >> "{self.ran}"\n')
        self.there = set()              # users that exist for a test, besides those of this machine
        real = users.exists; self.addCleanup(setattr, users, 'exists', real)
        users.exists = lambda user: user in self.there or real(user)
        self.entries = {}               # user -> (comment, home, shell) of a user that exists for a test: what getpwnam() and getpwall() would give
        for name, stand_in in (('entry', lambda user, real=users.entry: self.entries[user] if user in self.entries else real(user)), ('local', lambda: list(self.entries))):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, stand_in)

    def tool(self, body):
        with open(os.path.join(self.bin, 'systemd-sysusers'), 'w') as f: f.write('#!/bin/sh\n' + body)
        os.chmod(os.path.join(self.bin, 'systemd-sysusers'), 0o755)

    def unit(self, agent, *service, dropins=()):
        path = os.path.join(self.units, f'agent-{agent}.service')
        with open(path, 'w') as f: f.write('[Unit]\nDescription=x\n\n[Service]\n' + '\n'.join(service) + '\n')
        for i, lines in enumerate(dropins):
            os.makedirs(path + '.d', exist_ok=True)
            with open(os.path.join(path + '.d', f'{10 + i}-x.conf'), 'w') as f: f.write(lines)

    def asked(self):
        try:
            with open(self.ran) as f: return f.read().splitlines()
        except FileNotFoundError: return []


class Names(Base):
    def test_the_user_of_an_agent_is_nobby_agent_and_its_name(self):
        self.assertEqual(users.default('mail'), '_nobby-agent-mail')
        self.assertEqual(users.record('_nobby-agent-mail'), os.path.join(self.sys, '_nobby-agent-mail.conf'))

    def test_a_name_of_18_characters_fits_and_one_of_19_does_not(self):
        self.assertTrue(users.fits('a' * 18)); self.assertEqual(len(users.default('a' * 18)), 31)
        self.assertFalse(users.fits('a' * 19))

    def test_the_file_has_one_line_with_no_colon_in_the_comment_field(self):
        text = users.text('_nobby-agent-mail', 'mail', '/var/lib/nobby-agents/mail')
        lines = [l for l in text.splitlines() if not l.startswith('#')]
        self.assertEqual(lines, ['u _nobby-agent-mail - "Agent mail" /var/lib/nobby-agents/mail /usr/sbin/nologin'])
        self.assertNotIn(':', lines[0])


class Create(Base):
    def test_it_writes_the_file_and_gives_that_one_file_to_systemd_sysusers(self):
        self.tool(f'printf "%s\\n" "$*" >> "{self.ran}"\n'); self.there.add('_nobby-agent-mail')
        users.exists = lambda user, real=users.exists: bool(self.asked()) and real(user)        # there once the tool has run
        self.assertEqual(users.create('mail', '/var/lib/nobby-agents/mail'), '_nobby-agent-mail')
        record = os.path.join(self.sys, '_nobby-agent-mail.conf')
        self.assertEqual(self.asked(), [record]); self.assertEqual(stat.S_IMODE(os.stat(record).st_mode), 0o644)
        self.assertTrue(users.created('_nobby-agent-mail'))

    def test_it_creates_the_directory_of_the_files_when_the_machine_has_none(self):
        self.there.add('_nobby-agent-mail')
        users.exists = lambda user, real=users.exists: bool(self.asked()) and real(user)
        self.assertFalse(os.path.exists(self.sys)); users.create('mail', '/h')
        self.assertEqual(stat.S_IMODE(os.stat(self.sys).st_mode), 0o755)

    def test_a_name_too_long_is_refused_before_anything_is_written(self):
        with self.assertRaises(users.Refused) as c: users.create('a' * 19, '/h')
        self.assertIn('32 characters, and systemd-sysusers accepts 31', str(c.exception)); self.assertIn('at most 18 characters', str(c.exception))
        self.assertEqual((os.path.exists(self.sys), self.asked()), (False, []))

    def test_a_user_of_that_name_the_harness_did_not_create_is_refused_and_not_touched(self):
        self.there.add('_nobby-agent-mail')
        with self.assertRaises(users.Refused) as c: users.create('mail', '/h')
        self.assertEqual(str(c.exception), 'there is a user "_nobby-agent-mail" that the harness did not create. To run the agent as it: --user _nobby-agent-mail')
        self.assertEqual((os.path.exists(self.sys), self.asked()), (False, []))

    def test_a_user_the_harness_created_earlier_is_used_again_and_nothing_is_run(self):
        os.makedirs(self.sys)
        with open(users.record('_nobby-agent-mail'), 'w') as f: f.write(users.text('_nobby-agent-mail', 'mail', '/h'))
        self.there.add('_nobby-agent-mail')
        self.assertEqual(users.create('mail', '/h'), '_nobby-agent-mail'); self.assertEqual(self.asked(), [])

    def test_systemd_sysusers_failing_removes_the_file_it_wrote_and_gives_the_tools_last_line(self):
        self.tool('echo first >&2; echo "Failed: the reason" >&2; exit 1\n')
        with self.assertRaises(users.Refused) as c: users.create('mail', '/h')
        self.assertEqual(str(c.exception), 'the user "_nobby-agent-mail" could not be created: systemd-sysusers: Failed: the reason')
        self.assertEqual(os.listdir(self.sys), [])

    def test_success_reported_with_no_user_made_is_a_failure(self):
        with self.assertRaises(users.Refused) as c: users.create('mail', '/h')
        self.assertIn('it reported success and there is no such user', str(c.exception)); self.assertEqual(os.listdir(self.sys), [])

    def test_no_systemd_sysusers_on_the_machine_is_a_failure_and_leaves_no_file(self):
        os.unlink(os.path.join(self.bin, 'systemd-sysusers'))
        path = os.environ['PATH']; os.environ['PATH'] = self.bin
        try:
            with self.assertRaises(users.Refused) as c: users.create('mail', '/h')
        finally: os.environ['PATH'] = path
        self.assertIn('could not be created: systemd-sysusers:', str(c.exception)); self.assertEqual(os.listdir(self.sys), [])

    def test_a_file_that_names_another_user_is_no_record_of_this_one(self):
        os.makedirs(self.sys)
        with open(users.record('_nobby-agent-mail'), 'w') as f: f.write('# u _nobby-agent-mail\nu another - "x" /h /usr/sbin/nologin\ng _nobby-agent-mail -\n')
        self.assertFalse(users.created('_nobby-agent-mail')); self.assertFalse(users.created('_nobby-agent-none'))


class Unused(Base):
    """The harness never deletes a user (docs/design/agent-identity.md, decision 17), so the user
    of a removed agent stays, and nobby user list shows it."""
    def made(self, user, agent):
        os.makedirs(self.sys, exist_ok=True)
        with open(users.record(user), 'w') as f: f.write(users.text(user, agent, '/x'))

    def test_a_user_the_harness_created_that_no_unit_names_is_unused(self):
        self.made('_nobby-agent-mail', 'mail'); self.made('_nobby-agent-gone', 'gone'); self.unit('mail', 'User=_nobby-agent-mail')
        self.assertEqual(users.unused(), ['_nobby-agent-gone'])

    def test_a_file_the_harness_did_not_write_and_no_directory_give_none(self):
        self.assertEqual(users.unused(), [])
        os.makedirs(self.sys)
        with open(os.path.join(self.sys, '_nobby-agent-other.conf'), 'w') as f: f.write('u someone-else - "x" / /usr/sbin/nologin\n')
        with open(os.path.join(self.sys, 'unrelated.conf'), 'w') as f: f.write('u unrelated - "x" / /usr/sbin/nologin\n')
        self.assertEqual(users.unused(), [])

    def test_the_module_has_nothing_that_deletes_a_user(self):
        with open(users.__file__) as f: text = f.read()
        for word in ('userdel', 'deluser', 'groupdel'): self.assertNotIn(word, text)


class Check(Base):
    def test_a_name_that_fits_and_is_free_or_was_created_by_the_harness_passes(self):
        users.check('mail')
        os.makedirs(self.sys); self.there.add('_nobby-agent-mail')
        with open(users.record('_nobby-agent-mail'), 'w') as f: f.write(users.text('_nobby-agent-mail', 'mail', '/x'))
        users.check('mail')

    def test_a_name_too_long_and_a_user_the_harness_did_not_create_are_refused(self):
        with self.assertRaises(users.Refused) as e: users.check('a' * 19)
        self.assertIn('32 characters, and systemd-sysusers accepts 31', str(e.exception))
        self.there.add('_nobby-agent-mail')
        with self.assertRaises(users.Refused) as e: users.check('mail')
        self.assertIn('--user _nobby-agent-mail', str(e.exception))


class Resolve(Base):
    def test_a_user_of_this_machine_is_its_uid_gid_and_the_name_of_its_group(self):
        self.assertEqual(users.resolve(ME), (os.getuid(), pwd.getpwuid(os.getuid()).pw_gid, grp.getgrgid(pwd.getpwuid(os.getuid()).pw_gid).gr_name))

    def test_no_such_user_is_refused(self):
        with self.assertRaises(users.Refused) as c: users.resolve('no-such-user-here')
        self.assertEqual(str(c.exception), 'there is no user "no-such-user-here" on this machine')

    def test_passwd_is_never_opened(self):
        with open(os.path.join(os.path.dirname(users.__file__), 'users.py')) as f: code = f.read()
        self.assertNotIn("'/etc/passwd'", code); self.assertNotIn('"/etc/passwd"', code); self.assertNotIn('/etc/group', code)


class AUserWhoseFileAPurgeRemoved(Base):
    """A purge of the package removes the files in /etc/sysusers.d and leaves the users
    (https://github.com/dendrobates/nobby-agents-harness/issues/106). No user is created on this machine: `entries` is what NSS would give."""
    def left(self, user='_nobby-agent-mail', comment='Agent mail', home='/var/lib/nobby-agents/mail', shell='/usr/sbin/nologin'):
        self.there.add(user); self.entries[user] = (comment, home, shell)

    def test_a_user_with_no_file_whose_entry_is_the_one_the_harness_writes_is_the_harness_s(self):
        self.left()
        self.assertTrue(users.created('_nobby-agent-mail')); self.assertFalse(users.recorded('_nobby-agent-mail'))
        users.check('mail')                                                           # not refused
        self.left('_nobby-agent-kept', 'Agent kept', '/home/someone', '/usr/sbin/nologin')          # an agent adopted in place: the home of the code's owner
        self.assertTrue(users.created('_nobby-agent-kept'))

    def test_another_comment_another_shell_and_another_name_are_the_owner_s(self):
        for user, comment, shell in (('_nobby-agent-mail', 'Mail robot', '/usr/sbin/nologin'), ('_nobby-agent-mail', 'Agent mail', '/bin/bash'),
                                     ('_nobby-agent-mail', 'Agent news', '/usr/sbin/nologin'), ('mail', 'Agent mail', '/usr/sbin/nologin')):
            self.left(user, comment, shell=shell)
            self.assertFalse(users.created(user), (user, comment, shell))
        with self.assertRaises(users.Refused) as c: users.create('mail', '/h')
        self.assertIn('that the harness did not create', str(c.exception)); self.assertFalse(os.path.exists(self.sys))

    def test_a_file_of_that_name_that_names_another_user_decides_and_the_entry_is_not_read(self):
        self.left(); os.makedirs(self.sys)
        with open(users.record('_nobby-agent-mail'), 'w') as f: f.write('u someone-else - "Agent mail" /h /usr/sbin/nologin\n')
        self.assertFalse(users.created('_nobby-agent-mail'))

    def test_create_writes_its_file_again_with_the_home_the_user_has_and_does_not_run_systemd_sysusers(self):
        self.left()
        self.assertEqual(users.create('mail', '/another/home'), '_nobby-agent-mail')
        with open(users.record('_nobby-agent-mail')) as f: text = f.read()
        self.assertEqual(text, users.text('_nobby-agent-mail', 'mail', '/var/lib/nobby-agents/mail'))
        self.assertEqual((self.asked(), stat.S_IMODE(os.stat(users.record('_nobby-agent-mail')).st_mode), users.recorded('_nobby-agent-mail')), ([], 0o644, True))

    def test_such_a_user_that_no_unit_names_is_unused_and_one_a_unit_names_is_not(self):
        self.left(); self.left('_nobby-agent-news', 'Agent news'); self.left('_nobby-agent-odd', 'Someone')
        self.unit('news', 'User=_nobby-agent-news')
        self.assertEqual(users.unused(), ['_nobby-agent-mail'])


class TheUserOfAUnit(Base):
    def test_it_is_the_last_user_line_of_the_service_section(self):
        self.unit('mail', 'User=first', 'Group=g', 'User=_nobby-agent-mail')
        self.assertEqual(users.of('mail'), '_nobby-agent-mail')

    def test_a_drop_in_decides_over_the_unit_file_and_a_later_drop_in_over_an_earlier(self):
        self.unit('mail', 'User=nobby-agents', dropins=('[Service]\nUser=second\n', '[Unit]\nUser=not-this\n[Service]\n# User=nor-this\nUser=third\n'))
        self.assertEqual(users.of('mail'), 'third')

    def test_a_user_line_outside_the_service_section_and_a_comment_are_not_read(self):
        with open(os.path.join(self.units, 'agent-mail.service'), 'w') as f: f.write('[Unit]\nUser=no\n[Service]\n#User=no\n;User=no\n[Install]\nUser=no\n')
        self.assertIsNone(users.of('mail'))

    def test_no_unit_is_none_and_an_empty_assignment_clears(self):
        self.assertIsNone(users.of('absent'))
        self.unit('mail', 'User=nobby-agents', dropins=('[Service]\nUser=\n',))
        self.assertIsNone(users.of('mail'))

    def test_every_groups_the_agents_by_user_and_reads_agent_units_only(self):
        self.unit('b', 'User=shared'); self.unit('a', 'User=shared'); self.unit('own', 'User=_nobby-agent-own'); self.unit('rootly')
        for other in ('nobby-service@echo.service', 'agent-x.timer', 'agent-Upper.service', 'agent-a.service.bak'):
            with open(os.path.join(self.units, other), 'w') as f: f.write('[Service]\nUser=other\n')
        self.assertEqual(users.every(), {'shared': ['a', 'b'], '_nobby-agent-own': ['own'], None: ['rootly']})
        self.assertEqual(users.agents_of('shared'), ['a', 'b']); self.assertEqual(users.agents_of('shared', but='a'), ['b'])
        self.assertEqual(users.agents_of('nobody'), [])

    def test_a_machine_without_the_units_directory_has_no_agents(self):
        self.assertEqual(users.every(os.path.join(self.top, 'absent')), {})


class WhatSystemdReports(Base):
    """Issue 95: the user an agent runs as is systemd's answer; the files are read when it gives none."""
    def setUp(self):
        super().setUp()
        self.shown, self.asked_for = {}, []
        for name, value in (('_asks_systemd', lambda units: True), ('_shown', lambda names: self.asked_for.append(list(names)) or self.shown)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, value)

    def loaded(self, agent, user='', group='', dropins='', reload='no', state='loaded'):
        self.shown[agent] = {'Id': f'agent-{agent}.service', 'LoadState': state, 'User': user, 'Group': group, 'DropInPaths': dropins, 'NeedDaemonReload': reload}

    def test_the_user_and_group_are_those_systemd_reports_whatever_the_files_state(self):
        self.unit('mail', 'User=_nobby-agent-mail', 'Group=_nobby-agent-mail')
        self.loaded('mail', 'someone', 'staff')                      # set by a drop-in outside agent-NAME.service.d, such as service.d
        who = users.identity('mail')
        self.assertEqual((who.user, who.group, who.source, who.file_user, who.set_in, who.reload), ('someone', 'staff', 'systemd', '_nobby-agent-mail', [], False))
        self.assertEqual((users.of('mail'), users.stated('mail'), users.stated('mail', key='Group')), ('someone', '_nobby-agent-mail', '_nobby-agent-mail'))
        self.assertEqual(users.differs('mail', who), 'the agent "mail" runs as someone, and its unit file names _nobby-agent-mail: a drop-in or a setting of systemd outside the unit file sets it')

    def test_a_unit_with_no_user_runs_as_root_and_one_that_agrees_with_its_file_differs_in_nothing(self):
        self.unit('rootly'); self.loaded('rootly'); self.unit('mail', 'User=u'); self.loaded('mail', 'u', 'u')
        self.assertEqual((users.of('rootly'), users.identity('rootly').source, users.differs('rootly', users.identity('rootly'))), (None, 'systemd', None))
        self.assertIsNone(users.differs('mail', users.identity('mail')))

    def test_the_drop_ins_systemd_applied_that_assign_the_user_or_group_are_named(self):
        self.unit('mail', 'User=_nobby-agent-mail', dropins=('[Service]\nMemoryMax=1G\n', '[Service]\nUser=someone\n'))
        d = os.path.join(self.units, 'agent-mail.service.d')
        other = os.path.join(self.top, 'service.d'); os.makedirs(other)
        with open(os.path.join(other, '50-all.conf'), 'w') as f: f.write('[Service]\nGroup=staff\n')
        self.loaded('mail', 'someone', 'staff', dropins=' '.join([os.path.join(d, '10-x.conf'), os.path.join(d, '11-x.conf'), os.path.join(other, '50-all.conf')]))
        who = users.identity('mail')
        self.assertEqual(who.set_in, [os.path.join(d, '11-x.conf'), os.path.join(other, '50-all.conf')])
        self.assertIn(f'{os.path.join(d, "11-x.conf")}, {os.path.join(other, "50-all.conf")} sets it', users.differs('mail', who))

    def test_a_unit_file_changed_since_systemd_loaded_it_is_stated(self):
        self.unit('mail', 'User=new'); self.loaded('mail', 'old', 'old', reload='yes')
        who = users.identity('mail')
        self.assertEqual((who.user, who.file_user, who.reload), ('old', 'new', True))
        self.assertIn('systemd has not read the unit file since it changed: sudo systemctl daemon-reload', users.differs('mail', who))

    def test_with_a_reload_pending_a_command_that_changes_the_agent_reloads_systemd_before_it_reads_the_answer(self):
        # systemd reports NeedDaemonReload=yes for every unit after any unit was enabled without a reload, as snapd does at a
        # refresh: a refusal for it stopped commands for agents nobody had touched (found in the release checks of 0.8.6).
        self.unit('mail', 'User=new'); self.loaded('mail', 'old', 'old', reload='yes')
        reloads = []
        def reload(): reloads.append(1); self.loaded('mail', 'new', 'new'); return True
        self.addCleanup(setattr, users, '_reload', users._reload); users._reload = reload
        self.assertEqual((users.current('mail').user, reloads), ('old', []))              # a preview: as reported, and nothing is reloaded
        who = users.current('mail', reload=True)
        self.assertEqual((who.user, who.group, who.reload, reloads), ('new', 'new', False, [1]))
        self.assertEqual((users.current('mail', reload=True).user, reloads), ('new', [1]))   # nothing pending: no second reload
        self.shown = None; self.assertEqual((users.current('mail', reload=True).source, reloads), ('unit_files', [1]))   # no answer: the files, and no reload

    def test_a_reload_that_fails_or_changes_nothing_is_refused(self):
        self.unit('mail', 'User=new'); self.loaded('mail', 'old', 'old', reload='yes')
        self.addCleanup(setattr, users, '_reload', users._reload)
        for worked, said in ((False, 'systemctl daemon-reload failed'), (True, 'systemctl daemon-reload did not change that')):
            users._reload = lambda: worked
            with self.assertRaises(users.Refused) as e: users.current('mail', reload=True)
            self.assertIn(said, str(e.exception)); self.assertIn('Nothing was changed. Run sudo systemctl daemon-reload, then run this command again.', str(e.exception))

    def test_the_group_is_the_one_the_unit_assigns_by_name_or_number_and_otherwise_the_users_own(self):
        real = users.resolve; self.addCleanup(setattr, users, 'resolve', real); users.resolve = lambda user: (1700, 1701, 'own')
        mine = grp.getgrgid(os.getgid())
        def as_(group): return users.resolve_as(users.Identity('u', group, 'systemd', 'u', [], False))
        self.assertEqual((as_(None), as_(''), as_('own')), ((1700, 1701, 'own'),) * 3)
        self.assertEqual((as_(mine.gr_name), as_(str(mine.gr_gid))), ((1700, mine.gr_gid, mine.gr_name),) * 2)
        with self.assertRaises(users.Refused) as e: as_('no-such-group-here')
        self.assertIn('there is no group "no-such-group-here" on this machine', str(e.exception))

    def test_without_an_answer_from_systemd_or_for_a_unit_it_has_not_loaded_the_files_are_read_and_that_is_stated(self):
        self.unit('mail', 'User=nobby-agents', 'Group=g', dropins=('[Service]\nUser=second\n',))
        for answer in (None, {}, 'not-found', 'masked', 'bad-setting'):
            self.shown = answer if not isinstance(answer, str) else {}
            if isinstance(answer, str): self.loaded('mail', 'ignored', state=answer)
            who = users.identity('mail')
            self.assertEqual((who.user, who.group, who.source, who.file_user), ('second', 'g', 'unit_files', 'nobby-agents'), answer)
            self.assertEqual(who.set_in, [os.path.join(self.units, 'agent-mail.service.d', '10-x.conf')])
            self.assertIsNone(users.differs('mail', who))             # nothing to compare the files with

    def test_every_asks_systemd_once_for_all_agents_and_groups_them_by_the_user_each_runs_as(self):
        self.unit('a', 'User=shared'); self.unit('b', 'User=_nobby-agent-b'); self.unit('c', 'User=shared')
        self.loaded('a', 'shared'); self.loaded('b', 'shared'); self.loaded('c', 'other')        # b and c run as another user than their files name
        self.assertEqual(users.every(), {'shared': ['a', 'b'], 'other': ['c']})
        self.assertEqual(self.asked_for, [['a', 'b', 'c']])
        self.assertEqual(users.agents_of('shared', but='a'), ['b'])

    def test_with_the_directories_of_a_test_systemd_is_not_asked(self):
        self.unit('mail', 'User=u'); self.loaded('mail', 'other')
        users._asks_systemd = lambda units: False
        self.assertEqual((users.of('mail'), users.identity('mail').source, self.asked_for), ('u', 'unit_files', []))

    def test_what_systemctl_show_prints_for_several_units_is_read_by_unit(self):
        real = users.subprocess.run; self.addCleanup(setattr, users.subprocess, 'run', real)
        out = ('Id=agent-a.service\nLoadState=loaded\nUser=u\nGroup=\nDropInPaths=/x/1.conf /x/2.conf\nNeedDaemonReload=no\n\n'
               'Id=agent-b.service\nLoadState=not-found\nUser=\nGroup=\nDropInPaths=\nNeedDaemonReload=no\n')
        ran = []
        users.subprocess.run = lambda argv, **k: ran.append(argv) or type('R', (), {'returncode': 0, 'stdout': out})()
        self.addCleanup(setattr, users, '_shown', users._shown); users._shown = type(self).real_shown
        got = users._shown(['a', 'b'])
        self.assertEqual((got['a']['User'], got['a']['DropInPaths'], got['b']['LoadState']), ('u', '/x/1.conf /x/2.conf', 'not-found'))
        self.assertEqual(ran[0][:4], ['systemctl', 'show', 'agent-a.service', 'agent-b.service'])
        users.subprocess.run = lambda argv, **k: type('R', (), {'returncode': 1, 'stdout': ''})()
        self.assertIsNone(users._shown(['a']))
        def missing(argv, **k): raise FileNotFoundError(argv[0])
        users.subprocess.run = missing
        self.assertIsNone(users._shown(['a'])); self.assertEqual(users._shown([]), {})
    real_shown = staticmethod(users._shown)


class StateRoot(Base):
    def root(self, mode=0o750):
        root = os.path.join(self.top, 'state'); os.makedirs(os.path.join(root, 'old')); os.makedirs(os.path.join(root, 'harness')); os.makedirs(os.path.join(root, 'closed'))
        with open(os.path.join(root, 'file'), 'w'): pass
        os.symlink('/etc', os.path.join(root, 'link'))
        for name, m in (('old', 0o755), ('harness', 0o750), ('closed', 0o700), ('file', 0o644)): os.chmod(os.path.join(root, name), m)
        os.chmod(root, mode)
        return root

    def modes(self, root): return {n: oct(stat.S_IMODE(os.lstat(os.path.join(root, n)).st_mode)) for n in ('.', 'old', 'harness', 'closed', 'file')}

    def test_a_root_of_release_0_8_3_becomes_0751_after_its_entries_lost_all_access_for_other_users(self):
        root = self.root()
        order = []
        real = os.chmod
        def chmod(path, mode): order.append(os.path.relpath(path, root)); return real(path, mode)
        os.chmod = chmod
        try: changed = users.open_state_root(root)
        finally: os.chmod = real
        self.assertEqual(order, ['file', 'old', '.'])
        self.assertEqual(changed, [os.path.join(root, 'file'), os.path.join(root, 'old'), root])
        self.assertEqual(self.modes(root), {'.': '0o751', 'old': '0o750', 'harness': '0o750', 'closed': '0o700', 'file': '0o640'})

    def test_a_symbolic_link_in_the_root_is_not_followed(self):
        root = self.root(); before = stat.S_IMODE(os.stat('/etc').st_mode)
        users.open_state_root(root)
        self.assertEqual(stat.S_IMODE(os.stat('/etc').st_mode), before)

    def test_a_root_that_other_users_pass_already_is_left_as_it_is_with_everything_in_it(self):
        for mode in (0o751, 0o755, 0o711):
            root = self.root(mode); before = self.modes(root)
            self.assertEqual(users.open_state_root(root), []); self.assertEqual(self.modes(root), before)
            shutil.rmtree(root)

    def test_no_root_changes_nothing(self):
        self.assertEqual(users.open_state_root(os.path.join(self.top, 'absent')), [])


class ThePackage(unittest.TestCase):
    """What the package ships for the state directory of every agent."""
    REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

    def lines(self, *p):
        with open(os.path.join(self.REPO, *p)) as f: return [l for l in f.read().splitlines() if l.strip() and not l.startswith('#')]

    def test_the_drop_in_for_every_agent_unit_sets_the_mode_of_the_state_directory_and_nothing_else(self):
        self.assertEqual(self.lines('units', 'agent-.service.d', '20-nobby-state-directory.conf'), ['[Service]', 'StateDirectoryMode=0750'])

    def test_it_is_installed_beside_the_drop_in_of_the_run_span(self):
        self.assertIn('units/agent-.service.d/20-nobby-state-directory.conf usr/lib/systemd/system/agent-.service.d/',
                      self.lines('packaging', 'debian', 'nobby-agents-harness.install'))

    def test_package_purge_removes_the_sysusers_files_the_harness_wrote_and_deletes_no_user(self):
        script = self.lines('packaging', 'debian', 'nobby-agents-harness.postrm')
        self.assertIn("        if [ -f \"$f\" ] && head -n 1 \"$f\" | grep -q '^# Written by nobby for the agent '; then rm -f \"$f\"; fi", script)
        self.assertTrue(users.text('_nobby-agent-mail', 'mail', '/x').startswith('# Written by nobby for the agent '))
        self.assertFalse([l for l in script if 'userdel' in l or 'deluser' in l or 'groupdel' in l])

    def test_a_fresh_install_creates_the_state_root_at_0751_and_never_changes_one_that_exists(self):
        script = self.lines('packaging', 'debian', 'nobby-agents-harness.postinst')
        self.assertIn('    [ -d /var/lib/nobby-agents ] || install -d -o nobby-agents -g nobby-agents -m 0751 /var/lib/nobby-agents', script)
        self.assertFalse([l for l in script if 'chmod' in l and l.rstrip().endswith('/var/lib/nobby-agents')])


class List(Base):
    def listed(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        return user_cli.main(list(argv), out, err), out.getvalue(), err.getvalue()

    def test_no_agent(self):
        self.assertEqual(self.listed('list'), (0, 'no agent is installed\n', ''))

    def test_list_and_check_use_the_user_systemd_reports_and_state_where_the_unit_file_names_another(self):
        self.unit('mail', 'User=_nobby-agent-mail', dropins=('[Service]\nUser=shared\n',)); self.unit('other', 'User=shared')
        dropin = os.path.join(self.units, 'agent-mail.service.d', '10-x.conf')
        shown = {n: {'Id': f'agent-{n}.service', 'LoadState': 'loaded', 'User': 'shared', 'Group': 'shared', 'DropInPaths': dropin if n == 'mail' else '', 'NeedDaemonReload': 'no'} for n in ('mail', 'other')}
        for name, value in (('_asks_systemd', lambda units: True), ('_shown', lambda names: shown)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, value)
        self.there.add('shared')
        real = users.resolve; self.addCleanup(setattr, users, 'resolve', real); users.resolve = lambda user: (1700, 1700, user)
        status, out, _ = self.listed('list')
        self.assertIn('mail other', out.splitlines()[1])                                  # one row: both run as shared
        self.assertIn('shared runs 2 agents.', out)
        self.assertIn(f'The agent "mail" runs as shared, and its unit file names _nobby-agent-mail: {dropin} sets it.', out)
        self.assertNotIn('systemd gave no answer', out)
        status, out, _ = self.listed('check')
        self.assertIn(f'note   the agent "mail" runs as shared, and its unit file names _nobby-agent-mail: {dropin} sets it. nobby user set refuses this agent while a drop-in sets its user', out)
        users._shown = lambda names: None                                                 # systemd does not answer: the files, and that is said
        status, out, _ = self.listed('list')
        self.assertIn('systemd gave no answer, so each user is the one the unit files name.', out); self.assertNotIn('its unit file names', out)

    def test_a_user_the_harness_created_whose_agent_was_removed_is_listed_with_no_agent(self):
        self.unit('mail', f'User={ME}')
        os.makedirs(self.sys)
        with open(users.record('_nobby-agent-gone'), 'w') as f: f.write(users.text('_nobby-agent-gone', 'gone', '/h'))
        self.there.add('_nobby-agent-gone')
        real = users.resolve; self.addCleanup(setattr, users, 'resolve', real)
        users.resolve = lambda user: (996, 996, user) if user == '_nobby-agent-gone' else real(user)
        status, out, err = self.listed('list')
        self.assertEqual((status, err), (0, ''))
        self.assertRegex(out, r'(?m)^_nobby-agent-gone +996 +the harness +-$')
        self.assertIn('_nobby-agent-gone: no agent runs as it. The harness never deletes a user, so that its UID is not given to\n'
                      'another user. A new agent of the same name gets the user again.\n', out)

    def test_with_no_agent_and_one_such_user_the_user_is_listed(self):
        os.makedirs(self.sys)
        with open(users.record('_nobby-agent-gone'), 'w') as f: f.write(users.text('_nobby-agent-gone', 'gone', '/h'))
        self.assertIn('_nobby-agent-gone', self.listed('list')[1])

    def test_one_line_for_each_user_with_who_created_it_and_its_agents(self):
        self.unit('mail', f'User={ME}'); self.unit('digest', 'User=_nobby-agent-digest'); self.unit('old-a', 'User=nobby-agents'); self.unit('old-b', 'User=nobby-agents')
        os.makedirs(self.sys)
        with open(users.record('_nobby-agent-digest'), 'w') as f: f.write(users.text('_nobby-agent-digest', 'digest', '/h'))
        self.there.update({'_nobby-agent-digest', 'nobby-agents'})
        real = users.resolve; self.addCleanup(setattr, users, 'resolve', real)
        users.resolve = lambda user: {'_nobby-agent-digest': (997, 997, '_nobby-agent-digest'), 'nobby-agents': (990, 990, 'nobby-agents')}.get(user) or real(user)
        status, out, err = self.listed('list')
        self.assertEqual((status, err), (0, ''))
        rows = [l.split(None, 1) for l in out.splitlines() if l]
        self.assertEqual(out.splitlines()[0].split(), ['USER', 'UID', 'CREATED', 'BY', 'AGENTS'])
        table = {l.split()[0]: l for l in out.splitlines()[1:4]}
        self.assertRegex(table['_nobby-agent-digest'], r'^_nobby-agent-digest +997 +the harness +digest$')
        self.assertRegex(table['nobby-agents'], r'^nobby-agents +990 +the package +old-a old-b$')
        self.assertRegex(table[ME], rf'^{ME} +{os.getuid()} +the owner +mail$')
        self.assertIn("\nnobby-agents runs 2 agents. The kernel does not separate them from each other: each can read the others' files and signal their processes.\n", out)
        self.assertEqual(out.count('The kernel does not separate'), 1)

    def test_a_user_a_unit_names_that_the_machine_does_not_have_and_a_unit_with_no_user(self):
        self.unit('gone', 'User=no-such-user-here'); self.unit('rootly')
        status, out, err = self.listed('list')
        self.assertEqual(status, 0)
        self.assertRegex(out, r'no-such-user-here +no such user +the owner +gone\n')
        self.assertRegex(out, r'root \(the unit names no user\) +0 +- +rootly\n')
        self.assertIn('There is no user no-such-user-here: the unit of gone cannot start.\n', out)

    def test_it_changes_nothing(self):
        self.unit('mail', 'User=_nobby-agent-mail')
        before = sorted(os.listdir(self.top)); self.listed('list')
        self.assertEqual((sorted(os.listdir(self.top)), self.asked()), (before, []))

    def test_any_other_command_line_is_the_usage_and_status_2(self):
        for argv in ((), ('list', 'x'), ('set',), ('set', 'a', 'b'), ('set', 'mail', '--fast'), ('set', 'Mail'), ('--all',)):
            status, out, err = self.listed(*argv)
            self.assertEqual((status, out), (2, ''), argv); self.assertIn('nobby user list', err)


if __name__ == '__main__': unittest.main()
