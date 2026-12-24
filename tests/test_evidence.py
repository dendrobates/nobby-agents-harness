# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What is known of an agent by kind of evidence (nobby_harness/evidence.py, docs/design/agent-configuration.md).
systemd's answers are built by the test (the builders of tests/test_start_record.py), the start records are
written by start_record.write() under a temporary directory, and what is in force is a dict the test gives in
the form in_force.read() returns. So these prove how the three kinds are paired and compared and what is
reported when one is missing. They do not prove what systemd, the start record program or the kernel give on a
machine: "Test coverage" of the design note has the runs on both test targets."""
import copy, os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import evidence as ev, start_record as sr
from test_start_record import found as base_found, introspection, SANDBOX

AGENT, UNIT = 'mail', 'agent-mail.service'
STATE = '/var/lib/nobby-agents/mail'
INV = [0xab] * 16
BEGAN = 5_000_000
MACHINE = [{'path': '/', 'writable': True, 'type': 'ext4'}, {'path': '/proc', 'writable': True, 'type': 'proc'}]
INSIDE = [{'path': '/', 'writable': False, 'type': 'tmpfs'}, {'path': '/usr', 'writable': False, 'type': 'ext4'}, {'path': STATE, 'writable': True, 'type': 'ext4'},
          {'path': '/etc/nobby-agents/mail', 'writable': False, 'type': 'ext4'}, {'path': '/tmp', 'writable': True, 'type': 'tmpfs'}]
OPTIONS = ['--ro', '/etc/nobby-agents/mail', '--rw', STATE]


def command(options=OPTIONS, program=('/usr/bin/python3', 'agent.py')):
    return ('a(sasbttttuii)', [[SANDBOX, [SANDBOX, *options, '--', *program], False, 0, 0, 0, 0, 0, 0, 0]])


def found(**change):
    given = dict(ActiveState=('s', 'active'), SubState=('s', 'running'), InvocationID=('ay', INV), NeedDaemonReload=('b', False),
                 InactiveExitTimestampMonotonic=('t', BEGAN), ActivationDetails=('a(ss)', [['trigger_unit', 'agent-mail.timer'], ['trigger_timer_realtime_usec', '17']]),
                 Wants=('as', ['nobby-start-record@agent-mail.service.service']), ExecStart=command(),
                 IPAddressAllow=('a(iayu)', [[2, [127, 0, 0, 1], 32], [10, [0] * 15 + [1], 128]]))
    given.update(change)
    return base_found(**given)


def process(pid, mounts=INSIDE, own=ev.OWN, uid=972, gid=972, nnp=True):
    return {'pid': pid, 'name': 'x', 'uid': [uid] * 4, 'gid': [gid] * 4, 'no_new_privs': nnp, 'seccomp': 0,
            'namespaces': {k: ('own' if k in own else 'machine') for k in ('cgroup', 'ipc', 'mnt', 'net', 'pid', 'time', 'user', 'uts')}, 'mounts': mounts}


def program(direction, allow=('127.0.0.1/32', '::1/128'), deny=(), allow_any=False, deny_any=True, understood=True):
    return {'attach': 'cgroup_inet_' + direction, 'name': 'sd_fw_' + direction, 'id': 1, 'direction': direction, 'allow': list(allow), 'deny': list(deny),
            'allow_any': allow_any, 'deny_any': deny_any, 'understood': understood}


def kernel(processes=None, memory=536870912, network=None, **more):
    got = {'unit': UNIT, 'at': 1800000000.5, 'running': True, 'cgroup': '/system.slice/' + UNIT,
           'processes': [process(10, MACHINE, own=()), process(11), process(12)] if processes is None else processes, 'memory_max': memory, 'pids_max': 100,
           'network': {'status': 'read', 'programs': [program('ingress'), program('egress')]} if network is None else network}
    got.update(more)
    return got


class Base(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory(prefix='nobby-evidence-test-'); self.addCleanup(self.top.cleanup)
        self.units, self.runs = os.path.join(self.top.name, 'units'), os.path.join(self.top.name, 'runs')
        os.makedirs(self.units)
        with open(os.path.join(self.units, UNIT), 'w') as f: f.write('[Service]\nExecStart=/bin/true\n')
        self.asked_kernel = []

    def started(self, at=BEGAN - 6000, unit=UNIT, **change):
        return sr.write(self.runs, unit, sr.record(unit, found(**change), self.marked(), at, 1800000000.0))

    def marked(self):
        return sr.constant(UNIT, lambda *a: introspection())

    def read(self, loaded=None, force=None, kinds=('loaded', 'started', 'in_force'), ids=lambda u, g: (972, 972), answers=True, xml=True):
        def ask(unit, interface, method, *arguments):
            if not answers: return None
            if method == 'GetAll': return found() if loaded is None else loaded
            return introspection() if xml else None
        def in_force(unit): self.asked_kernel.append(unit); return kernel() if force is None else force
        return ev.read(AGENT, kinds=kinds, units=self.units, ask=ask, runs=self.runs, in_force=in_force, ids=ids, machine=MACHINE, now=lambda: 1800000001.0)

    def fact(self, name, **given): return self.read(**given)['facts'][name]


class Agreement(Base):
    def test_a_running_sandboxed_agent_whose_three_kinds_agree(self):
        path = self.started()
        got = self.read()
        self.assertEqual((got['agent'], got['unit'], got['running'], got['invocation']), (AGENT, UNIT, True, 'ab' * 16))
        self.assertEqual(got['started_by'], {'unit': 'agent-mail.timer', 'trigger_timer_realtime_usec': '17'})
        self.assertEqual(sorted(got['facts']), sorted(ev.FACTS)); self.assertEqual(ev.differing(got), [])
        for name, fact in got['facts'].items():
            self.assertIs(fact['agree'], True, (name, fact)); self.assertEqual(fact['differ'], []); self.assertNotIn('why', fact); self.assertNotIn('applied', fact)
            self.assertEqual((fact['loaded']['source'], fact['loaded']['at']), ('systemd', 1800000001.0))
            self.assertEqual((fact['started']['source'], fact['started']['at']), (path, 1800000000.0))
            if name in ('command', 'how', 'environment', 'credentials', 'settings'): self.assertEqual(fact['in_force'], {'status': 'not_observable'})
            else: self.assertEqual(fact['in_force']['at'], 1800000000.5)
        f = got['facts']
        self.assertEqual(f['command']['loaded']['value'], [[SANDBOX, *OPTIONS, '--', '/usr/bin/python3', 'agent.py']])
        self.assertEqual(f['how']['loaded']['value'], {'mode': 'scheduled', 'triggered_by': ['agent-mail.timer'], 'restart': 'no'})
        self.assertEqual(f['user']['in_force']['value'][0], {'pid': 10, 'uid': [972] * 4, 'gid': [972] * 4})
        self.assertEqual(f['paths']['loaded']['value']['sandbox'], [['--ro', '/etc/nobby-agents/mail'], ['--rw', STATE]])
        self.assertEqual(f['paths']['in_force']['value'], {'processes_inside_the_sandbox': 2, 'writable': ['/tmp', STATE]}); self.assertEqual(f['paths']['other_writable'], ['/tmp'])
        self.assertEqual(f['namespaces']['in_force']['value'], [{'pid': 11, 'own': sorted(ev.OWN)}, {'pid': 12, 'own': sorted(ev.OWN)}])
        self.assertEqual(f['network']['in_force']['source'], 'kernel: the programs attached to the cgroup of the unit, read with bpftool')
        self.assertEqual(f['environment']['loaded']['value']['names'], ['API_KEY', 'NOBBY_AGENT'])
        self.assertNotIn('hunter2', repr(got))

    def test_a_command_changed_and_loaded_while_the_agent_runs(self):
        self.started()
        fact = self.fact('command', loaded=found(ExecStart=command(program=('/usr/bin/python3', 'other.py'))))
        self.assertEqual((fact['agree'], fact['differ']), (False, [['loaded', 'started']])); self.assertNotIn('applied', fact)
        got = self.read(loaded=found(ExecStart=command(program=('/usr/bin/python3', 'other.py'))))
        self.assertEqual(ev.differing(got), ['command'])

    def test_a_limit_systemd_applied_to_the_running_unit(self):
        self.started()
        fact = self.fact('memory_max', loaded=found(MemoryMax=('t', 134217728)), force=kernel(memory=134217728))
        self.assertEqual((fact['agree'], fact['differ'], fact.get('applied')), (False, [['loaded', 'started'], ['started', 'in_force']], True))

    def test_a_user_changed_and_loaded_that_the_running_agent_does_not_have(self):
        self.started()
        fact = self.fact('user', loaded=found(User=('s', 'other')), ids=lambda u, g: (5000, 972) if u == 'other' else (972, 972))
        self.assertEqual((fact['agree'], fact['differ']), (False, [['loaded', 'started'], ['loaded', 'in_force']])); self.assertNotIn('applied', fact)

    def test_what_is_in_force_differs_from_what_is_loaded_and_what_was_started(self):
        self.started()
        for name, force in (('user', kernel(processes=[process(10, MACHINE, ()), process(11, uid=0), process(12)])),
                            ('user', kernel(processes=[process(11), {**process(12), 'uid': [972, 0, 972, 972]}])),
                            ('user', kernel(processes=[process(11, gid=0)])),
                            ('no_new_privileges', kernel(processes=[process(11), process(12, nnp=False)])),
                            ('memory_max', kernel(memory='max')), ('memory_max', kernel(memory=1)),
                            ('network', kernel(network={'status': 'read', 'programs': []})),
                            ('network', kernel(network={'status': 'read', 'programs': [program('ingress'), program('egress', deny_any=False)]})),
                            ('network', kernel(network={'status': 'read', 'programs': [program('egress')]})),
                            ('network', kernel(network={'status': 'read', 'programs': [program('ingress'), program('egress', allow=('127.0.0.1/32', '::1/128', '192.0.2.0/24'))]})),
                            ('network', kernel(network={'status': 'read', 'programs': [program('ingress'), program('egress', allow_any=True)]})),
                            ('paths', kernel(processes=[process(11, [m if m['path'] != STATE else {**m, 'writable': False} for m in INSIDE])])),
                            ('paths', kernel(processes=[process(11, [m if m['path'] != '/etc/nobby-agents/mail' else {**m, 'writable': True} for m in INSIDE])])),
                            ('paths', kernel(processes=[process(11), process(12, [m for m in INSIDE if m['path'] != STATE])])),
                            ('namespaces', kernel(processes=[process(11, own=('mnt', 'user'))])), ('namespaces', kernel(processes=[process(11), process(12, own=ev.OWN + ('net',))]))):
            fact = self.fact(name, force=force)
            self.assertEqual((fact['agree'], fact['differ']), (False, [['loaded', 'in_force'], ['started', 'in_force']]), (name, force))

    def test_the_memory_limit_is_compared_as_the_kernel_rounds_it_and_no_limit_with_no_limit(self):
        self.started(MemoryMax=('t', 536870912 + 5))
        self.assertIs(self.fact('memory_max', loaded=found(MemoryMax=('t', 536870912 + 5)))['agree'], True)
        self.started(MemoryMax=('t', 2**64 - 1))
        self.assertIs(self.fact('memory_max', loaded=found(MemoryMax=('t', 2**64 - 1)), force=kernel(memory='max'))['agree'], True)

    def test_addresses_are_compared_as_sets_of_networks(self):
        allow = ('a(iayu)', [[2, [127, 0, 0, 0], 8], [2, [127, 0, 0, 1], 32], [2, [192, 0, 2, 0], 25], [2, [192, 0, 2, 128], 25]])
        self.started(IPAddressAllow=allow)
        net = {'status': 'read', 'programs': [program(d, allow=('127.0.0.0/8', '192.0.2.0/24')) for d in ('ingress', 'egress')]}
        self.assertIs(self.fact('network', loaded=found(IPAddressAllow=allow), force=kernel(network=net))['agree'], True)
        none = dict(IPAddressAllow=('a(iayu)', []), IPAddressDeny=('a(iayu)', []))
        self.started(at=BEGAN - 10, **none)
        self.assertIs(self.fact('network', loaded=found(**none), force=kernel(network={'status': 'read', 'programs': []}))['agree'], True)
        deny = dict(IPAddressAllow=('a(iayu)', []), IPAddressDeny=('a(iayu)', [[2, [10, 0, 0, 0], 8]]))
        self.started(at=BEGAN - 5, **deny)
        net = {'status': 'read', 'programs': [program(d, allow=(), deny=('10.0.0.0/8',), deny_any=False) for d in ('ingress', 'egress')]}
        self.assertIs(self.fact('network', loaded=found(**deny), force=kernel(network=net))['agree'], True)

    def test_a_filter_that_is_not_understood_agrees_with_nothing_and_is_not_reported_as_differing(self):
        self.started()
        net = {'status': 'read', 'programs': [program('ingress'), program('egress', allow_any=None, deny_any=None, understood=False), {'attach': 'cgroup_device', 'name': 'sd_devices', 'id': 3}]}
        fact = self.fact('network', force=kernel(network=net))
        self.assertEqual((fact['agree'], fact['differ'], fact['in_force_not_compared']), (True, [], 'the filter is not in the form this release reads'))
        self.assertEqual(fact['in_force']['value']['other_programs'], ['sd_devices']); self.assertIs(fact['in_force']['value']['understood'], False)

    def test_the_paths_the_sandbox_grants_and_the_other_writable_mounts(self):
        options = ['--ro', '/etc/nobby-agents/mail', '--rw', STATE, '--ro-try', '/run/absent', '--tmp', '/tmp', '--hide', STATE + '/secret', '--model', 'local', '--daemon']
        self.started(ExecStart=command(options))
        mounts = INSIDE + [{'path': '/proc/sys/fs/binfmt_misc', 'writable': True, 'type': 'autofs'}]
        fact = self.fact('paths', loaded=found(ExecStart=command(options)), force=kernel(processes=[process(10, MACHINE, ()), process(11, mounts)]))
        self.assertIs(fact['agree'], True); self.assertEqual(fact['other_writable'], ['/proc/sys/fs/binfmt_misc']); self.assertNotIn('not_as_granted', fact)
        self.assertEqual(fact['loaded']['value']['sandbox'], [['--ro', '/etc/nobby-agents/mail'], ['--rw', STATE], ['--ro-try', '/run/absent'], ['--tmp', '/tmp'], ['--hide', STATE + '/secret']])
        wrong = [m if m['path'] != '/tmp' else {**m, 'type': 'ext4'} for m in mounts if m['path'] != '/etc/nobby-agents/mail']
        fact = self.fact('paths', loaded=found(ExecStart=command(options)), force=kernel(processes=[process(11, wrong)]))
        self.assertIs(fact['agree'], False); self.assertEqual(fact['not_as_granted'], [['--ro', '/etc/nobby-agents/mail', 'no mount'], ['--tmp', '/tmp', 'not a writable tmpfs']])

    def test_the_paths_not_as_granted_are_those_of_the_loaded_unit(self):
        self.started()
        more = found(ExecStart=command(OPTIONS + ['--rw', '/srv/added']))
        fact = self.fact('paths', loaded=more)
        self.assertEqual(fact['differ'], [['loaded', 'started'], ['loaded', 'in_force']]); self.assertEqual(fact['not_as_granted'], [['--rw', '/srv/added', 'no mount']] * 2)

    def test_the_namespaces_of_an_agent_that_keeps_the_machines_process_view(self):
        for option in ('--host-pids', '--systemd'):
            self.started(ExecStart=command(OPTIONS + [option]))
            without = tuple(o for o in ev.OWN if o != 'pid')
            self.assertIs(self.fact('namespaces', loaded=found(ExecStart=command(OPTIONS + [option])), force=kernel(processes=[process(11, own=without)]))['agree'], True)
            self.assertIs(self.fact('namespaces', loaded=found(ExecStart=command(OPTIONS + [option])), force=kernel(processes=[process(11)]))['agree'], False)

    def test_a_unit_that_runs_no_sandbox_states_no_path_and_no_namespace(self):
        plain = dict(ExecStart=('a(sasbttttuii)', [['/usr/bin/some-program', ['/usr/bin/some-program'], False, 0, 0, 0, 0, 0, 0, 0]]), TriggeredBy=('as', []), Restart=('s', 'always'))
        self.started(**plain)
        got = self.read(loaded=found(**plain), force=kernel(processes=[process(10, MACHINE, ())]))
        for name in ('paths', 'namespaces'):
            fact = got['facts'][name]
            self.assertEqual((fact['agree'], fact['differ']), (True, [])); self.assertIn('the unit runs no sandbox', fact['in_force_not_compared'])
        self.assertEqual(got['facts']['paths']['in_force']['value'], {'processes_inside_the_sandbox': 0, 'writable': ['/', '/proc']})
        self.assertEqual(got['facts']['namespaces']['in_force']['value'], []); self.assertEqual(got['facts']['how']['loaded']['value']['mode'], 'daemon')
        self.assertIs(got['facts']['user']['agree'], True)

    def test_a_sandbox_whose_inner_processes_have_not_started_is_not_reported_as_differing(self):
        self.started()
        got = self.read(force=kernel(processes=[process(10, MACHINE, ())]))
        for name in ('paths', 'namespaces'):
            self.assertEqual((got['facts'][name]['agree'], got['facts'][name]['in_force_not_compared']), (True, 'no process inside the sandbox was read'))

    def test_a_user_this_machine_does_not_have(self):
        self.started()
        fact = self.fact('user', ids=lambda u, g: None)
        self.assertEqual((fact['agree'], fact['in_force_not_compared']), (True, 'this machine has no such user or group'))

    def test_the_ids_of_a_user_and_a_group(self):
        self.assertEqual(ev.ids('', ''), (0, 0)); self.assertEqual(ev.ids('root', ''), (0, 0)); self.assertEqual(ev.ids('0', '0'), (0, 0))
        me = os.getuid(); import pwd
        self.assertEqual(ev.ids(pwd.getpwuid(me).pw_name, ''), (me, pwd.getpwuid(me).pw_gid))
        self.assertIsNone(ev.ids('no-such-user-of-this-test', '')); self.assertIsNone(ev.ids('root', 'no-such-group-of-this-test'))


class Missing(Base):
    def test_a_unit_that_is_not_running(self):
        self.started()
        got = self.read(loaded=found(ActiveState=('s', 'inactive'), SubState=('s', 'dead')))
        self.assertEqual((got['running'], got['invocation'], got['started_by']), (False, None, None)); self.assertEqual(self.asked_kernel, [])
        for name, fact in got['facts'].items():
            self.assertIn('value', fact['loaded']); self.assertEqual(fact['started'], {'status': 'absent', 'why': 'not running'})
            self.assertEqual(fact['in_force'], {'status': 'not_observable'} if name in ('command', 'how', 'environment', 'credentials', 'settings') else {'status': 'absent', 'why': 'not running'})
            self.assertEqual((fact['agree'], fact['differ'], fact['why']), (None, [], 'fewer than two kinds observed it'))

    def test_when_systemd_does_not_answer_or_has_no_such_unit_nothing_is_guessed(self):
        got = self.read(answers=False)
        self.assertIsNone(got['running']); self.assertIsNone(got['declared']['read_by_systemd']); self.assertEqual(self.asked_kernel, [])
        for fact in got['facts'].values():
            self.assertEqual(fact['loaded'], {'status': 'absent', 'why': 'systemd did not answer'}); self.assertEqual(fact['started']['why'], 'systemd did not answer'); self.assertIsNone(fact['agree'])
        got = self.read(loaded=found(LoadState=('s', 'not-found')))
        self.assertEqual(got['facts']['command']['loaded'], {'status': 'absent', 'why': 'systemd has no such unit loaded (not-found)'}); self.assertIsNone(got['running'])
        got = self.read(xml=False)
        self.assertEqual(got['facts']['command']['loaded'], {'status': 'absent', 'why': 'systemd did not state which properties are constant'})

    def test_a_kind_that_is_not_asked_for_is_not_read(self):
        self.started()
        got = self.read(kinds=('loaded', 'started'))
        self.assertEqual(self.asked_kernel, []); self.assertEqual(got['facts']['user']['in_force'], {'status': 'absent', 'why': 'not read'}); self.assertIs(got['facts']['user']['agree'], True)
        got = self.read(kinds=('loaded',))
        self.assertEqual(got['facts']['user']['started'], {'status': 'absent', 'why': 'not read'}); self.assertIsNone(got['facts']['user']['agree'])

    def test_the_start_record_of_an_invocation_is_the_newest_written_before_it_began(self):
        for at, user in ((BEGAN - 9000, 'first'), (BEGAN - 6000, 'second'), (BEGAN + 4000, 'third')): self.started(at=at, User=('s', user))
        self.assertEqual(self.fact('user')['started']['value']['user'], 'second')
        self.assertEqual(self.fact('user', loaded=found(InactiveExitTimestampMonotonic=('t', BEGAN + 4000)))['started']['value']['user'], 'third')
        self.assertEqual(self.fact('user', loaded=found(InactiveExitTimestampMonotonic=('t', BEGAN - 9001)))['started'],
                         {'status': 'absent', 'why': 'no start record was written before this invocation began'})

    def test_a_unit_with_no_start_record_and_one_that_does_not_name_the_record_unit(self):
        self.assertEqual(self.fact('user')['started'], {'status': 'absent', 'why': 'no start record was written for this unit'})
        self.assertEqual(self.fact('user', loaded=found(Wants=('as', ['other.service'])))['started'],
                         {'status': 'absent', 'why': 'the unit does not name nobby-start-record@.service: no start record is written for it'})
        os.makedirs(os.path.join(self.runs, UNIT))
        with open(os.path.join(self.runs, UNIT, f'{1:020d}.json'), 'w') as f: f.write('{"unit": "agent-other.service"}')
        self.assertEqual(self.fact('user')['started']['why'], 'the start record is not of this unit')
        with open(os.path.join(self.runs, UNIT, f'{2:020d}.json'), 'w') as f: f.write('not json')
        self.assertEqual(self.fact('user')['started']['why'], 'the start record could not be read')

    @unittest.skipIf(os.geteuid() == 0, 'root reads every directory')
    def test_a_user_who_is_not_root_is_told_why_there_is_no_start_record(self):
        self.started(); os.chmod(self.runs, 0); self.addCleanup(os.chmod, self.runs, 0o700)
        fact = self.fact('user')
        self.assertEqual(fact['started'], {'status': 'absent', 'why': 'only root reads the start record'}); self.assertIs(fact['agree'], True)

    def test_what_a_user_who_is_not_root_may_not_read_of_the_kernel(self):
        self.started()
        blind = lambda p: {**p, 'namespaces': {k: None for k in p['namespaces']}}
        force = kernel(processes=[blind(process(10, MACHINE, ())), blind(process(11))], network={'status': 'absent', 'why': 'only root reads the programs of a cgroup'})
        got = self.read(force=force)
        self.assertEqual(got['facts']['namespaces']['in_force'], {'status': 'absent', 'why': 'only root reads the namespaces of a process'})
        self.assertEqual(got['facts']['network']['in_force'], {'status': 'absent', 'why': 'only root reads the programs of a cgroup'})
        self.assertIs(got['facts']['paths']['agree'], True); self.assertEqual(got['facts']['paths']['in_force']['value']['processes_inside_the_sandbox'], 1)
        hidden = kernel(processes=[{**process(11), 'mounts': None}])
        self.assertEqual(self.fact('paths', force=hidden)['in_force'], {'status': 'absent', 'why': 'the mounts of a process were not read'})

    def test_the_kernel_reports_the_unit_stopped_between_the_two_reads(self):
        self.started()
        fact = self.fact('user', force={'unit': UNIT, 'at': 1.0, 'running': False, 'why': 'not running'})
        self.assertEqual(fact['in_force'], {'status': 'absent', 'why': 'not running'}); self.assertIs(fact['agree'], True)

    def test_declared_is_the_units_files_and_whether_systemd_has_read_them(self):
        os.makedirs(os.path.join(self.units, UNIT + '.d'))
        with open(os.path.join(self.units, UNIT + '.d', 'x.conf'), 'w') as f: f.write('[Service]\nMemoryMax=1G\n')
        d = self.read()['declared']
        self.assertEqual((d['unit'], d['drop_ins']), (os.path.join(self.units, UNIT), [os.path.join(self.units, UNIT + '.d', 'x.conf')]))
        self.assertEqual([f['path'] for f in d['files']], [d['unit'], *d['drop_ins']]); self.assertTrue(all(isinstance(f['changed'], float) for f in d['files']))
        self.assertIs(d['read_by_systemd'], True)
        self.assertIs(self.read(loaded=found(NeedDaemonReload=('b', True)))['declared']['read_by_systemd'], False)
        self.assertNotIn('value', d)

    def test_with_the_directories_of_a_test_and_no_answers_given_systemd_is_not_asked(self):
        got = ev.read(AGENT, units=self.units, runs=self.runs)
        self.assertEqual(got['facts']['command']['loaded'], {'status': 'absent', 'why': 'systemd did not answer'}); self.assertIsNone(got['running'])


if __name__ == '__main__':
    unittest.main()
