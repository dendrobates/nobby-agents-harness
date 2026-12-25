#!/usr/bin/env python3
"""Tests of nobby user set (nobby_harness/user_set.py) and of the users part of nobby check.

Every directory the command writes in is created here. systemctl, systemd-sysusers and
systemd-tmpfiles are scripts first on the path: each writes down what it was asked, and
systemctl answers ActiveState from a file a test writes. No owner or group is changed: the
functions that would are replaced by ones that write down the call. So these prove what the
command would ask of systemd and what it would give to whom, in which order. They do not prove
that systemd gives a state directory to a unit's new user: no systemd runs here.
Run: python3 tests/test_user_set.py
"""
import io, os, shutil, stat, sys, tempfile, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
TOP = tempfile.mkdtemp(prefix='nobby-user-set-test-')
for var, d in (('NOBBY_AGENTS_ETC', 'etc'), ('NOBBY_AGENTS_STATE', 'state'), ('NOBBY_HARNESS_APPROVALS', 'approvals'), ('NOBBY_HARNESS_SERVICES_RUN', 'run')):
    os.environ[var] = os.path.join(TOP, d)
sys.path.insert(0, REPO)
from nobby_harness import agent_cli, approval, idmap, paths, service_cli, unit_file, user_cli, user_set, users

ME, MINE = os.getuid(), os.getgid()


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TOP, ignore_errors=True)
        self.units, self.code, self.bin, self.sys, self.tmpfiles, self.states = (os.path.join(TOP, d) for d in ('units', 'code', 'bin', 'sysusers.d', 'tmpfiles.d', 'states'))
        for d in (self.units, self.code, self.bin, self.tmpfiles, self.states, paths.ETC, paths.STATE): os.makedirs(d)
        os.chmod(paths.STATE, 0o750)
        self.asked, self.made_users, self.applied = (os.path.join(TOP, f) for f in ('asked', 'sysusers.ran', 'tmpfiles.ran'))
        for module, name, value in ((user_set, 'UNITS', self.units), (users, 'UNITS', self.units), (user_set, 'CODE', self.code), (users, 'SYSUSERS', self.sys),
                                    (service_cli, 'TMPFILES', self.tmpfiles), (user_set, '_root', lambda: True)):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, value)
        path = os.environ['PATH']; os.environ['PATH'] = self.bin + os.pathsep + path; self.addCleanup(os.environ.__setitem__, 'PATH', path)
        # systemctl: what it is asked to do is written down and changes the unit's state file; what it is asked about is answered from it.
        self.script('systemctl', f'''S="{self.states}"
case "$1" in
  show) cat "$S/$2" 2>/dev/null || echo inactive; exit 0;;
  list-units) cat "$S/transient" 2>/dev/null; exit 0;;
esac
printf "%s\\n" "$*" >> "{self.asked}"
case "$1" in
  stop) [ -e "$S/stop-fails" ] || echo inactive > "$S/$2";;
  start) [ -e "$S/start-fails" ] && exit 1; echo active > "$S/$2";;
  daemon-reload) [ -e "$S/reload-fails" ] && exit 1;;
esac
exit 0
''')
        self.script('systemd-sysusers', f'printf "%s\\n" "$*" >> "{self.made_users}"\n')
        self.script('systemd-tmpfiles', f'printf "%s\\n" "$*" >> "{self.applied}"\n')
        # Users. nobby-agents has the uid and gid of whoever runs the tests, so that the files made
        # here are its; a user systemd-sysusers was asked for exists from then on.
        self.people = {'nobby-agents': (ME, MINE, 'nobby-agents'), 'svc-bot': (1601, 1888, 'bots')}
        def exists(user): return user in self.people or users.record(user) in self.lines(self.made_users)
        def resolve(user):
            if user in self.people: return self.people[user]
            if exists(user): return 4000, 4001, user
            raise users.Refused(f'there is no user "{user}" on this machine')
        for name, stand_in in (('exists', exists), ('resolve', resolve)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, stand_in)
        self.given = []                                      # (path, uid, gid), in the order of the calls
        for name in ('_chown', '_lchown'):
            self.addCleanup(setattr, user_set, name, getattr(user_set, name)); setattr(user_set, name, lambda path, uid, gid: self.given.append((path, uid, gid)))
        # The mount units of an agent adopted in place are written among the units made here; systemd
        # is not asked to start them. A path is owned by the user 'someone' (1500, group 1501) unless
        # a test says otherwise.
        self.owners, self.mounted, self.root = {}, [], idmap.ROOT
        self.differs, self.busy = None, set()        # what idmap.check() finds of a started mount; the mount points whose mount does not stop
        def fake(real):
            def stat_(path, *a, **k):
                st = real(path, *a, **k); uid, gid = self.owners.get(str(path), (1500, 1501))
                return type('Stat', (), {'st_uid': uid, 'st_gid': gid, 'st_mode': st.st_mode})()
            return stat_
        for module, name, stand_in in ((idmap, 'UNITS', self.units), (idmap, 'start', lambda names, points=(), *more: self.mounted.append(list(names))), (idmap, 'check', lambda *a: self.differs), (idmap, 'mounted', lambda point: point in self.busy),
                                       (idmap, '_systemctl', lambda *argv, **more: (True, '')), (idmap, '_stat', fake(idmap._stat)), (idmap, '_lstat', fake(idmap._lstat)),
                                       (user_set, '_home_of', lambda uid: '/home/someone' if uid == 1500 else None),
                                       (user_set, '_name', lambda uid: {1500: 'someone'}.get(uid, str(uid))), (user_set, '_group', lambda gid: {1501: 'somegroup'}.get(gid, str(gid)))):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, stand_in)
        self.people['someone'] = (1500, 1501, 'somegroup')
        self.agent('mail')

    def script(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, 'w') as f: f.write('#!/bin/sh\n' + body)
        os.chmod(path, 0o755)

    def lines(self, path):
        try:
            with open(path) as f: return f.read().splitlines()
        except FileNotFoundError: return []

    def agent(self, name, grants=None, stays=False, state=True, user='nobby-agents'):
        """The unit nobby new writes, as release 0.8.3 wrote it: User=nobby-agents."""
        with open(os.path.join(self.units, f'agent-{name}.service'), 'w') as f:
            f.write(agent_cli.unit_text(name, '/usr/bin/true', None, grants=grants, user=user, group=user, stays=stays, state=state))
        os.makedirs(paths.etc(name), exist_ok=True)

    def unit(self, name='mail'):
        with open(os.path.join(self.units, f'agent-{name}.service')) as f: return f.read()

    def state(self, what, value):
        with open(os.path.join(self.states, what), 'w') as f: f.write(value + '\n')

    def set(self, *argv, typed=''):
        out, err = io.StringIO(), io.StringIO()
        return user_cli.main(['set', *argv], out, err, io.StringIO(typed)), out.getvalue(), err.getvalue()


class Refusals(Base):
    def nothing(self, before):
        self.assertEqual((self.unit(), self.lines(self.asked), self.lines(self.made_users), self.given), (before, [], [], []))

    def test_with_a_reload_pending_systemd_is_reloaded_before_the_user_is_read_and_a_failed_reload_is_refused(self):
        # The user systemd reported was the one of the earlier files: the directories would be taken from a user the agent
        # no longer runs as after the reload this command makes (the review of 0.8.6 at 082294b).
        self.agent('mail'); before = self.unit()
        shown = {'mail': {'Id': 'agent-mail.service', 'LoadState': 'loaded', 'User': 'old-user', 'Group': 'old-user', 'DropInPaths': '', 'NeedDaemonReload': 'yes'}}
        for name, value in (('_asks_systemd', lambda units: True), ('_shown', lambda names: shown), ('_reload', lambda: False)):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, value)
        status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1)
        self.assertIn('systemctl daemon-reload failed', err); self.assertIn('Nothing was changed.', err)
        self.nothing(before)
        def reload(): shown['mail'].update(User='nobby-agents', Group='nobby-agents', NeedDaemonReload='no'); return True
        users._reload = reload
        status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 0, err); self.assertIn('nobby-agents', out)          # it acted for the user systemd reports after the reload

    def test_a_drop_in_that_sets_the_user_or_group_is_refused_because_the_unit_file_would_not_decide(self):
        # Through release 0.8.5 the unit file was changed and the agent's files given to the new user, while systemd went on running it as the drop-in's (issue 95).
        self.agent('mail'); before = self.unit()
        d = os.path.join(self.units, 'agent-mail.service.d'); os.makedirs(d)
        for n, (name, text) in enumerate((('10-user.conf', '[Service]\nUser=someone\n'), ('20-group.conf', '[Service]\nGroup=staff\n'))):
            with open(os.path.join(d, name), 'w') as f: f.write(text)
            status, out, err = self.set('mail', '--yes')
            self.assertEqual(status, 1)
            self.assertIn(f'{os.path.join(d, name)} sets User= or Group= for the agent "mail"', err); self.assertIn('Nothing was changed.', err)
            self.nothing(before)
            os.remove(os.path.join(d, name))
        with open(os.path.join(d, '30-other.conf'), 'w') as f: f.write('[Service]\nMemoryMax=1G\n')
        self.assertEqual(self.set('mail', '--yes')[0], 0)                                 # a drop-in that sets neither is no reason to refuse

    def test_no_such_agent(self):
        status, out, err = self.set('gone', '--yes')
        self.assertEqual(status, 1); self.assertIn('there is no agent "gone"', err)

    def test_a_unit_the_harness_did_not_write_gets_the_lines_to_set_and_is_not_changed(self):
        with open(os.path.join(self.units, 'agent-mail.service'), 'w') as f: f.write('[Service]\nUser=nobby-agents\nExecStart=/usr/bin/true\nStateDirectory=nobby-agents/mail\n')
        before = self.unit(); status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('does not have the form the harness writes', err); self.assertIn('    User=_nobby-agent-mail\n', err)
        self.nothing(before)

    def test_a_drop_in_that_sets_the_user_is_named(self):
        d = os.path.join(self.units, 'agent-mail.service.d'); os.makedirs(d)
        with open(os.path.join(d, '50-user.conf'), 'w') as f: f.write('[Service]\nUser=svc-bot\n')
        before = self.unit(); status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn(f'{d}/50-user.conf sets User=', err); self.nothing(before)

    def test_without_root(self):
        user_set._root = lambda: False; before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('Run it as root.', err); self.nothing(before)

    def test_while_a_command_of_nobby_run_is_running(self):
        self.state('transient', 'agent-mail.cmd-0123456789abcdef.service loaded active running x'); before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('agent-mail.cmd-0123456789abcdef.service is running', err); self.nothing(before)

    def test_a_name_too_long_for_the_default_user_and_a_user_this_machine_does_not_have(self):
        long = 'a' * 19; self.agent(long)
        status, out, err = self.set(long, '--yes')
        self.assertEqual(status, 1); self.assertIn('32 characters, and systemd-sysusers accepts 31', err); self.assertIn('Nothing was changed.', err)
        status, out, err = self.set('mail', '--user', 'nobody-here', '--yes')
        self.assertEqual(status, 1); self.assertIn('there is no user "nobody-here" on this machine. Nothing was changed.', err)
        self.assertEqual((self.lines(self.asked), self.lines(self.made_users)), ([], []))

    def test_a_long_name_is_accepted_with_a_user_that_exists(self):
        long = 'a' * 19; self.agent(long)
        self.assertEqual(self.set(long, '--user', 'svc-bot', '--yes')[0], 0)
        self.assertIn('User=svc-bot\nGroup=bots\n', self.unit(long))

    def test_without_a_yes_nothing_is_changed_and_no_user_is_created(self):
        before = self.unit()
        for typed in ('', 'n\n'):
            status, out, err = self.set('mail', typed=typed)
            self.assertEqual((status, err), (1, '')); self.assertIn('Change it? [y/N]: ', out); self.assertIn('Nothing was changed.', out)
            self.nothing(before)


class Change(Base):
    def test_the_unit_gets_the_user_nobby_new_gives_and_systemd_reloads(self):
        status, out, err = self.set('mail', '--yes')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('User=_nobby-agent-mail\nGroup=_nobby-agent-mail\n', self.unit())
        self.assertEqual(self.lines(self.made_users), [os.path.join(self.sys, '_nobby-agent-mail.conf')])
        self.assertEqual(self.lines(self.asked), ['daemon-reload'])
        self.assertIn('This changes the Unix user of the agent "mail" from nobby-agents to _nobby-agent-mail:', out)
        self.assertIn('The agent "mail" runs as _nobby-agent-mail.\n', out)
        self.assertIn(f'agent-mail.service was not running. systemd gives {paths.state("mail")} to _nobby-agent-mail when it next starts.\n', out)
        self.assertIn('To set the earlier user again:  sudo nobby user set mail --user nobby-agents\n', out)

    def test_nothing_else_in_the_unit_changes(self):
        before = self.unit(); self.set('mail', '--yes')
        self.assertEqual(self.unit(), before.replace('User=nobby-agents', 'User=_nobby-agent-mail').replace('Group=nobby-agents', 'Group=_nobby-agent-mail'))

    def test_its_settings_become_roots_and_the_new_groups_at_0750(self):
        os.chmod(paths.etc('mail'), 0o755); self.set('mail', '--yes')
        self.assertEqual((self.given, stat.S_IMODE(os.stat(paths.etc('mail')).st_mode)), ([(paths.etc('mail'), 0, 4001)], 0o750))

    def test_the_state_root_is_opened_and_the_state_directory_is_left_to_systemd(self):
        mine = paths.state('mail'); os.makedirs(mine, 0o755); os.chmod(mine, 0o755)
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((stat.S_IMODE(os.stat(paths.STATE).st_mode), stat.S_IMODE(os.stat(mine).st_mode)), (0o751, 0o750))
        self.assertNotIn(mine, [path for path, _, _ in self.given])
        self.assertIn(f'{paths.STATE} is now mode 0751', out); self.assertIn(f'  {mine}/    not changed now: systemd gives it to _nobby-agent-mail when the unit next starts\n', out)

    def test_a_daemon_agent_and_its_timer_are_stopped_first_and_started_last(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'active'); self.state('agent-mail.timer', 'active')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual(status, 0)
        self.assertEqual(self.lines(self.asked), ['stop agent-mail.timer', 'stop agent-mail.service', 'daemon-reload', 'start agent-mail.service', 'start agent-mail.timer'])
        self.assertIn('agent-mail.service was restarted.\n', out)

    def test_a_run_in_progress_of_a_scheduled_agent_is_stopped_and_not_restarted_(self):
        self.state('agent-mail.service', 'activating')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.lines(self.asked)), (0, ['stop agent-mail.service', 'daemon-reload']))
        self.assertIn('its run in progress is stopped and is not restarted', out)

    def test_a_daemon_agent_that_is_starting_is_restarted_and_that_it_is_a_daemon_is_what_systemd_has_loaded(self):
        import systemd_mock
        systemd_mock.install(self, self.units)
        self.agent('mail', stays=True); self.state('agent-mail.service', 'activating')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.lines(self.asked)), (0, ['stop agent-mail.service', 'daemon-reload', 'start agent-mail.service']))
        self.assertIn('  agent-mail.service    stopped, then started\n', out)

    def test_the_text_of_the_unit_file_is_not_what_makes_an_agent_a_daemon(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'activating')           # systemd gives no answer in this test
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.lines(self.asked)), (0, ['stop agent-mail.service', 'daemon-reload']))
        self.assertIn('its run in progress is stopped and is not restarted', out)

    def test_an_agent_that_is_reloading_is_stopped_first_started_last_and_reported_as_restarted(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'reloading')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.lines(self.asked)), (0, ['stop agent-mail.service', 'daemon-reload', 'start agent-mail.service']))
        self.assertIn('  agent-mail.service    stopped, then started\n', out); self.assertIn('agent-mail.service was restarted.\n', out)
        self.assertNotIn('was not running', out)

    def test_a_copy_changes_group_where_the_old_group_has_it(self):
        copy = os.path.join(self.code, 'mail'); os.makedirs(os.path.join(copy, 'lib'))
        for f in ('run.py', 'lib/x.py'): open(os.path.join(copy, f), 'w').close()
        self.set('mail', '--yes')
        self.assertEqual(sorted(p for p, uid, gid in self.given if (uid, gid) == (-1, 4001)), sorted([copy, os.path.join(copy, 'lib'), os.path.join(copy, 'run.py'), os.path.join(copy, 'lib', 'x.py')]))

    def test_the_approval_requests_and_what_the_agent_filed_change_owner(self):
        req = approval.directory('mail', 'requests'); os.makedirs(req); open(os.path.join(req, 'one'), 'w').close()
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual(sorted(p for p, uid, gid in self.given if (uid, gid) == (4000, -1)), [req, os.path.join(req, 'one')])
        self.assertIn(f'  {req}/    owned by _nobby-agent-mail\n', out)

    def test_a_shared_service_with_the_line_of_0_8_3_gets_the_current_line(self):
        run = paths.service('run', 'ledger', 'mail')
        self.agent('mail', grants=[('--rw', paths.state('mail')), ('--ro-try', run)])
        line = service_cli.tmpfile('ledger')
        with open(line, 'w') as f: f.write(f'# earlier\nd {paths.service("run", "ledger")} 2750 nobby-svc-ledger nobby-callers -\n')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual(status, 0)
        with open(line) as f: self.assertEqual(f.read(), service_cli._tmpfile_text('ledger'))
        self.assertEqual(self.lines(self.applied), [f'--create {line}'])
        self.assertIn('The socket directory of the shared service ledger is open to every user now', out)

    def test_that_line_is_left_when_the_user_set_is_nobby_agents_and_when_it_is_current(self):
        run = paths.service('run', 'ledger', 'mail')
        self.agent('mail', grants=[('--rw', paths.state('mail')), ('--ro-try', run)], user='svc-bot')
        line = service_cli.tmpfile('ledger'); earlier = f'd {paths.service("run", "ledger")} 2750 nobby-svc-ledger nobby-callers -\n'
        with open(line, 'w') as f: f.write(earlier)
        self.assertEqual(self.set('mail', '--user', 'nobby-agents', '--yes')[0], 0)
        with open(line) as f: self.assertEqual(f.read(), earlier)
        with open(line, 'w') as f: f.write(service_cli._tmpfile_text('ledger'))
        self.assertEqual(self.set('mail', '--yes')[0], 0)
        self.assertEqual(self.lines(self.applied), [])

    def test_a_path_granted_with_rw_outside_the_state_directory_is_listed_with_its_owner_and_not_changed(self):
        data, logs = os.path.join(TOP, 'data'), paths.state('harness'); os.makedirs(data); os.makedirs(logs)
        self.agent('mail', grants=[('--rw', paths.state('mail')), ('--rw', data), ('--rw', logs), ('--rw', '/nowhere/x')])
        status, out, _ = self.set('mail', '--yes')
        self.assertIn('It does not change these, which the unit grants with --rw:\n', out)
        for line in (f'  {data}    owned by ', f'  {logs}    owned by ', '  /nowhere/x    not there\n', 'holds the usage logs of claude_call.py and local_call.py'): self.assertIn(line, out)
        self.assertEqual([p for p, _, _ in self.given if p.startswith(data) or p.startswith(logs)], [])

    def test_the_other_agents_of_the_user_are_named_before_the_question(self):
        self.agent('other', user='svc-bot')
        status, out, _ = self.set('mail', '--user', 'svc-bot', typed='n\n')
        self.assertIn('The user svc-bot also runs: other. The kernel does not separate agents of one user\n', out.split('Change it?')[0])

    def test_user_nobby_agents_sets_the_user_of_0_8_3_again_and_leaves_the_state_root(self):
        self.set('mail', '--yes'); os.chmod(paths.STATE, 0o750); self.given.clear()
        status, out, _ = self.set('mail', '--user=nobby-agents', '--yes')
        self.assertEqual(status, 0); self.assertIn('User=nobby-agents\nGroup=nobby-agents\n', self.unit())
        self.assertEqual(stat.S_IMODE(os.stat(paths.STATE).st_mode), 0o750)
        self.assertIn('No agent runs as _nobby-agent-mail any more. The harness leaves the user (nobby user list).\n', out)

    def test_set_again_for_the_user_it_has_changes_no_unit_and_sets_the_owners_again(self):
        self.set('mail', '--yes'); before = self.unit(); self.given.clear()
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.unit()), (0, before)); self.assertIn('runs as _nobby-agent-mail already', out)
        self.assertEqual(self.given, [(paths.etc('mail'), 0, 4001)])


class InPlace(Base):
    """An agent adopted in place by release 0.8.3: it runs as the owner of its directories, and
    its unit has no StateDirectory=."""
    def setUp(self):
        super().setUp()
        self.proj, self.data = os.path.join(TOP, 'proj'), os.path.join(TOP, 'proj-data')
        for d in (self.proj, self.data): os.makedirs(d); os.chmod(d, 0o700)
        self.place()

    def place(self, user='someone', stays=False, more=()):
        with open(os.path.join(self.units, 'agent-mail.service'), 'w') as f:
            f.write(agent_cli.unit_text('mail', '/usr/bin/true', None, grants=[('--ro', paths.etc('mail')), ('--ro', self.proj), ('--rw', self.data), *more],
                                        user=user, group='somegroup', state=False, workdir=self.proj, stays=stays))

    def mount(self, n): return self.lines(os.path.join(self.units, idmap.unit('mail', n)))

    def test_a_granted_path_with_a_colon_that_the_new_user_needs_a_mount_for_is_refused_before_the_prompt_and_nothing_is_stopped(self):
        # Through release 0.8.6 idmap.write() refused the path after the prompt was answered and the agent was stopped.
        timed = os.path.join(TOP, 'with:colon'); os.makedirs(timed); os.chmod(timed, 0o700)
        self.place(more=[('--rw', timed)]); before = self.unit()
        status, out, err = self.set('mail', typed='y\n')
        self.assertEqual((status, out, self.unit(), self.mounted, idmap.of('mail'), self.lines(self.asked)), (1, '', before, [], [], []))
        self.assertIn(f'{timed} has a colon (:) in its name and needs an ID-mapped mount, and nobby does not write such a path into a mount unit. Nothing was changed.', err)

    def test_it_gets_a_user_of_its_own_and_a_mount_unit_for_each_directory_and_the_units_lines(self):
        before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual((status, err), (0, ''))
        u = self.unit(); one, two = f'{self.root}/mail/1', f'{self.root}/mail/2'
        self.assertIn('User=_nobby-agent-mail\nGroup=_nobby-agent-mail\n', u)
        self.assertIn(f'Description=Agent: mail\n{unit_file.MAPPED_UNIT[0]}\n{unit_file.MAPPED_UNIT[1]}\nRequiresMountsFor={one} {two}\n', u)
        self.assertIn(f'{unit_file.MAPPED_SERVICE[1]}\nBindPaths={one}:{self.proj} {two}:{self.data}\nEnvironment=HOME=/home/someone\n', u)
        self.assertIn(f'What={self.proj}', self.mount(1)); self.assertIn('Options=bind,nosuid,nodev,X-mount.idmap=u:1500:4000:1 g:1501:4001:1', self.mount(1))
        self.assertIn(f'What={self.data}', self.mount(2))
        self.assertEqual(self.mounted, [[idmap.unit('mail', 1), idmap.unit('mail', 2)]])
        self.assertIn(f'u _nobby-agent-mail - "Agent mail" /home/someone /usr/sbin/nologin', self.lines(os.path.join(self.sys, '_nobby-agent-mail.conf')))
        self.assertIn('These stay where they are, with their owner, and are mounted for the agent with that owner mapped to _nobby-agent-mail:\n', out)
        self.assertIn(f'  {self.proj}    owned by someone, group somegroup\n', out)
        self.assertIn(f'2 mount units under {self.units} map {self.proj}, {self.data} to _nobby-agent-mail. On disk no owner changed.\n', out)
        self.assertNotIn('systemd gives', out); self.assertNotIn(paths.state('mail'), out)
        self.assertEqual(stat.S_IMODE(os.stat(paths.STATE).st_mode), 0o750)          # the state root is not its concern
        # Every other line of the unit is as it was.
        kept = [l for l in u.split('\n') if l not in unit_file.MAPPED_UNIT + unit_file.MAPPED_SERVICE and not l.startswith(('RequiresMountsFor=', 'BindPaths=', 'Environment=HOME='))]
        self.assertEqual(kept, before.replace('User=someone', 'User=_nobby-agent-mail').replace('Group=somegroup', 'Group=_nobby-agent-mail').split('\n'))

    def test_the_owner_as_the_user_takes_the_mounts_and_the_units_lines_out_again(self):
        before = self.unit(); self.set('mail', '--yes'); self.mounted.clear()
        status, out, err = self.set('mail', '--user', 'someone', '--yes')
        self.assertEqual((status, err, self.unit()), (0, '', before))
        self.assertEqual(([n for n in os.listdir(self.units) if n.endswith('.mount')], self.mounted), ([], []))
        self.assertIn('Its directories need no mount: someone can use each path the unit grants.\n', out)
        self.assertIn('Its 2 mount units were removed: someone owns its directories.\n', out)

    def test_entries_with_another_owner_or_group_are_counted_before_the_question(self):
        other = os.path.join(self.proj, 'x'); open(other, 'w').close(); self.owners[other] = (1500, 27); before = self.unit()
        status, out, _ = self.set('mail', typed='n\n')
        self.assertEqual((status, self.unit()), (1, before))
        self.assertIn('    1 entry there has another owner or group. The agent cannot change it, and it reads one that another user owns only where every user can:\n'
                      f'      {other}\n', out.split('Change it?')[0])
        self.assertEqual(([n for n in os.listdir(self.units) if n.endswith('.mount')], self.lines(self.made_users)), ([], []))

    def test_when_a_mount_cannot_be_made_the_unit_is_as_it_was_and_what_ran_is_restarted(self):
        self.place(stays=True); self.state('agent-mail.service', 'active'); before = self.unit()
        idmap.start = lambda names, points=(), *more: (names[0], 'the mount was made without the ID mapping: the filesystem of its source does not support one')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.unit(), self.given), (1, before, []))
        self.assertEqual([n for n in os.listdir(self.units) if n.endswith('.mount')], [])
        self.assertIn('It was not changed: the ID-mapped mount', out); self.assertIn('What was running was restarted.', out)
        self.assertEqual(self.lines(self.asked), ['stop agent-mail.service', 'start agent-mail.service'])   # the reload once the mount units are gone is idmap.restore()'s

    def test_a_later_failure_puts_back_the_unit_and_the_mount_units_it_had(self):
        self.set('mail', '--yes'); before = self.unit(); had = {n: self.lines(os.path.join(self.units, n)) for n in os.listdir(self.units) if n.endswith('.mount')}
        self.people['svc-bot'] = (1601, 1888, 'bots'); self.state('reload-fails', 'x')
        status, out, _ = self.set('mail', '--user', 'svc-bot', '--yes')
        self.assertEqual((status, self.unit()), (1, before))
        self.assertEqual({n: self.lines(os.path.join(self.units, n)) for n in os.listdir(self.units) if n.endswith('.mount')}, had)

    def test_a_later_failure_restarts_what_ran_only_when_the_mount_units_are_as_they_were(self):
        self.set('mail', '--yes'); self.state('agent-mail.service', 'active')
        self.people['svc-bot'] = (1601, 1888, 'bots'); self.state('reload-fails', 'x')
        status, out, _ = self.set('mail', '--user', 'svc-bot', '--yes')
        self.assertEqual(status, 1); self.assertIn('are as they were. What was running was restarted.', out)
        self.assertEqual(self.lines(self.asked)[-1], 'start agent-mail.service')
        self.differs = 'what is mounted there is not it'; open(self.asked, 'w').close()
        status, out, _ = self.set('mail', '--user', 'svc-bot', '--yes')
        name = idmap.unit('mail', 1)
        self.assertEqual(status, 1); self.assertNotIn('are as they were', out); self.assertNotIn('was restarted', out)
        self.assertIn(f'Not restored:\n  {name}: what is mounted there is not it\n', out); self.assertIn('The agent is left stopped, and its timer with it', out)
        self.assertNotIn('start agent-mail.service', self.lines(self.asked))

    def test_a_mount_that_does_not_stop_changes_nothing(self):
        self.set('mail', '--yes'); before = self.unit(); self.state('agent-mail.service', 'active')
        had = {n: self.lines(os.path.join(self.units, n)) for n in os.listdir(self.units) if n.endswith('.mount')}
        self.people['svc-bot'] = (1601, 1888, 'bots'); self.busy = {idmap.where('mail', 1)}; self.mounted.clear()
        status, out, _ = self.set('mail', '--user', 'svc-bot', '--yes')
        self.assertEqual((status, self.unit(), self.mounted), (1, before, []))
        self.assertEqual({n: self.lines(os.path.join(self.units, n)) for n in os.listdir(self.units) if n.endswith('.mount')}, had)
        self.assertIn(f'It was not changed: {idmap.unit("mail", 1)} could not be stopped, and its mount is still there.', out)
        self.assertIn('The unit and its mount units are as they were. What was running was restarted.', out)

    def test_another_user_gets_mount_units_that_map_to_it(self):
        self.set('mail', '--yes'); self.people['svc-bot'] = (1601, 1888, 'bots')
        self.assertEqual(self.set('mail', '--user', 'svc-bot', '--yes')[0], 0)
        self.assertIn('Options=bind,nosuid,nodev,X-mount.idmap=u:1500:1601:1 g:1501:1888:1', self.mount(1))
        u = self.unit()
        self.assertEqual((u.count('RequiresMountsFor='), u.count('BindPaths='), u.count(unit_file.MAPPED_SERVICE[0])), (1, 1, 1))

    def test_a_path_root_owns_that_the_agent_writes_is_refused_before_anything_is_changed(self):
        self.owners[self.data] = (0, 0); before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual((status, self.unit(), self.lines(self.asked), self.lines(self.made_users)), (1, before, [], []))
        self.assertIn('is owned by root, and the agent may write it (--rw)', err); self.assertIn('Nothing was changed.', err)

    def test_home_is_set_when_the_last_path_granted_with_rw_is_not_there(self):
        gone = os.path.join(TOP, 'gone')
        self.place(more=[('--rw', gone)])
        status, out, err = self.set('mail', '--yes')
        self.assertEqual((status, err), (0, '')); self.assertIn(f'  {gone}    not there\n', out)
        self.assertIn('Environment=HOME=/home/someone\n', self.unit())

    def test_home_is_not_set_when_the_new_user_owns_the_code_directory_and_another_path_is_listed(self):
        kept = os.path.join(TOP, 'kept'); os.makedirs(kept)
        self.owners[self.proj] = self.owners[kept] = (1601, 1888)            # svc-bot, group bots
        user_set._home_of = lambda uid: {1500: '/home/someone', 1601: '/home/svc-bot'}.get(uid)
        self.place(more=[('--rw', kept)])
        status, out, err = self.set('mail', '--user', 'svc-bot', '--yes')
        self.assertEqual((status, err), (0, ''))
        self.assertIn(f'It does not change these, which the unit grants with --rw:\n  {kept}    owned by ', out)
        self.assertIn(f'What={self.data}', self.mount(1))                    # one path is still mounted, so the unit has the lines of a mapped agent
        self.assertNotIn('Environment=HOME=', self.unit())


class Packaged(Base):
    """docs/design/unit-location.md, decision 1: the unit of a packaged agent is changed as a copy in the directory nobby
    writes in. The package's file is in a second directory here. That systemd then uses the copy is not tested here."""
    def setUp(self):
        super().setUp()
        self.lib = os.path.join(TOP, 'lib'); os.makedirs(self.lib)
        self.dirs = (self.units, os.path.join(TOP, 'run-units'), self.lib)
        for module, name in ((user_set, 'UNITS'), (users, 'UNITS')):
            self.addCleanup(setattr, module, name, getattr(module, name)); setattr(module, name, self.dirs)
        self.agent('pk')
        self.package, self.copy = os.path.join(self.lib, 'agent-pk.service'), os.path.join(self.units, 'agent-pk.service')
        os.rename(self.copy, self.package)
        with open(self.package) as f: self.was = f.read()
        self.said = (f"This agent's unit is {self.package}. nobby changes no file there.\nIt copies the unit to {self.copy} and changes the copy. systemd then uses the copy,\n"
                     "and a change to that file no longer changes this agent's unit.\n")

    def text(self, path):
        with open(path) as f: return f.read()

    def test_the_user_is_set_in_a_copy_and_the_packages_file_is_as_it_was(self):
        status, out, err = self.set('pk', typed='y\n')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.text(self.package), self.was)
        self.assertEqual(self.text(self.copy), self.was.replace('User=nobby-agents', 'User=_nobby-agent-pk').replace('Group=nobby-agents', 'Group=_nobby-agent-pk'))
        self.assertIn(f'  {self.copy}    User= and Group=, in a copy of {self.package}\n', out)
        self.assertLess(out.index(self.said), out.index('Change it? [y/N]: '), 'both files are named before the question')
        self.assertNotIn('The copy is made only when', out)
        self.assertIn(f'{self.copy} is a copy of {self.package} with the change, and systemd uses it now (nobby show pk).', out)
        self.assertEqual(sorted(f for f in os.listdir(self.units) if f.startswith('agent-pk')), ['agent-pk.service'])

    def test_an_answer_that_is_not_yes_writes_nothing(self):
        status, out, _ = self.set('pk', typed='n\n')
        self.assertEqual(status, 1); self.assertIn(self.said, out)
        self.assertFalse(os.path.exists(self.copy)); self.assertEqual(self.text(self.package), self.was)
        self.assertEqual((self.lines(self.asked), self.lines(self.made_users), self.given), ([], [], []))

    def test_when_the_reload_fails_the_copy_is_deleted_and_the_owners_are_put_back(self):
        self.state('reload-fails', 'x')
        status, out, _ = self.set('pk', '--yes')
        self.assertEqual(status, 1)
        self.assertIn('It was not changed: systemctl daemon-reload failed.', out)
        self.assertFalse(os.path.exists(self.copy)); self.assertEqual(self.text(self.package), self.was)
        self.assertIsNotNone(unit_file.packaged('pk', self.dirs))

    def test_an_agent_in_place_gets_the_mount_for_its_code_directory_which_is_read_from_the_packages_file(self):
        code = os.path.join(TOP, 'pk-code'); os.makedirs(code); os.chmod(code, 0o700)
        with open(self.package, 'w') as f:
            f.write(agent_cli.unit_text('pk', '/usr/bin/true', None, grants=[('--ro', paths.etc('pk'))], user='someone', group='somegroup', state=False, workdir=code))
        was = self.text(self.package)
        status, out, err = self.set('pk', '--yes')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.text(self.package), was)
        self.assertEqual(len(idmap.of('pk')), 1, 'one mount unit, for the code directory')
        copy = self.text(self.copy)
        for line in ('User=_nobby-agent-pk', f'WorkingDirectory={code}', 'Environment=HOME=/home/someone', 'BindPaths='): self.assertIn(line, copy)
        self.assertIn(f'{self.copy} is a copy of {self.package} with the change, and systemd uses it now (nobby show pk).', out)

    def test_with_the_same_user_no_line_changes_and_no_copy_is_made(self):
        status, out, _ = self.set('pk', '--user', 'nobby-agents', '--yes')
        self.assertEqual(status, 0)
        self.assertIn(self.said + 'The copy is made only when a line of the unit changes.\n', out)
        self.assertIn(f'No line of the unit changed, so no copy was made: systemd uses {self.package}.', out)
        self.assertFalse(os.path.exists(self.copy)); self.assertEqual(self.text(self.package), self.was)


class Failures(Base):
    def test_when_it_cannot_be_stopped_nothing_is_changed(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'active'); self.state('stop-fails', 'x'); before = self.unit()
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.unit(), self.given), (1, before, []))
        self.assertIn('agent-mail.service could not be stopped: systemd reports it as active. Nothing was changed.', out)

    def test_when_systemd_does_not_reload_everything_is_put_back_and_what_ran_is_started(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'active'); self.state('reload-fails', 'x'); before = self.unit()
        req = approval.directory('mail', 'requests'); os.makedirs(req)
        was = os.stat(paths.etc('mail'))
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.unit()), (1, before))
        self.assertEqual(self.given, [(paths.etc('mail'), 0, 4001), (req, 4000, -1), (req, ME, -1), (paths.etc('mail'), was.st_uid, was.st_gid)])
        self.assertEqual(stat.S_IMODE(os.stat(paths.etc('mail')).st_mode), stat.S_IMODE(was.st_mode))
        self.assertEqual(self.lines(self.asked)[-1], 'start agent-mail.service')
        self.assertIn('It was not changed: systemctl daemon-reload failed.', out); self.assertIn('What was running was restarted.', out)

    def test_when_systemd_does_not_reload_an_agent_that_was_reloading_is_restarted(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'reloading'); self.state('reload-fails', 'x'); before = self.unit()
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual((status, self.unit(), self.lines(self.asked)[-1]), (1, before, 'start agent-mail.service'))
        self.assertIn('What was running was restarted.', out)

    def test_when_it_does_not_start_as_the_new_user_the_unit_stays_and_the_way_back_is_printed(self):
        self.agent('mail', stays=True); self.state('agent-mail.service', 'active'); self.state('start-fails', 'x')
        status, out, _ = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('User=_nobby-agent-mail\n', self.unit())
        self.assertIn('It could not be started as _nobby-agent-mail.', out); self.assertIn('To set the earlier user again:  sudo nobby user set mail --user nobby-agents\n', out)

    def test_when_the_user_cannot_be_created_nothing_is_stopped_or_changed(self):
        self.script('systemd-sysusers', 'echo "no space left" >&2; exit 1\n'); self.state('agent-mail.service', 'active'); before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual((status, self.unit(), self.lines(self.asked), self.given), (1, before, [], []))
        self.assertIn('could not be created: systemd-sysusers: no space left. Nothing was changed.', err)


class Check(Base):
    def checked(self):
        out = io.StringIO()
        return user_cli.main(['check'], out, io.StringIO()), out.getvalue()

    def test_one_agent_for_each_user_is_ok(self):
        status, out = self.checked()
        self.assertEqual(status, 0); self.assertIn('ok     1 agent(s), 1 user(s)', out); self.assertNotIn('note', out)

    def test_several_agents_in_one_user_is_a_note_and_not_wrong(self):
        self.agent('other')
        status, out = self.checked()
        self.assertEqual(status, 0)
        self.assertIn('note   nobby-agents runs 2 agents (mail, other). The kernel does not separate them from each other. '
                      'To give one a user of its own: sudo nobby user set AGENT\n', out)
        self.assertNotIn('WRONG', out); self.assertIn('nothing wrong found', out)

    def test_a_user_this_machine_does_not_have_and_a_unit_with_no_user_are_wrong(self):
        self.agent('other', user='gone')
        with open(os.path.join(self.units, 'agent-bare.service'), 'w') as f: f.write('[Service]\nExecStart=/usr/bin/true\n')
        status, out = self.checked()
        self.assertEqual(status, 1); self.assertIn('WRONG  there is no user gone: the unit of other cannot start', out)
        self.assertIn('WRONG  the unit of bare names no user, so systemd runs it as root', out); self.assertIn('2 thing(s) wrong', out)

    def test_a_state_directory_other_users_can_enter_is_wrong_once_the_state_root_lets_them_pass(self):
        mine = paths.state('mail'); os.makedirs(mine); os.chmod(mine, 0o755)
        self.assertEqual(self.checked()[0], 0)                       # the root is 0750, as release 0.8.3 left it
        os.chmod(paths.STATE, 0o751)
        status, out = self.checked()
        self.assertEqual(status, 1); self.assertIn(f'WRONG  {mine} is mode 0755: every user of this machine can enter it.', out)

    def test_no_agent(self):
        os.unlink(os.path.join(self.units, 'agent-mail.service'))
        self.assertEqual(self.checked(), (0, 'ok     no agent is installed\nnothing wrong found\n'))


if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
