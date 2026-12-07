#!/usr/bin/env python3
"""Tests of nobby services and its command line (nobby_harness/service_cli.py).

What the command asks the machine (is there such a user, is a unit running, what do the agents'
units say) and what it does to it (adduser, systemctl daemon-reload) are stand-ins here. So no
user is made and no unit is touched, and these prove what the command decides and prints. They
do not prove that setup makes a real user or that a unit starts. Nothing leaves this machine.
Run: python3 tests/test_service_cli.py
"""
import io, os, stat, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_service import Base, DECLARATION, SECRET
from nobby_harness import service_cli

WITH_ITEM = DECLARATION.replace('[ops]', 'private = echo-secret\n[ops]')
LOADERS = service_cli._loaders      # the real one; every test below runs with a stand-in

class Cli(Base):
    """A machine in order: root at the keyboard, the callers group with the agents' user in it,
    no service's user yet, nothing running, no agent units."""
    def setUp(self):
        super().setUp()
        self.users, self.member, self.running, self.units, self.did, self.fail = set(), True, set(), {}, [], None
        self.root, self.loaders = True, []
        def do(argv):
            if self.fail and argv[0] == self.fail: raise service_cli.Refused(f'{argv[0]} failed: it said no')
            self.did.append(argv)
            if argv[0] == 'adduser': self.users.add(argv[-1])
        for name, stand_in in (('_user', lambda n: n in self.users), ('_in_group', lambda u, g: self.member), ('_active', lambda u: u in self.running),
                               ('_units', lambda: dict(self.units)), ('_loaders', lambda item: list(self.loaders)), ('_do', do), ('_root', lambda: self.root), ('DROPINS', self.make('systemd')), ('TMPFILES', self.make('tmpfiles'))):
            self.addCleanup(setattr, service_cli, name, getattr(service_cli, name)); setattr(service_cli, name, stand_in)
        self.make('etc', 'private')

    def run_cli(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        return service_cli.main(list(argv), out=self.out, err=self.err)

    def dropin(self, name='echo'):
        return os.path.join(self.tmp.name, 'systemd', f'nobby-service@{name}.service.d', '10-private-item.conf')

    def tmpfile(self, name='echo'):
        return os.path.join(self.tmp.name, 'tmpfiles', f'nobby-service-{name}.conf')

    def sockets(self, agent, name='echo'):
        return os.path.join(self.tmp.name, 'run', name, agent)

    def unit(self, *grants, how='--ro-try'):
        return 'ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\\n' + ''.join(f'    {how} {g} \\\n' for g in grants) + '    -- /usr/bin/true\n'

class List(Cli):
    def test_nothing_declared(self):
        self.assertEqual(self.run_cli('list'), 0); self.assertEqual(self.out.getvalue(), 'no service is declared\n')

    def test_each_service_with_whether_it_runs_whom_it_serves_and_its_summary(self):
        self.declare(); self.declare(DECLARATION.replace('Echoes what it is sent', 'Another'), name='other', where='added')
        self.owner('[echo]\nagents = scheduler gmail\n'); self.running.add('nobby-service@echo.service')
        self.assertEqual(self.run_cli('list'), 0)
        self.assertEqual(self.out.getvalue(), 'echo   running      serves scheduler gmail  Echoes what it is sent\n'
                                              'other  not running  serves nobody           Another\n')

    def test_a_declaration_that_does_not_read_is_shown_as_wrong_and_the_rest_is_still_listed(self):
        self.declare(DECLARATION.replace('leaves-machine', 'explodes')); self.declare(name='other')
        self.assertEqual(self.run_cli('list'), 0)
        lines = self.out.getvalue().splitlines()
        self.assertIn('WRONG', lines[0]); self.assertIn('nobby check', lines[0]); self.assertIn('not running', lines[1])

class Setup(Cli):
    def test_it_makes_the_services_own_user_reloads_systemd_and_starts_nothing(self):
        self.declare()
        self.assertEqual(self.run_cli('setup', 'echo'), 0, self.err.getvalue())
        made = [d for d in self.did if d[0] == 'adduser']
        self.assertEqual(len(made), 1); self.assertEqual(made[0][-1], 'nobby-svc-echo')
        for word in ('--system', '--group', '--no-create-home', '/usr/sbin/nologin', os.path.join(self.tmp.name, 'state', 'echo')): self.assertIn(word, made[0])
        self.assertEqual([d for d in self.did if d[0] == 'systemctl'], [['systemctl', 'daemon-reload']])
        self.assertIn('made user nobby-svc-echo', self.out.getvalue())
        self.assertIn('start it: systemctl enable --now nobby-service@echo.service', self.out.getvalue())

    def test_it_writes_the_line_that_makes_the_socket_folder_and_has_it_made_at_once(self):
        self.declare()
        self.assertEqual(self.run_cli('setup', 'echo'), 0, self.err.getvalue())
        with open(self.tmpfile()) as f: text = f.read()
        folder = os.path.join(self.tmp.name, 'run', 'echo')
        self.assertEqual([l for l in text.splitlines() if not l.startswith('#')], [f'd {folder} 2750 nobby-svc-echo nobby-callers -'])
        self.assertEqual(stat.S_IMODE(os.stat(self.tmpfile()).st_mode), 0o644)
        self.assertIn(['systemd-tmpfiles', '--create', self.tmpfile()], self.did)
        self.assertLess(self.did.index([d for d in self.did if d[0] == 'adduser'][0]), self.did.index(['systemd-tmpfiles', '--create', self.tmpfile()]),
                        'the user is made first: the line names it')
        self.assertIn(f'wrote {self.tmpfile()}: its socket folder {folder} is made now and at every boot', self.out.getvalue())

    def test_a_user_that_is_there_already_is_left_alone(self):
        self.declare(); self.users.add('nobby-svc-echo')
        self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertEqual([d for d in self.did if d[0] == 'adduser'], []); self.assertIn('user nobby-svc-echo is there already', self.out.getvalue())

    def test_the_private_item_the_declaration_names_is_granted_by_a_drop_in(self):
        self.declare(WITH_ITEM)
        self.assertEqual(self.run_cli('setup', 'echo'), 0)
        item = os.path.join(self.tmp.name, 'etc', 'private', 'echo-secret')
        with open(self.dropin()) as f: text = f.read()
        self.assertIn(f'[Service]\nLoadCredential=echo-secret:{item}\n', text)
        self.assertEqual(stat.S_IMODE(os.stat(self.dropin()).st_mode), 0o644)
        self.assertIn(f'make the private item {item} (root only, mode 600), with a section [echo]', self.out.getvalue())

    def test_a_private_item_that_exists_is_not_asked_for_again_and_never_read(self):
        self.declare(WITH_ITEM); self.put(os.path.join('etc', 'private'), 'echo-secret', f'[echo]\npassword = {SECRET}\n')
        self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertNotIn('make the private item', self.out.getvalue()); self.assertNotIn(SECRET, self.out.getvalue() + self.err.getvalue())

    def test_a_drop_in_for_a_private_item_the_declaration_no_longer_names_is_removed(self):
        self.declare(WITH_ITEM); self.run_cli('setup', 'echo'); self.assertTrue(os.path.exists(self.dropin()))
        self.declare(); self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertFalse(os.path.exists(self.dropin())); self.assertIn('names no private item now', self.out.getvalue())

    def test_it_prints_the_line_each_listed_agents_unit_needs(self):
        self.declare(); self.owner('[echo]\nagents = scheduler gmail\n')
        self.assertEqual(self.run_cli('setup', 'echo'), 0)
        for agent in ('scheduler', 'gmail'): self.assertIn(f'      --ro-try {self.sockets(agent)} \\\n', self.out.getvalue())

    def test_a_private_item_another_unit_also_holds_is_said_and_setup_goes_on(self):
        self.declare(WITH_ITEM); self.loaders = ['/etc/systemd/system/agent-mail.service']
        self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertIn('NOTE: the private item "echo-secret" is also held by /etc/systemd/system/agent-mail.service', self.out.getvalue())
        self.loaders = [self.dropin()]; self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertNotIn('NOTE', self.out.getvalue(), "the service's own drop-in is not another holder")

    def test_with_no_agent_listed_it_says_where_to_list_them(self):
        self.declare(); self.assertEqual(self.run_cli('setup', 'echo'), 0)
        self.assertIn(f'list the agents it serves in {os.path.join(self.tmp.name, "etc", "services.conf")}', self.out.getvalue())
        self.assertIn('      [echo]\n      agents = ', self.out.getvalue())

    def refused(self, says, name='echo'):
        self.assertEqual(self.run_cli('setup', name), 1); self.assertIn(says, self.err.getvalue())
        self.assertEqual(self.err.getvalue().count('\n'), 1); self.assertEqual((self.did, self.out.getvalue()), ([], ''))

    def test_it_needs_root(self):
        self.declare(); self.root = False; self.refused('nobby services: setup makes a user and writes a unit drop-in: run it with sudo')

    def test_a_service_nobody_declared(self):
        self.refused('nobby services: no service named "echo" is declared')

    def test_a_declaration_that_does_not_read(self):
        self.declare(DECLARATION.replace('leaves-machine', 'explodes')); self.refused('which is not an effect')

    def test_a_name_too_long_for_a_user(self):
        name = 'a' * 23; self.declare(name=name)
        self.refused(f'is longer than 22 characters, so its user nobby-svc-{name} cannot be made', name=name)
        self.declare(name='a' * 22); self.assertEqual(self.run_cli('setup', 'a' * 22), 0)

    def test_a_machine_without_the_callers_group(self):
        self.declare(); self.member = None; self.refused('this machine has no group nobby-callers')

    def test_when_the_user_cannot_be_made_nothing_else_is_done(self):
        self.declare(WITH_ITEM); self.fail = 'adduser'
        self.assertEqual(self.run_cli('setup', 'echo'), 1)
        self.assertEqual(self.err.getvalue(), 'nobby services: adduser failed: it said no\n')
        self.assertEqual(self.did, []); self.assertFalse(os.path.exists(self.dropin())); self.assertFalse(os.path.exists(self.tmpfile()))

class Check(Cli):
    def in_order(self):
        """One service, set up, serving one agent whose unit has the line."""
        self.declare(WITH_ITEM); self.owner('[echo]\nagents = scheduler\n'); self.run_cli('setup', 'echo')
        self.put(os.path.join('etc', 'private'), 'echo-secret', f'[echo]\npassword = {SECRET}\n')
        self.units['scheduler'] = self.unit('/etc/nobby-agents/scheduler', self.sockets('scheduler'))

    def wrong(self, *says, count=None):
        self.assertEqual(self.run_cli('check'), 1)
        out = self.out.getvalue()
        for s in says: self.assertIn('WRONG  ' + s, out)
        self.assertIn(f'{count or len(says)} thing(s) wrong\n', out); self.assertNotIn(SECRET, out)

    def test_a_setup_in_order(self):
        self.in_order(); self.running.add('nobby-service@echo.service')
        self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())
        self.assertEqual(self.out.getvalue(), 'ok     nobby-agents is in the group nobby-callers\n'
                         "ok     echo: running; serves scheduler; its user, its drop-in and the agents' units agree\nnothing wrong found\n")

    def test_no_service_declared_is_in_order(self):
        self.assertEqual(self.run_cli('check'), 0); self.assertIn('ok     no service is declared\n', self.out.getvalue())

    def test_the_agents_user_outside_the_group_or_no_group(self):
        self.in_order(); self.member = False
        self.wrong('nobby-agents is not in the group nobby-callers, so no agent can connect to a service')
        self.member = None; self.wrong('there is no group nobby-callers')

    def test_a_service_with_no_user(self):
        self.in_order(); self.users.clear()
        self.wrong('echo: there is no user nobby-svc-echo (sudo nobby services add echo)')

    def test_a_service_whose_socket_folder_nothing_makes_at_boot(self):
        self.in_order(); os.unlink(self.tmpfile())
        self.wrong(f'echo: {self.tmpfile()} does not make its socket folder, so the service cannot start after a boot (sudo nobby services add echo)')
        with open(self.tmpfile(), 'w') as f: f.write('d /run/somewhere-else 0755 root root -\n')
        self.wrong(f'echo: {self.tmpfile()} does not make its socket folder')
        self.run_cli('setup', 'echo'); self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())

    def test_a_private_item_that_is_not_granted_or_does_not_exist(self):
        self.in_order(); os.unlink(self.dropin()); os.unlink(os.path.join(self.tmp.name, 'etc', 'private', 'echo-secret'))
        self.wrong(f'echo: {self.dropin()} does not grant the private item "echo-secret"', 'echo: the private item', count=2)

    def test_a_private_item_the_person_may_not_look_for_is_not_called_missing(self):
        self.in_order(); os.unlink(os.path.join(self.tmp.name, 'etc', 'private', 'echo-secret'))
        self.addCleanup(setattr, service_cli, '_there', service_cli._there); service_cli._there = lambda path: None
        self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())

    def test_a_drop_in_left_from_a_private_item_the_declaration_no_longer_names(self):
        self.in_order(); self.declare()
        self.wrong(f'echo: {self.dropin()} grants a private item the declaration no longer names')

    def test_an_agent_listed_with_no_unit_or_no_line_in_its_unit(self):
        self.in_order(); self.owner('[echo]\nagents = scheduler gmail watcher\n'); self.units['gmail'] = self.unit('/etc/nobby-agents/gmail')
        self.wrong(f'echo: gmail is listed, and its unit does not have the line --ro-try {self.sockets("gmail")}',
                   'echo: watcher is listed, and there is no unit agent-watcher.service to give it the socket')

    def test_a_unit_that_adds_the_socket_folder_back_with_ro_is_wrong_and_the_reason_is_said(self):
        self.in_order(); self.units['scheduler'] = self.unit(self.sockets('scheduler'), how='--ro')
        self.wrong('echo: the unit of scheduler adds its socket folder back with --ro; while the service is not running the agent cannot start at all. '
                   f'Use --ro-try {self.sockets("scheduler")}')

    def test_a_unit_with_the_line_for_an_agent_the_owner_does_not_list(self):
        self.in_order(); self.units['gmail'] = self.unit(self.sockets('gmail'))
        self.wrong("echo: the unit of gmail has the socket line, and the owner's file does not list gmail, so there is no socket")

    def test_a_unit_that_adds_back_another_agents_socket_folder_or_all_of_them(self):
        self.in_order(); self.owner('[echo]\nagents = scheduler gmail\n')
        self.units['gmail'] = self.unit(self.sockets('gmail'), self.sockets('scheduler'))
        self.units['watcher'] = self.unit(os.path.join(self.tmp.name, 'run', 'echo'))
        self.wrong('echo: the unit of gmail adds back the socket folder of scheduler; a service would take it for scheduler',
                   f"echo: the unit of watcher adds back the whole folder {os.path.join(self.tmp.name, 'run', 'echo')}, every agent's socket")

    def test_a_unit_that_adds_back_a_folder_above_the_services_own(self):
        self.in_order()
        for above in (os.path.join(self.tmp.name, 'run'), self.tmp.name, '/'):
            self.units['watcher'] = self.unit(above)
            self.wrong(f"echo: the unit of watcher adds back {above}, which holds every agent's socket of echo")

    def test_a_unit_that_runs_as_the_agents_user_without_the_sandbox(self):
        self.in_order(); self.units['browser'] = '[Service]\nUser=nobby-agents\nExecStart=/usr/bin/browser --flag\n'
        self.wrong("the unit of browser runs as nobby-agents without the sandbox, so it can connect to every agent's socket of every service and be taken for that agent")

    def test_a_unit_that_runs_as_the_agents_user_in_the_sandbox_or_as_another_user_is_in_order(self):
        self.in_order(); self.units['scheduler'] = '[Service]\nUser=nobby-agents\n' + self.units['scheduler']
        self.units['other'] = '[Service]\nUser=someone-else\nExecStart=/usr/bin/true\n'
        self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())

    def test_a_private_item_that_another_unit_or_another_service_also_holds(self):
        self.in_order(); self.loaders = ['/usr/lib/systemd/system/nobby-approval-service.service', self.dropin()]
        self.wrong('echo: the private item "echo-secret" is also held by /usr/lib/systemd/system/nobby-approval-service.service; a service is meant to hold an item of its own')
        self.loaders = []; self.declare(WITH_ITEM, name='other', where='added'); self.users.add('nobby-svc-other'); self.run_cli('setup', 'other')
        self.assertEqual(self.run_cli('check'), 1)
        self.assertIn('WRONG  echo: the private item "echo-secret" is also held by the service other', self.out.getvalue())
        self.assertIn('WRONG  other: the private item "echo-secret" is also held by the service echo', self.out.getvalue())

    def test_the_units_and_drop_ins_that_grant_a_private_item_are_found(self):
        top = self.make('units'); self.make('units', 'agent-mail.service.d')
        self.addCleanup(setattr, service_cli, 'UNIT_DIRS', service_cli.UNIT_DIRS); service_cli.UNIT_DIRS = (top, os.path.join(top, 'absent'))
        self.put('units', 'agent-mail.service', '[Service]\nLoadCredential=echo-secret:/etc/x\n')
        self.put(os.path.join('units', 'agent-mail.service.d'), 'more.conf', '[Service]\nLoadCredentialEncrypted=echo-secret:/etc/x\n')
        self.put('units', 'agent-other.service', '[Service]\nLoadCredential=echo-secret-2:/etc/x\n# LoadCredential=echo-secret:/etc/x\n')
        self.put('units', 'notes.txt', 'LoadCredential=echo-secret:/etc/x\n')
        self.assertEqual(LOADERS('echo-secret'), [os.path.join(top, 'agent-mail.service'), os.path.join(top, 'agent-mail.service.d', 'more.conf')])

    def test_the_owners_file_names_a_service_nobody_declared_or_does_not_read(self):
        self.in_order(); self.owner('[echo]\nagents = scheduler\n[gone]\nagents = scheduler\n')
        self.wrong(f'{os.path.join(self.tmp.name, "etc", "services.conf")}: [gone] is a service nobody declared')
        self.owner(f'[echo]\n{SECRET}\n'); self.assertEqual(self.run_cli('check'), 1)
        self.assertIn('not a "key = value" line', self.out.getvalue()); self.assertNotIn(SECRET, self.out.getvalue())

    def test_every_problem_is_listed_and_a_bad_declaration_does_not_hide_the_next_service(self):
        self.in_order(); self.declare(DECLARATION.replace('leaves-machine', 'explodes'), name='broken'); self.declare(name='other')
        self.wrong('other: there is no user nobby-svc-other', count=2)
        self.assertIn('which is not an effect', self.out.getvalue()); self.assertIn('ok     echo: not running; serves scheduler', self.out.getvalue())

class Usage(Cli):
    def test_usage(self):
        for argv in ((), ('--help',), ('list', 'x'), ('setup',), ('setup', 'a', 'b'), ('check', 'x'), ('start', 'echo')):
            self.assertEqual(self.run_cli(*argv), 2, argv); self.assertIn('nobby services add NAME', self.err.getvalue())
        self.assertEqual(self.did, [])

class Script(Base):
    """bin/nobby itself, for the group services."""
    SH = os.path.join(HERE, '..', 'bin', 'nobby')

    def sh(self, *argv):
        env = {**os.environ, 'PYTHONPATH': os.path.join(HERE, '..'), 'NOBBY_AGENTS_ETC': os.path.join(self.tmp.name, 'etc')}
        return subprocess.run([self.SH, 'services', *argv], env=env, cwd=self.tmp.name, capture_output=True, text=True, timeout=30)

    def test_it_is_executable(self):
        self.assertTrue(os.access(self.SH, os.X_OK))

    def test_list_and_usage_through_the_script(self):
        r = self.sh('list'); self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'no service is declared\n', ''))
        self.assertEqual(self.sh().returncode, 2)

    def test_setup_of_a_service_nobody_declared_changes_nothing(self):
        r = self.sh('add', 'echo'); self.assertEqual((r.returncode, r.stdout), (1, '')); self.assertIn('no service named "echo" is declared', r.stderr)

if __name__ == '__main__':
    unittest.main()
