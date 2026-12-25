# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The start record (nobby_harness/start_record.py, docs/design/agent-configuration.md).
systemd is a mock: the two answers of busctl are built by the test, and for ask() busctl is a
script in a temporary directory. The records are written under a temporary directory, as this
user. So these prove what the program reads, derives, writes and deletes, and what it refuses.
They do not prove that systemd starts nobby-start-record@.service before each start of an
agent unit, that it gives that unit an environment of its own, or what systemd marks constant:
"Test coverage" of the design note has those, on both test targets."""
import io, json, os, stat, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import agent_config, start_record as sr

UNIT = 'agent-mail.service'
JOB = 4193                         # the ID of the unit's queued start job
RUN = 'ab' * 16                    # an invocation ID
SANDBOX = '/usr/libexec/nobby-agents-harness/sandbox'
SECRET, TOKEN = 'hunter2-value-of-a-variable', [104, 117, 110, 116]


def found(**change):
    """What GetAll answers for a scheduled, sandboxed agent unit, with `change` applied; a value of None removes the property."""
    got = {
        'LoadState': ('s', 'loaded'), 'ActiveState': ('s', 'inactive'), 'SubState': ('s', 'dead'), 'Job': ('(uo)', [JOB, f'/org/freedesktop/systemd1/job/{JOB}']),
        'InvocationID': ('ay', [0x0a, 0xf7] + [1] * 14), 'FragmentPath': ('s', '/etc/systemd/system/agent-mail.service'),
        'DropInPaths': ('as', ['/usr/lib/systemd/system/agent-.service.d/05-nobby-start-record.conf']),
        'After': ('as', ['basic.target']), 'TriggeredBy': ('as', ['agent-mail.timer']), 'Restart': ('s', 'no'),
        'ExecStart': ('a(sasbttttuii)', [[SANDBOX, [SANDBOX, '--rw', '/var/lib/nobby-agents/mail', '--', '/usr/bin/python3', 'two words'], False, 0, 0, 0, 0, 0, 0, 0]]),
        'User': ('s', 'nobby-mail'), 'Group': ('s', 'nobby-mail'), 'NoNewPrivileges': ('b', True),
        'BindPaths': ('a(ssbt)', [['/srv/in', '/in', False, 0]]), 'BindReadOnlyPaths': ('a(ssbt)', []),
        'IPAddressDeny': ('a(iayu)', [[2, [0, 0, 0, 0], 0], [10, [0] * 16, 0]]),
        'IPAddressAllow': ('a(iayu)', [[2, [127, 0, 0, 1], 32], [10, [0] * 15 + [1], 128]]),
        'MemoryMax': ('t', 536870912), 'TasksMax': ('t', 512), 'MemoryCurrent': ('t', 4096),
        'Environment': ('as', ['NOBBY_AGENT=mail', 'API_KEY=' + SECRET]), 'EnvironmentFiles': ('a(sb)', [['/etc/nobby-agents/mail.env', True]]),
        'PassEnvironment': ('as', ['LANG']), 'LoadCredential': ('a(ss)', [['imap', '/etc/credstore/imap']]),
        'SetCredential': ('a(say)', [['token', TOKEN]]), 'ImportCredential': ('as', ['mail.*']),
        'ProtectHome': ('s', 'yes'),
    }
    for name, value in change.items():
        if value is None: got.pop(name, None)
        else: got[name] = value
    return {n: {'type': t, 'data': d} for n, (t, d) in got.items()}


CONST = ('ExecStart-is-not', 'User', 'Group', 'NoNewPrivileges', 'Environment', 'EnvironmentFiles', 'PassEnvironment', 'LoadCredential',
         'SetCredential', 'ImportCredential', 'BindPaths', 'BindReadOnlyPaths', 'ProtectHome', 'Restart')


def introspection(service=CONST, unit=('After', 'FragmentPath'), plain=('MemoryMax', 'TasksMax', 'MemoryCurrent', 'ExecStart')):
    def prop(name, value=None):
        note = f'<annotation name="org.freedesktop.DBus.Property.EmitsChangedSignal" value="{value}"/>' if value else ''
        return f'<property name="{name}" type="s" access="read">{note}</property>'
    return ('<node><interface name="org.freedesktop.DBus.Properties"><method name="GetAll"/></interface>'
            '<interface name="org.freedesktop.systemd1.Unit">' + ''.join(prop(n, 'const') for n in unit) + '</interface>'
            '<interface name="org.freedesktop.systemd1.Service">' + ''.join(prop(n, 'const') for n in service)
            + ''.join(prop(n, 'false') for n in plain) + prop('MainPID') + '</interface></node>')


def systemd(properties=None, xml=None, asked=None):
    """An ask() that answers from the test's data. properties or xml False: systemd did not answer that call."""
    def ask(unit, interface, method, *arguments):
        if asked is not None: asked.append((unit, interface, method, arguments))
        if method == 'GetAll': return None if properties is False else (found() if properties is None else properties)
        if method == 'Introspect': return None if xml is False else (introspection() if xml is None else xml)
        raise AssertionError(method)
    return ask


class Base(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory(prefix='nobby-start-record-test-'); self.addCleanup(self.top.cleanup)
        self.runs = os.path.join(self.top.name, 'runs')

    def run_it(self, unit=UNIT, **given):
        err = io.StringIO()
        status = sr.main([unit], err=err, runs=self.runs, ask=systemd(**given))
        return status, err.getvalue()

    def records(self, unit=UNIT):
        d = os.path.join(self.runs, unit)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def the_record(self, unit=UNIT, **given):
        self.assertEqual(self.run_it(unit, **given), (0, ''))
        names = self.records(unit); self.assertEqual(len(names), 1)
        with open(os.path.join(self.runs, unit, names[0])) as f: text = f.read()
        return json.loads(text), text, names[0]


class TheRecord(Base):
    def test_it_holds_what_systemd_has_loaded_for_the_unit_with_each_argument_whole(self):
        rec, _, name = self.the_record()
        self.assertEqual(rec['version'], 2); self.assertEqual(rec['unit'], UNIT); self.assertEqual(rec['job'], JOB)
        self.assertEqual(rec['command'], [[SANDBOX, '--rw', '/var/lib/nobby-agents/mail', '--', '/usr/bin/python3', 'two words']])
        self.assertIs(rec['sandboxed'], True); self.assertEqual(rec['options'], ['--rw', '/var/lib/nobby-agents/mail'])
        self.assertEqual((rec['mode'], rec['triggered_by'], rec['restart']), ('scheduled', ['agent-mail.timer'], 'no'))
        self.assertEqual((rec['user'], rec['group'], rec['no_new_privileges']), ('nobby-mail', 'nobby-mail', True))
        self.assertEqual(rec['bind_paths'], [{'source': '/srv/in', 'destination': '/in'}]); self.assertEqual(rec['bind_read_only_paths'], [])
        self.assertEqual(rec['ip_address_deny'], ['0.0.0.0/0', '::/0']); self.assertEqual(rec['ip_address_allow'], ['127.0.0.1/32', '::1/128'])
        self.assertEqual(rec['memory_max'], 536870912)
        self.assertEqual(rec['state'], ['inactive', 'dead']); self.assertEqual(rec['previous'], '0af7' + '01' * 14)
        self.assertEqual(rec['files'], {'unit': '/etc/systemd/system/agent-mail.service',
                                        'drop_ins': ['/usr/lib/systemd/system/agent-.service.d/05-nobby-start-record.conf']})
        self.assertEqual(name, f'{rec["at"]["monotonic_usec"]:020d}.json')
        self.assertLess(abs(rec['at']['realtime'] - __import__('time').time()), 60)

    def test_it_holds_the_names_of_the_environment_and_of_the_credentials_and_no_value_of_either(self):
        rec, text, _ = self.the_record()
        self.assertEqual(rec['environment'], {'names': ['API_KEY', 'NOBBY_AGENT'], 'files': ['/etc/nobby-agents/mail.env'], 'passed': ['LANG']})
        self.assertEqual(rec['credentials'], ['imap', 'mail.*', 'token'])
        for value in (SECRET, 'hunter2', '=mail', json.dumps(TOKEN), '104, 117', '/etc/credstore/imap'): self.assertNotIn(value, text)

    def test_a_unit_with_no_limit_no_filter_and_no_sandbox(self):
        rec, _, _ = self.the_record(properties=found(
            MemoryMax=('t', 2**64 - 1), IPAddressDeny=('a(iayu)', []), IPAddressAllow=None, TriggeredBy=('as', []), Restart=('s', 'always'),
            ExecStart=('a(sasbttttuii)', [['/usr/bin/some-program', ['/usr/bin/some-program', '--serve'], False, 0, 0, 0, 0, 0, 0, 0]]),
            InvocationID=('ay', []), Environment=('as', []), LoadCredential=None, SetCredential=None, ImportCredential=None))
        self.assertEqual(rec['memory_max'], 'infinity'); self.assertEqual((rec['ip_address_deny'], rec['ip_address_allow']), ([], []))
        self.assertEqual((rec['sandboxed'], rec['options'], rec['mode']), (False, None, 'daemon'))
        self.assertEqual(rec['previous'], ''); self.assertEqual(rec['credentials'], []); self.assertEqual(rec['environment']['names'], [])

    def test_a_property_systemd_does_not_have_is_null_and_the_record_is_written(self):
        rec, _, _ = self.the_record(properties=found(User=None, MemoryMax=None, TriggeredBy=None, BindPaths=None))
        self.assertIsNone(rec['user']); self.assertIsNone(rec['memory_max']); self.assertIsNone(rec['mode']); self.assertEqual(rec['bind_paths'], [])

    def test_the_transient_units_of_nobby_run_have_records_of_their_own(self):
        for unit in ('agent-mail.run-0123456789abcdef.service', 'agent-mail.cmd-0123456789abcdef.service'):
            rec, _, _ = self.the_record(unit); self.assertEqual(rec['unit'], unit)
        self.assertEqual(sorted(os.listdir(self.runs)), ['agent-mail.cmd-0123456789abcdef.service', 'agent-mail.run-0123456789abcdef.service'])

    def test_an_address_entry_that_is_not_an_address_is_kept_as_it_is(self):
        self.assertEqual(sr.addresses([[2, [10, 0, 0, 0], 8], [2, [1, 2], 8], 'x']), ['10.0.0.0/8', '[2, [1, 2], 8]', '"x"'])


class TheDigests(Base):
    def digests(self, xml=None, **change):
        rec, _, _ = self.the_record(properties=found(**change), xml=xml)
        for name in self.records(): os.unlink(os.path.join(self.runs, UNIT, name))
        return rec['digests']['settings'], rec['digests']['resource_control']

    def test_settings_is_over_the_properties_of_the_service_that_systemd_marks_constant(self):
        base = self.digests()
        self.assertEqual(base[0]['properties'], len([n for n in CONST if n in found() and n not in sr.LISTED])); self.assertRegex(base[0]['sha256'], r'\A[0-9a-f]{64}\Z')
        for change in (dict(ProtectHome=('s', 'read-only')), dict(Environment=('as', ['NOBBY_AGENT=mail', 'API_KEY=other'])),
                       dict(SetCredential=('a(say)', [['token', [1]]])), dict(LoadCredential=('a(ss)', [['imap', '/etc/credstore/other']])), dict(ProtectHome=None)):
            got = self.digests(**change)
            self.assertNotEqual(got[0]['sha256'], base[0]['sha256'], change); self.assertEqual(got[1], base[1], change)

    def test_neither_is_over_a_property_of_the_unit_interface_or_one_that_systemd_does_not_mark(self):
        base = self.digests()
        for change in (dict(After=('as', ['basic.target', 'other.mount'])), dict(MemoryCurrent=('t', 99)), dict(ActiveState=('s', 'failed')), dict(Job=('(uo)', [JOB + 1, '/'])),
                       dict(InvocationID=('ay', [2] * 16)), dict(FragmentPath=('s', '/usr/lib/systemd/system/agent-mail.service')),
                       dict(ExecStart=('a(sasbttttuii)', [[SANDBOX, [SANDBOX, '--', '/bin/true'], False, 0, 0, 0, 0, 0, 0, 0]]))):
            self.assertEqual(self.digests(**change), base, change)

    def test_resource_control_is_over_the_listed_settings_the_unit_has(self):
        base = self.digests()
        self.assertEqual(base[1]['properties'], 1)                       # TasksMax
        for change in (dict(TasksMax=('t', 64)), dict(CPUWeight=('t', 50)), dict(Slice=('s', 'a.slice'))):
            got = self.digests(**change)
            self.assertNotEqual(got[1]['sha256'], base[1]['sha256'], change); self.assertEqual(got[0], base[0], change)

    def test_a_property_a_later_systemd_marks_constant_is_in_settings_with_no_change_to_this_module(self):
        base, later = self.digests(), self.digests(xml=introspection(service=CONST + ('SettingOfALaterSystemd',)), SettingOfALaterSystemd=('s', 'x'))
        self.assertEqual(later[0]['properties'], base[0]['properties'] + 1); self.assertNotEqual(later[0]['sha256'], base[0]['sha256'])
        again = self.digests(xml=introspection(service=CONST + ('SettingOfALaterSystemd',)), SettingOfALaterSystemd=('s', 'y'))
        self.assertNotEqual(again[0]['sha256'], later[0]['sha256'])
        self.assertEqual(self.digests(SettingOfALaterSystemd=('s', 'x')), base)        # not marked: in neither

    def test_a_property_the_record_states_whole_is_in_neither_digest(self):
        base = self.digests()
        for change in (dict(User=('s', 'root')), dict(Group=('s', 'root')), dict(NoNewPrivileges=('b', False)), dict(Restart=('s', 'always')), dict(PassEnvironment=('as', [])),
                       dict(BindPaths=('a(ssbt)', [])), dict(EnvironmentFiles=('a(sb)', [])), dict(MemoryMax=('t', 1)), dict(IPAddressAllow=('a(iayu)', [])), dict(IPAddressDeny=('a(iayu)', []))):
            self.assertEqual(self.digests(**change), base, change)
        for name in sr.LISTED: self.assertTrue(name in CONST or name in sr.RESOURCE_CONTROL, name)

    def test_the_same_unit_gives_the_same_digests(self):
        self.assertEqual(self.digests(), self.digests())

    def test_a_value_and_its_type_are_both_in_the_digest(self):
        self.assertNotEqual(sr.digest({'A': {'type': 's', 'data': '1'}}, ['A']), sr.digest({'A': {'type': 't', 'data': '1'}}, ['A']))
        self.assertNotEqual(sr.digest({'A': {'type': 's', 'data': '1'}}, ['A']), sr.digest({'B': {'type': 's', 'data': '1'}}, ['B']))


class TheFiles(Base):
    def test_the_file_is_for_its_owner_alone_in_a_directory_for_its_owner_alone(self):
        self.the_record()
        d = os.path.join(self.runs, UNIT)
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700); self.assertEqual(stat.S_IMODE(os.stat(self.runs).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, self.records()[0])).st_mode), 0o600)
        self.assertRegex(self.records()[0], r'\A\d{20}\.json\Z')

    def test_it_keeps_the_eight_newest_records_of_a_unit_and_no_file_that_is_not_a_record_is_deleted(self):
        d = os.path.join(self.runs, UNIT); os.makedirs(d)
        with open(os.path.join(d, 'note'), 'w') as f: f.write('x')
        other = os.path.join(self.runs, 'agent-other.service'); os.makedirs(other)
        with open(os.path.join(other, f'{1:020d}.json'), 'w') as f: f.write('{}')
        for n in range(1, 12): sr.write(self.runs, UNIT, {'at': {'monotonic_usec': n * 1000}})
        self.assertEqual(self.records(), [f'{n * 1000:020d}.json' for n in range(4, 12)] + ['note'])
        self.assertEqual(os.listdir(other), [f'{1:020d}.json'])
        self.assertEqual(sr.KEEP, 8)

    def test_a_record_is_complete_when_it_has_its_name(self):
        d = os.path.join(self.runs, UNIT); os.makedirs(d)
        target = os.path.join(self.top.name, 'elsewhere')
        os.symlink(target, os.path.join(d, f'.{5:020d}.json'))           # a part file left by an earlier write, here a link
        sr.write(self.runs, UNIT, {'at': {'monotonic_usec': 5}})
        self.assertFalse(os.path.exists(target)); self.assertEqual(self.records(), [f'{5:020d}.json'])
        with open(os.path.join(d, self.records()[0])) as f: self.assertEqual(json.load(f), {'at': {'monotonic_usec': 5}})


def journal(*entries, later=(), asked=None):
    """A mock of the journal: `entries` are what PID 1 wrote for the invocation asked about, each a dict of fields or a
    line of text. `later` is what it holds after it was asked to write what it has (--sync)."""
    state = {'synced': False}
    def run(arguments):
        if asked is not None: asked.append(list(arguments))
        if arguments == ['--sync']: state['synced'] = True; return ''
        now = tuple(entries) + (tuple(later) if state['synced'] else ())
        # journalctl gives only entries that match JOB_TYPE=start when asked: an entry of the mock is of a start job unless it says otherwise
        if 'JOB_TYPE=start' in arguments: now = tuple(e for e in now if isinstance(e, str) or e.get('JOB_TYPE', 'start') == 'start')
        return ''.join((e if isinstance(e, str) else json.dumps({k: v for k, v in e.items() if k != 'JOB_TYPE'})) + '\n' for e in now)
    return run


class Found(Base):
    def put(self, at, job, unit=UNIT, **more): return sr.write(self.runs, unit, {'version': 2, 'unit': unit, 'at': {'monotonic_usec': at, 'realtime': at / 10}, 'job': job, **more})

    def of(self, *entries, **given): return sr.of(UNIT, RUN, self.runs, journal(*entries, **given))

    def test_the_record_of_an_invocation_is_the_one_with_the_id_of_the_job_that_started_it(self):
        paths = {job: self.put(at, job) for at, job in ((100, 7), (200, 8), (300, 9))}
        for job in (7, 8, 9):
            rec, path = self.of({'JOB_ID': str(job)}); self.assertEqual((rec['job'], path), (job, paths[job]))
            self.assertEqual(sr.find(UNIT, job, self.runs)[1], paths[job])

    def test_the_journal_is_asked_for_what_pid_1_wrote_for_that_invocation_in_this_boot(self):
        self.put(100, 7); asked = []
        self.of({'JOB_ID': '7'}, asked=asked)
        self.assertEqual(asked, [['-q', '-b', '--no-pager', '-o', 'json', '--output-fields=JOB_ID', '_PID=1', 'JOB_TYPE=start', f'INVOCATION_ID={RUN}']])

    def test_no_time_is_compared_so_a_record_of_another_job_is_never_taken(self):
        # the unit of the record program was masked for this start: the newest record is of the invocation before
        self.put(100, 7, user='of the invocation before')
        self.assertEqual(self.of({'JOB_ID': '8'}), (None, 'no start record was written for this invocation'))
        # a start that systemd skipped (a condition failed) wrote a record and has no invocation; the next start has its own
        self.put(200, 8, user='this one'); self.put(150, 77, user='of a start that was skipped')
        self.assertEqual(self.of({'JOB_ID': '8'})[0]['user'], 'this one')

    def test_after_an_automatic_restart_the_record_is_that_of_the_restart_job(self):
        # systemd sets InactiveExitTimestampMonotonic when it schedules the restart, before RestartSec= and before the record
        # of the restart is written: by time, the record before it was taken
        self.put(22_000_000, 2587, user='first start'); self.put(24_170_000, 2588, user='the restart')
        self.assertEqual(self.of({'JOB_ID': '2588'})[0]['user'], 'the restart')

    def test_the_first_entry_with_a_job_id_is_taken_and_one_without_is_passed_over(self):
        self.put(100, 7); self.put(200, 8)
        self.assertEqual(self.of({}, 'not json', '[]', {'JOB_ID': ''}, {'JOB_ID': 'x'}, {'JOB_ID': '0'}, {'JOB_ID': ['7', '8']}, {'JOB_ID': '8'}, {'JOB_ID': '7'})[0]['job'], 8)

    def test_a_journal_with_no_entry_of_the_start_gives_no_record_and_says_so(self):
        self.put(100, 7); asked = []
        for entries in ((), ({},), ('',)):
            self.assertEqual(self.of(*entries, asked=asked), (None, 'the journal has no entry of the start of this invocation, so its start record is not known'))
        self.assertEqual(asked.count(['--sync']), 3)             # each time it was asked to write what it holds, and read once more

    def test_an_entry_the_journal_had_not_written_yet_is_found_on_the_second_read(self):
        self.put(100, 7); asked = []
        self.assertEqual(self.of(later=[{'JOB_ID': '7'}], asked=asked)[0]['job'], 7)
        self.assertEqual([a[0] for a in asked], ['-q', '--sync', '-q'])

    def test_an_invocation_id_that_is_not_one_asks_the_journal_nothing(self):
        self.put(100, 7); asked = []
        for invocation in ('', None, 'ab' * 15, 'AB' * 16, RUN + ' _PID=2', 'zz' * 16):
            self.assertEqual(sr.of(UNIT, invocation, self.runs, journal({'JOB_ID': '7'}, asked=asked))[0], None, invocation)
        self.assertEqual(asked, [])

    def test_a_record_with_no_job_id_is_of_no_invocation(self):
        sr.write(self.runs, UNIT, {'version': 1, 'unit': UNIT, 'at': {'monotonic_usec': 100, 'realtime': 10.0}})     # of a test build before decision 18
        self.put(200, 0)
        for job in (7, 0, None):
            self.assertEqual(sr.find(UNIT, job, self.runs), (None, 'no start record was written for this invocation'), job)

    def test_of_two_records_with_one_job_id_neither_is_taken(self):
        self.put(100, 7, n=1); self.put(200, 7, n=2); self.put(300, 8)
        self.assertEqual(self.of({'JOB_ID': '7'}), (None, 'two start records of this unit have the job ID of this invocation, so which is its record is not known'))
        self.assertEqual(self.of({'JOB_ID': '8'})[0]['job'], 8)

    def test_the_job_that_stopped_an_invocation_is_not_the_job_that_started_it(self):
        # systemctl restart is one job: PID 1 writes "Stopping" and "Stopped" with the invocation that ends and the job's ID,
        # and the record of the next invocation holds that ID. A stop job and a reload job are not start jobs either.
        self.put(100, 100, user='this invocation'); self.put(200, 222, user='the invocation after the restart')
        stop = ({'JOB_ID': '222', 'JOB_TYPE': 'stop'}, {'JOB_ID': '222', 'JOB_TYPE': 'restart'})
        self.assertEqual(self.of({'JOB_ID': '100'}, {'JOB_ID': '150', 'JOB_TYPE': 'reload'}, *stop)[0]['user'], 'this invocation')
        # the journal no longer has the start of this invocation: its stop does not say what it started with
        for kept in (stop, ({'JOB_ID': '150', 'JOB_TYPE': 'reload'},) + stop, ({'JOB_ID': '222', 'JOB_TYPE': 'stop'},)):
            self.assertEqual(self.of(*kept), (None, 'the journal has no entry of the start of this invocation, so its start record is not known'), kept)

    def test_a_unit_with_no_record_and_a_record_that_is_not_one(self):
        asked = []
        self.assertEqual(self.of({'JOB_ID': '7'}, asked=asked), (None, 'no start record was written for this unit')); self.assertEqual(asked, [])
        self.put(1, 7, unit='agent-other.service'); os.rename(os.path.join(self.runs, 'agent-other.service'), os.path.join(self.runs, UNIT))
        self.assertEqual(self.of({'JOB_ID': '7'}), (None, 'a start record of this unit could not be read'))
        with open(os.path.join(self.runs, UNIT, f'{2:020d}.json'), 'w') as f: f.write('{')
        self.assertEqual(self.of({'JOB_ID': '7'}), (None, 'a start record of this unit could not be read'))
        self.put(3, 7)                                           # the record of the job is taken whatever else is in the directory
        self.assertEqual(self.of({'JOB_ID': '7'})[0]['job'], 7)

    def test_forget_deletes_the_records_of_one_unit_and_its_directory(self):
        self.put(1, 7); self.put(2, 8); self.put(1, 7, unit='agent-other.service')
        sr.forget(UNIT, self.runs)
        self.assertEqual(os.listdir(self.runs), ['agent-other.service'])
        sr.forget(UNIT, self.runs); sr.forget('agent-absent.service', os.path.join(self.runs, 'absent'))     # nothing to delete: no error


class Refused(Base):
    def test_a_name_that_is_not_an_agent_units_writes_nothing_and_asks_systemd_nothing(self):
        asked = []
        for name in ('', 'mail', 'agent-mail', 'agent-.service', 'nobby-key-proxy.service', 'agent-mail.timer', 'agent-a/b.service', '../agent-x.service',
                     'agent-..service', 'agent-a b.service', 'agent-mail@x.service', 'agent-mail.service\n', 'agent-' + 'a' * 250 + '.service'):
            err = io.StringIO()
            self.assertEqual(sr.main([name], err=err, runs=self.runs, ask=systemd(asked=asked)), 1, name)
            self.assertEqual(err.getvalue(), 'record-start: usage: record-start agent-NAME.service\n')
        self.assertEqual(sr.main([], err=io.StringIO(), runs=self.runs, ask=systemd(asked=asked)), 1)
        self.assertEqual(sr.main([UNIT, UNIT], err=io.StringIO(), runs=self.runs, ask=systemd(asked=asked)), 1)
        self.assertEqual(asked, []); self.assertFalse(os.path.exists(self.runs))

    def test_when_systemd_does_not_answer_nothing_is_written_and_the_status_is_1(self):
        for given, line in ((dict(properties=False), 'systemd did not give its properties'),
                            (dict(properties={'LoadState': 'loaded'}), 'systemd did not give its properties'),
                            (dict(properties=found(LoadState=('s', 'not-found'))), 'systemd has no such unit loaded'),
                            (dict(xml=False), 'systemd did not state which properties are constant'),
                            (dict(xml='<node'), 'systemd did not state which properties are constant'),
                            (dict(xml='<node><interface name="org.freedesktop.systemd1.Unit"/></node>'), 'systemd did not state which properties are constant')):
            self.assertEqual(self.run_it(**given), (1, f'record-start: {UNIT}: {line}\n'), given)
        self.assertEqual(self.records(), [])

    def test_a_start_of_a_unit_that_is_active_starts_nothing_and_no_record_is_written(self):
        # `systemctl start` and a timer that elapses, for a unit that runs: systemd starts the units it wants and not the unit
        for state, sub in (('active', 'running'), ('activating', 'start'), ('deactivating', 'stop-sigterm'), ('reloading', 'reload')):
            for job in (JOB, 0):
                given = found(ActiveState=('s', state), SubState=('s', sub), Job=('(uo)', [job, '/']))
                self.assertEqual(self.run_it(properties=given), (0, f'record-start: {UNIT} is {state}: this start starts nothing, and no record is written\n'), (state, job))
        self.assertEqual(self.records(), [])

    def test_a_unit_whose_automatic_restart_is_queued_starts_and_its_record_is_written(self):
        for state, sub in (('activating', 'auto-restart'), ('activating', 'auto-restart-queued'), ('failed', 'failed'), ('inactive', 'dead')):
            rec, _, name = self.the_record(properties=found(ActiveState=('s', state), SubState=('s', sub)))
            self.assertEqual((rec['job'], rec['state']), (JOB, [state, sub])); os.unlink(os.path.join(self.runs, UNIT, name))

    def test_with_no_start_job_queued_nothing_is_written_and_the_status_is_1(self):
        for job in (('(uo)', [0, '/']), None, ('(uo)', []), ('s', 'x'), ('(uo)', [True, '/'])):
            self.assertEqual(self.run_it(properties=found(Job=job)), (1, f'record-start: {UNIT}: systemd has no start job queued for it, so a record would be of no invocation\n'), job)
        self.assertEqual(self.records(), [])

    def test_when_the_directory_cannot_be_written_the_status_is_1(self):
        with open(self.runs, 'w') as f: f.write('a file where the directory would be')
        status, err = self.run_it()
        self.assertEqual(status, 1); self.assertTrue(err.startswith(f'record-start: {UNIT}: the record was not written: '), err)


class Busctl(Base):
    def test_ask_runs_busctl_by_its_path_on_the_units_object_and_gives_the_first_value(self):
        log, script = os.path.join(self.top.name, 'argv'), os.path.join(self.top.name, 'busctl')
        with open(script, 'w') as f:
            f.write('#!/bin/sh\nprintf "%s\\n" "$@" > ' + log + '\nenv > ' + log + '.env\ncase "$*" in *GetAll*) echo \'{"type":"a{sv}","data":[{"User":{"type":"s","data":"u"}}]}\';;'
                    ' *Introspect*) echo \'{"type":"s","data":["<node/>"]}\';; *) exit 1;; esac\n')
        os.chmod(script, 0o755)
        was = agent_config.BUSCTL; agent_config.BUSCTL = script; self.addCleanup(setattr, agent_config, 'BUSCTL', was)
        self.assertEqual(sr.properties(UNIT), {'User': {'type': 's', 'data': 'u'}})
        with open(log) as f: argv = f.read().splitlines()
        self.assertEqual(argv, ['--system', '--json=short', 'call', 'org.freedesktop.systemd1', '/org/freedesktop/systemd1/unit/agent_2dmail_2eservice',
                                'org.freedesktop.DBus.Properties', 'GetAll', 's', ''])
        with open(log + '.env') as f: self.assertEqual([l for l in f.read().splitlines() if not l.startswith(('PWD=', 'SHLVL=', '_=', 'OLDPWD='))], [])
        self.assertEqual(sr.ask(UNIT, 'org.freedesktop.DBus.Introspectable', 'Introspect'), '<node/>')
        self.assertIsNone(sr.ask(UNIT, 'org.freedesktop.systemd1.Unit', 'Other'))
        agent_config.BUSCTL = os.path.join(self.top.name, 'absent'); self.assertIsNone(sr.properties(UNIT)); self.assertIsNone(sr.constant(UNIT))

    def test_the_source_reads_nothing_from_the_process_environment_and_names_no_program(self):
        with open(os.path.join(REPO, 'nobby_harness', 'start_record.py')) as f: code = f.read().split('"""', 2)[2]
        for word in ('os.environ', 'os.getenv', 'subprocess', 'os.system', 'os.exec', 'shell'): self.assertNotIn(word, code)
        self.assertEqual(agent_config.BUSCTL, '/usr/bin/busctl')


class ThePackage(unittest.TestCase):
    def lines(self, *path):
        with open(os.path.join(REPO, *path)) as f: return [l.rstrip('\n') for l in f if not l.startswith('#')]

    def test_the_drop_in_names_the_template_unit_twice_and_runs_no_command(self):
        self.assertEqual(self.lines('units', 'agent-.service.d', '05-nobby-start-record.conf'),
                         ['[Unit]', 'Wants=nobby-start-record@%n.service', 'After=nobby-start-record@%n.service'])

    def test_no_drop_in_for_agent_units_runs_a_command_or_sets_a_requirement_that_stops_the_agent(self):
        d = os.path.join(REPO, 'units', 'agent-.service.d')
        for name in os.listdir(d):
            self.assertFalse([l for l in self.lines(d, name) if l.startswith(('Exec', 'Requires=', 'BindsTo=', 'Requisite='))], name)

    def test_the_template_unit_runs_record_start_with_the_instance_name_and_an_environment_of_its_own(self):
        unit = self.lines('units', 'nobby-start-record@.service')
        self.assertIn('ExecStart=/usr/libexec/nobby-agents-harness/record-start %i', unit)
        self.assertEqual(len([l for l in unit if l.startswith('Exec')]), 1)
        self.assertFalse([l for l in unit if l.startswith(('Environment', 'PassEnvironment', 'User=', 'OnSuccess', 'OnFailure'))])
        for need in ('Type=oneshot', 'StartLimitIntervalSec=0', 'CollectMode=inactive-or-failed', 'TimeoutStartSec=10', 'NoNewPrivileges=yes',
                     'ProtectSystem=strict', 'ReadWritePaths=/run/nobby-agents-harness', 'CapabilityBoundingSet=', 'RestrictAddressFamilies=AF_UNIX',
                     'IPAddressDeny=any', 'UMask=0077'):
            self.assertIn(need, unit)
        self.assertLess(unit.index('CollectMode=inactive-or-failed'), unit.index('[Service]'))

    def test_the_package_installs_the_program_the_template_unit_the_drop_in_and_the_directory(self):
        text = '\n'.join(self.lines('packaging', 'debian', 'nobby-agents-harness.install')) + '\n'
        for line in ('libexec/record-start usr/libexec/nobby-agents-harness/', 'units/nobby-start-record@.service usr/lib/systemd/system/',
                     'units/agent-.service.d/05-nobby-start-record.conf usr/lib/systemd/system/agent-.service.d/'):
            self.assertIn(line + '\n', text)
        self.assertIn('d /run/nobby-agents-harness/runs 0700 root root -', self.lines('packaging', 'debian', 'nobby-agents-harness.tmpfiles'))
        rules = [l for l in self.lines('packaging', 'debian', 'rules') if '--no-enable --no-start' in l]
        self.assertEqual(len(rules), 1); self.assertIn(' nobby-start-record@.service', rules[0])
        self.assertEqual(sr.RUNS, '/run/nobby-agents-harness/runs')

    def test_record_start_is_started_with_python_in_isolated_mode(self):
        with open(os.path.join(REPO, 'libexec', 'record-start')) as f: self.assertIn('exec /usr/bin/python3 -I -c', f.read())
        self.assertTrue(os.access(os.path.join(REPO, 'libexec', 'record-start'), os.X_OK))


if __name__ == '__main__':
    unittest.main()
