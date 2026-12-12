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
from nobby_harness import agent_cli, approval, paths, service_cli, unit_file, user_cli, user_set, users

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

    def test_no_such_agent(self):
        status, out, err = self.set('gone', '--yes')
        self.assertEqual(status, 1); self.assertIn('there is no agent "gone"', err)

    def test_a_unit_the_harness_did_not_write_gets_the_lines_to_set_and_is_not_changed(self):
        with open(os.path.join(self.units, 'agent-mail.service'), 'w') as f: f.write('[Service]\nUser=nobby-agents\nExecStart=/usr/bin/true\nStateDirectory=nobby-agents/mail\n')
        before = self.unit(); status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('does not have the form the harness writes', err); self.assertIn('    User=_nobby-agent-mail\n', err)
        self.nothing(before)

    def test_an_agent_adopted_in_place_is_not_changed(self):
        self.agent('mail', state=False, user='svc-bot'); before = self.unit()
        status, out, err = self.set('mail', '--yes')
        self.assertEqual(status, 1); self.assertIn('was adopted in place: it runs as svc-bot', err); self.nothing(before)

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

    def test_a_long_running_agent_and_its_timer_are_stopped_first_and_started_last(self):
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

    def test_the_command_is_named_only_where_one_of_the_agents_has_a_state_directory(self):
        self.agent('mail', state=False, user='svc-bot'); self.agent('other', state=False, user='svc-bot')
        status, out = self.checked()
        self.assertEqual(status, 0); self.assertIn('note   svc-bot runs 2 agents (mail, other). The kernel does not separate them from each other.\n', out)

    def test_no_agent(self):
        os.unlink(os.path.join(self.units, 'agent-mail.service'))
        self.assertEqual(self.checked(), (0, 'ok     no agent is installed\nnothing wrong found\n'))


if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
