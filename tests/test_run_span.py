# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The run span (nobby_harness/run_span.py) and the telemetry proxy's Unix domain socket for it.
systemd is a mock: the MONITOR_ variables are given by the test, and systemctl and journalctl
are scripts in a temporary directory that print what the test wrote. The telemetry proxy is the
real program, on a TCP port and a socket in a temporary directory, accepting this UID where the
real one accepts UID 0; the journal is a mock socket. Nothing leaves the machine. So these
prove what run-span reads, runs and sends, and what the telemetry proxy accepts and rejects.
They do not prove that systemd starts the template units, sets the MONITOR_ variables, or gives
a triggered unit an environment of its own: docs/trials/run-span.md has those."""
import http.client, http.server, io, json, os, re, socket, struct, subprocess, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-run-span-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
sys.path.insert(0, REPO)
from nobby_harness import agent_config, run_span as rs, telemetry_proxy as tp
import systemd_mock
tp.UNIT_DIRS = ()                # no agent of this machine is an installed agent to these tests

RUN = '0af7651916cd43dd8448eb211c80319c'
NOW = 1_800_000_000 * 10**9

def parse(data):
    out, i = {}, 0
    while i < len(data):
        j = data.index(b'\n', i); line = data[i:j]
        if b'=' in line: k, v = line.split(b'=', 1); out[k.decode()] = v.decode(); i = j + 1
        else: n = struct.unpack('<Q', data[j + 1:j + 9])[0]; out[line.decode()] = data[j + 9:j + 9 + n].decode(); i = j + 9 + n + 1
    return out

def monitor(result='success', code='exited', status='0', unit='agent-mail.service', **more):
    return {'MONITOR_UNIT': unit, 'MONITOR_INVOCATION_ID': RUN, 'MONITOR_SERVICE_RESULT': result, 'MONITOR_EXIT_CODE': code, 'MONITOR_EXIT_STATUS': status, **more}

def doc(unit='agent-mail.service', given=None, start=NOW, end=NOW + 10**9, **m): return rs.span(unit, monitor(**m), given or {}, start, end)
def the(d): return d['resourceSpans'][0]['scopeSpans'][0]['spans'][0]
def attrs(d): return {a['key']: list(a['value'].values())[0] for a in the(d)['attributes']}

class TheSpan(unittest.TestCase):
    def test_exit_status_0_is_invoke_agent_with_the_invocation_id_as_trace_id_and_nobby_source(self):
        d = doc(given={'NOBBY_AGENT': 'mail'}); s = the(d)
        self.assertEqual((s['name'], s['traceId'], s['spanId'], s['status']), ('invoke_agent mail', RUN, RUN[:16], {}))
        self.assertEqual((s['startTimeUnixNano'], s['endTimeUnixNano']), (str(NOW), str(NOW + 10**9)))
        self.assertNotIn('parentSpanId', s)
        self.assertEqual(attrs(d), {'gen_ai.operation.name': 'invoke_agent', 'gen_ai.agent.name': 'mail', 'gen_ai.conversation.id': RUN,
                                    'nobby.run_id': RUN, 'nobby.source': 'harness', 'process.exit.code': '0'})
        self.assertEqual(d['resourceSpans'][0]['resource']['attributes'][0]['value'], {'stringValue': 'agents'})

    def test_the_invocation_id_is_accepted_with_or_without_dashes(self):
        dashed = f'{RUN[:8]}-{RUN[8:12]}-{RUN[12:16]}-{RUN[16:20]}-{RUN[20:]}'
        self.assertEqual(the(doc(MONITOR_INVOCATION_ID=dashed))['traceId'], RUN)

    def test_error_type_is_the_service_result_and_the_status_message_has_the_exit_status_or_the_signal(self):
        for given, type_, said, exit_code in ((('exit-code', 'exited', '3'), 'exit-code', 'exit-code: exit status 3', '3'),
                                              (('signal', 'killed', 'KILL'), 'signal', 'signal: signal KILL', None),
                                              (('oom-kill', 'killed', 'KILL'), 'oom-kill', 'oom-kill: signal KILL', None),
                                              (('timeout', 'killed', 'TERM'), 'timeout', 'timeout: signal TERM', None),
                                              (('core-dump', 'dumped', 'SEGV'), 'core-dump', 'core-dump: signal SEGV', None)):
            d = doc(result=given[0], code=given[1], status=given[2])
            self.assertEqual(the(d)['status'], {'code': 2, 'message': said}, given)
            self.assertEqual((attrs(d)['error.type'], attrs(d).get('process.exit.code')), (type_, exit_code), given)

    def test_a_unit_stopped_with_sigterm_and_result_success_has_no_error_status(self):
        d = doc('agent-hermes.service', result='success', code='killed', status='TERM')
        self.assertEqual(the(d)['status'], {}); self.assertNotIn('error.type', attrs(d)); self.assertNotIn('process.exit.code', attrs(d))

    def test_gen_ai_agent_name_is_nobby_agent_or_the_unit_name_without_prefix_and_suffix(self):
        self.assertEqual(the(doc('agent-by-hand.service'))['name'], 'invoke_agent by-hand')
        self.assertEqual(attrs(doc('agent-x.service', given={'NOBBY_AGENT': 'other'}))['gen_ai.agent.name'], 'other')
        self.assertEqual(doc(given={'NOBBY_OTEL_SERVICE': 'mine'})['resourceSpans'][0]['resource']['attributes'][0]['value'], {'stringValue': 'mine'})

    def test_no_span_for_nobby_otel_off_a_unit_name_that_is_no_agent_unit_or_no_invocation_id(self):
        self.assertIsNone(doc(given={'NOBBY_OTEL': 'off'}))
        self.assertEqual(the(doc(given={'NOBBY_OTEL': 'harness'}))['name'], the(doc())['name'])      # harness: the run span is still sent
        for unit in ('mail.service', 'agent-.service', 'agent-mail.timer', 'agent-a/b.service', '', 'agent-mail.service\n'):
            self.assertIsNone(doc(unit), unit)
        self.assertIsNone(doc(MONITOR_INVOCATION_ID='nope')); self.assertIsNone(doc(MONITOR_INVOCATION_ID='0' * 32))

    def test_the_end_time_is_never_before_the_start_time(self):
        self.assertEqual(the(doc(start=NOW, end=NOW - 5))['endTimeUnixNano'], str(NOW))

    def test_monotonic_timestamps_are_converted_and_a_missing_one_is_now(self):
        mono = 5_000 * 10**9
        both = {'ExecMainStartTimestampMonotonic': 4_990 * 10**6, 'ExecMainExitTimestampMonotonic': 4_998 * 10**6}
        self.assertEqual(rs.times(both, NOW, mono), (NOW - 10 * 10**9, NOW - 2 * 10**9))
        self.assertEqual(rs.times({'InactiveExitTimestampMonotonic': 4_990 * 10**6}, NOW, mono), (NOW - 10 * 10**9, NOW))
        self.assertEqual(rs.times({}, NOW, mono), (NOW, NOW))
        self.assertEqual(rs.times({'ExecMainStartTimestampMonotonic': 4_990 * 10**6, 'ExecMainExitTimestampMonotonic': 4_000 * 10**6}, NOW, mono), (NOW - 10 * 10**9, NOW))

    def test_a_long_value_is_truncated(self):
        d = doc(result='x' * 5000, given={'NOBBY_AGENT': 'n' * 5000})
        self.assertEqual((len(attrs(d)['gen_ai.agent.name']), len(attrs(d)['error.type'])), (200, 200))

class Base(unittest.TestCase):
    def setUp(self):
        self.jpath = os.path.join(TOP, f'journal-{time.monotonic_ns()}')
        self.there = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.there.bind(self.jpath); self.there.settimeout(3)
        self.journal = tp.Journal(self.jpath)
        self.proxy = tp.Proxy(self.journal.write, ('127.0.0.1', 0), most=200000, connections=8, wait=2, trusted=(os.getuid(),))
        self.path = os.path.join(TOP, f'harness-{time.monotonic_ns()}.sock')
        self.proxy.listen(self.path)
        threading.Thread(target=self.proxy.serve, daemon=True).start()
        self.addCleanup(self.proxy.close); self.addCleanup(self.there.close); self.addCleanup(self.journal.close)
    def entry(self): return parse(self.there.recv(1 << 20))
    def nothing_written(self):
        self.there.settimeout(0.3)
        with self.assertRaises(socket.timeout): self.there.recv(1 << 20)
    def post(self, d, kind='application/json'):
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5)
        c.request('POST', '/v1/traces', body=json.dumps(d).encode() if isinstance(d, dict) else d, headers={'Content-Type': kind})
        r = c.getresponse(); got = r.status, r.read(); c.close()
        return got

class TheSocket(Base):
    def test_a_span_received_on_the_socket_gets_the_journal_field_nobby_source(self):
        self.assertEqual(rs.send(doc(result='exit-code', code='exited', status='3'), self.path), 200)
        e = self.entry()
        self.assertEqual((e['NOBBY_SOURCE'], e['NOBBY_AGENT'], e['NOBBY_SPAN_NAME'], e['NOBBY_STATUS'], e['NOBBY_TRACE_ID'], e['NOBBY_SPAN_ID']),
                         ('harness', 'mail', 'invoke_agent mail', 'error', RUN, RUN[:16]))
        self.assertEqual((e['SPAN_NOBBY_SOURCE'], e['SPAN_ERROR_TYPE'], e['NOBBY_STATUS_MESSAGE']), ('harness', 'exit-code', 'exit-code: exit status 3'))

    def test_a_span_received_on_the_tcp_port_has_no_nobby_source_field(self):
        d = doc(); the(d)['attributes'] = [a for a in the(d)['attributes'] if a['key'] != 'nobby.source']
        self.assertEqual(self.post(d)[0], 400)                    # a run span's IDs on the port: only the harness sends one, on its socket
        self.nothing_written(); self.there.settimeout(3)
        the(d)['spanId'] = 'b' * 16                               # a span of an agent's own
        self.assertEqual(self.post(d)[0], 200)
        self.assertNotIn('NOBBY_SOURCE', self.entry())

    def test_the_tcp_port_rejects_the_attribute_key_nobby_source_anywhere_with_http_400(self):
        mark = {'key': 'nobby.source', 'value': {'stringValue': 'harness'}}
        plain = doc(); the(plain)['attributes'] = []
        def with_(change):
            d = json.loads(json.dumps(plain)); change(d); return d
        claims = [doc(),
                  with_(lambda d: d['resourceSpans'][0]['resource']['attributes'].append(mark)),
                  with_(lambda d: d['resourceSpans'][0]['scopeSpans'][0]['scope'].update(attributes=[mark])),
                  with_(lambda d: the(d).update(events=[{'name': 'e', 'attributes': [mark]}])),
                  with_(lambda d: the(d).update(links=[{'traceId': RUN, 'spanId': RUN[:16], 'attributes': [mark]}])),
                  with_(lambda d: the(d)['attributes'].append({'key': ' Nobby.Source ', 'value': {'stringValue': 'x'}})),
                  with_(lambda d: the(d)['attributes'].append({'key': 'k', 'value': {'kvlistValue': {'values': [mark]}}}))]
        for d in claims:
            status, said = self.post(d)
            self.assertEqual(status, 400, d); self.assertIn(b'nobby.source', said)
        self.nothing_written()
        self.assertEqual(self.proxy.refused, len(claims))
        line = self.proxy.tell()
        self.assertIn(f'{len(claims)} requests refused on the port for carrying nobby.source', line['MESSAGE'])
        self.assertEqual(line['NOBBY_NOT_STORED_REFUSED'], str(len(claims)))

    def test_nobby_source_as_an_attribute_value_and_not_a_key_is_accepted(self):
        d = doc(); the(d)['attributes'] = [{'key': 'note', 'value': {'stringValue': 'nobby.source'}}]; the(d)['spanId'] = 'b' * 16
        self.assertEqual(self.post(d)[0], 200); self.assertEqual(self.entry()['SPAN_NOTE'], 'nobby.source')

    def test_the_socket_accepts_only_spans_with_nobby_source_and_only_otlp_json_traces(self):
        d = doc(); the(d)['attributes'] = [a for a in the(d)['attributes'] if a['key'] != 'nobby.source']
        self.assertEqual(rs.send(d, self.path), 400)
        self.assertEqual(rs.send({'resourceSpans': []}, self.path), 400)
        self.nothing_written()

    def test_a_client_that_closes_before_the_response_is_written_still_gets_its_journal_entry(self):
        def pair(i):                                               # one invocation ID for each request: a repeated span id is dropped
            body = json.dumps(doc(MONITOR_INVOCATION_ID=f'{i + 1:032x}')).encode()
            plain = json.loads(body); the(plain)['attributes'] = []; the(plain)['spanId'] = f'{i + 1:016x}'[::-1]      # not a run span's ID
            return body, json.dumps(plain).encode()
        def gone(s, body):
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n' + f'Content-Length: {len(body)}\r\n\r\n'.encode() + body)
            s.close()                                              # close() at once, nothing read
        for i in range(20):
            body, plain = pair(i)
            s = socket.socket(socket.AF_UNIX); s.connect(self.path); gone(s, body)
            self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')
            s = socket.create_connection(self.proxy.address); gone(s, plain)
            self.assertNotIn('NOBBY_SOURCE', self.entry())

    def test_a_span_sent_on_the_socket_a_second_time_is_answered_200_and_neither_written_nor_forwarded(self):
        got = []
        class Sender:
            def put(self, path, kind, packed, body): got.append(body)
        self.proxy.sender = Sender()
        d = doc()
        self.assertEqual(rs.send(d, self.path), 200); self.entry()
        self.assertEqual(rs.send(d, self.path), 200); self.nothing_written()
        self.assertEqual(len(got), 1)
        other = doc(MONITOR_INVOCATION_ID='1' * 32)                 # another invocation is another span
        self.there.settimeout(3); self.assertEqual(rs.send(other, self.path), 200); self.assertEqual(self.entry()['NOBBY_TRACE_ID'], '1' * 32)

    def test_only_the_last_pairs_are_remembered(self):
        was = tp.REMEMBERED; self.addCleanup(setattr, tp, 'REMEMBERED', was); tp.REMEMBERED = 2
        for i in (1, 2, 3): self.assertFalse(self.proxy.repeated([(f'{i:032x}', 'a' * 16)]))
        self.assertFalse(self.proxy.repeated([(f'{1:032x}', 'a' * 16)]))      # dropped from the remembered pairs, so not a repeat
        self.assertTrue(self.proxy.repeated([(f'{3:032x}', 'a' * 16)]))
        self.assertFalse(self.proxy.repeated([]))

    def test_a_peer_uid_that_is_not_trusted_is_not_accepted_on_the_socket(self):
        self.proxy.trusted = (os.getuid() + 1,)
        self.assertEqual(rs.send(doc(), self.path), 0)
        self.nothing_written()

    def test_a_request_received_on_the_socket_is_forwarded_unchanged(self):
        got = []
        class Sender:
            def put(self, path, kind, packed, body): got.append((path, kind, json.loads(body)))
        self.proxy.sender = Sender()
        d = doc()
        self.assertEqual(rs.send(d, self.path), 200); self.entry()
        self.assertEqual(got, [('/v1/traces', 'application/json', d)])

    def test_close_unlinks_the_socket_and_a_stale_socket_file_is_replaced(self):
        other = tp.Proxy(self.journal.write, ('127.0.0.1', 0), trusted=(os.getuid(),))
        path = os.path.join(TOP, 'left.sock')
        left = socket.socket(socket.AF_UNIX); left.bind(path); left.close()          # the file stays
        other.listen(path); threading.Thread(target=other.serve, daemon=True).start()
        self.assertEqual(rs.send(doc(), path), 200); self.entry()
        other.close()
        self.assertFalse(os.path.exists(path))

class Programs(Base):
    """run-span with mocks for /usr/bin/systemctl and /usr/bin/journalctl: scripts that write down
    their arguments and environment and print what the test prepared for them."""
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(dir=TOP)
        self.show, self.journal_lines = {}, ''                     # unit name -> the text `systemctl show` prints; what journalctl prints
        self.commands = {}                                         # unit name -> the commands of its ExecStart=, which run-span reads with busctl
        self.addCleanup(setattr, agent_config, 'commands', agent_config.commands); agent_config.commands = lambda unit, timeout=None: self.commands.get(unit)
        for name in ('systemctl', 'journalctl'):
            with open(os.path.join(self.dir, name), 'w') as f:
                f.write(f'#!/bin/sh\necho "{name} $*" >> "{self.dir}/ran"\n/usr/bin/env >> "{self.dir}/environment"\n'
                        + (f'/bin/cat "{self.dir}/show-$2" 2>/dev/null\n' if name == 'systemctl' else f'/bin/cat "{self.dir}/journal" 2>/dev/null\n'))
            os.chmod(os.path.join(self.dir, name), 0o755)
        was = (rs.SYSTEMCTL, rs.JOURNALCTL, tp.SOCKET)
        self.addCleanup(lambda: (setattr(rs, 'SYSTEMCTL', was[0]), setattr(rs, 'JOURNALCTL', was[1]), setattr(tp, 'SOCKET', was[2])))
        rs.SYSTEMCTL, rs.JOURNALCTL, tp.SOCKET = os.path.join(self.dir, 'systemctl'), os.path.join(self.dir, 'journalctl'), self.path
        unused = socket.socket(); unused.bind(('127.0.0.1', 0)); port = unused.getsockname()[1]; unused.close()
        self.addCleanup(setattr, rs, 'TCP', rs.TCP); rs.TCP = ('127.0.0.1', port)   # a port nothing listens on, never the machine's port 4318
        self.runs = os.path.join(self.dir, 'runs'); self.addCleanup(setattr, rs, 'RUNS', rs.RUNS); rs.RUNS = self.runs      # the start records: none unless the test writes one

    def other_program(self, status=200):
        """A program on the TCP address run-span falls back to -> the list of (path, request) it receives."""
        got = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(h):
                got.append((h.path, json.loads(h.rfile.read(int(h.headers['Content-Length'])))))
                h.send_response(status); h.send_header('Content-Length', '2'); h.end_headers(); h.wfile.write(b'{}')
            def log_message(h, *a): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        rs.TCP = server.server_address
        return got

    def unit(self, name, **properties):
        """What systemd holds for a unit. ExecStart, in the form `systemctl show` prints, is what busctl gives; such a unit has a timer and Restart=no unless stated."""
        if 'ExecStart' in properties:
            self.commands[name] = systemd_mock.commands_of(properties.pop('ExecStart'))
            properties = {'TriggeredBy': name[:-len('.service')] + '.timer', 'Restart': 'no', **properties}
        with open(os.path.join(self.dir, f'show-{name}'), 'w') as f: f.write(''.join(f'{k}={v}\n' for k, v in properties.items()))
    def journal_has(self, *usec, job=None):
        """What journalctl prints: one entry of PID 1 for each time, the first with the ID of the job that started the invocation when `job` is given."""
        entries = [{'__REALTIME_TIMESTAMP': str(u)} for u in usec] or ([{}] if job else [])
        if job: entries[0]['JOB_ID'] = str(job)
        with open(os.path.join(self.dir, 'journal'), 'w') as f: f.write(''.join(json.dumps(e) + '\n' for e in entries))
    def ran(self):
        try:
            with open(os.path.join(self.dir, 'ran')) as f: return f.read().splitlines()
        except OSError: return []
    def run_it(self, unit='agent-mail.service', environ=None):
        err = io.StringIO()
        return rs.main([unit] if unit is not None else [], monitor() if environ is None else environ, err), err.getvalue()

class TheProgram(Programs):
    def test_it_sends_the_run_span_and_exits_0(self):
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry(); self.assertEqual((e['NOBBY_SOURCE'], e['NOBBY_AGENT'], e['NOBBY_TRACE_ID']), ('harness', 'mail', RUN))

    def test_nobby_agent_and_nobby_otel_service_come_from_the_units_environment_property(self):
        self.unit('agent-mail.service', Environment='NOBBY_AGENTS_CODE=/usr/local/share/nobby-agents NOBBY_AGENT=named-in-the-unit "OTHER=a b" NOBBY_OTEL_SERVICE=mine')
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_SERVICE']), ('named-in-the-unit', 'mine'))

    def test_nobby_otel_off_in_the_units_environment_property_sends_no_span(self):
        self.unit('agent-mail.service', Environment='NOBBY_AGENT=mail NOBBY_OTEL=off')
        self.assertEqual(self.run_it(), (0, '')); self.nothing_written()

    def test_an_environment_property_that_does_not_parse_gives_the_unit_name(self):
        self.unit('agent-mail.service', Environment='NOBBY_AGENT="unterminated')
        self.assertEqual(self.run_it(), (0, '')); self.assertEqual(self.entry()['NOBBY_AGENT'], 'mail')

    def test_the_times_are_the_execmain_timestamps_when_the_unit_still_has_the_invocation_id(self):
        mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        self.unit('agent-mail.service', InvocationID=RUN, ExecMainStartTimestampMonotonic=mono - 7_000_000, ExecMainExitTimestampMonotonic=mono - 2_000_000)
        self.journal_has(1, 2)                                     # not used: the unit still has this invocation
        self.assertEqual(self.run_it(), (0, ''))
        self.assertAlmostEqual(float(self.entry()['NOBBY_DURATION_MS']), 5000, delta=50)
        self.assertFalse([l for l in self.ran() if l.startswith('journalctl')])

    def test_the_times_are_pid_1s_journal_entries_when_the_unit_has_another_invocation_id_or_is_unloaded(self):
        for invocation, properties in (('a' * 32, {'InvocationID': 'f' * 32, 'ExecMainStartTimestampMonotonic': 5, 'ExecMainExitTimestampMonotonic': 6}), ('b' * 32, {})):
            self.unit('agent-mail.service', **properties)
            self.journal_has(1_800_000_000_000_000, 1_800_000_000_250_000, 1_800_000_003_000_000)
            self.assertEqual(self.run_it(environ=monitor(MONITOR_INVOCATION_ID=invocation)), (0, ''))
            e = self.entry()
            self.assertEqual((e['NOBBY_START_NS'], e['NOBBY_END_NS']), ('1800000000000000000', '1800000003000000000'), properties)
            asked = [l for l in self.ran() if l.startswith('journalctl')][-1]
            self.assertIn('_PID=1', asked); self.assertIn(f'INVOCATION_ID={invocation}', asked)

    def test_with_neither_the_start_and_end_are_now(self):
        before = time.time_ns(); self.assertEqual(self.run_it(), (0, '')); e = self.entry()
        self.assertEqual(e['NOBBY_START_NS'], e['NOBBY_END_NS']); self.assertGreaterEqual(int(e['NOBBY_START_NS']), before)

    def test_a_transient_unit_of_nobby_run_is_asked_for_the_times_and_the_agents_unit_for_the_name(self):
        self.unit('agent-mail.service', Environment='NOBBY_AGENT=mail-from-its-unit', InvocationID='e' * 32)
        mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        self.unit('agent-mail.run-0123456789abcdef.service', InvocationID=RUN, ExecMainStartTimestampMonotonic=mono - 3_000_000, ExecMainExitTimestampMonotonic=mono - 1_000_000)
        self.assertEqual(self.run_it(unit='agent-mail.run-0123456789abcdef.service', environ=monitor(unit='agent-mail.run-0123456789abcdef.service')), (0, ''))
        e = self.entry()
        self.assertEqual(e['NOBBY_AGENT'], 'mail-from-its-unit'); self.assertAlmostEqual(float(e['NOBBY_DURATION_MS']), 2000, delta=50)

    def test_the_name_of_the_transient_unit_of_nobby_run_gives_the_agents_unit_name_and_the_trigger_manual(self):
        self.unit('agent-mail.service', Environment='NOBBY_AGENT=mail-from-its-unit', InvocationID='e' * 32)
        self.assertEqual(self.run_it(unit='agent-mail.run-0123456789abcdef.service', environ=monitor(unit='agent-mail.run-0123456789abcdef.service')), (0, ''))
        e = self.entry()
        self.assertEqual((e['NOBBY_AGENT'], e['SPAN_NOBBY_UNIT'], e['NOBBY_TRACE_ID'], e['SPAN_NOBBY_RUN_TRIGGER']),
                         ('mail-from-its-unit', 'agent-mail.service', RUN, 'manual'))

    def test_a_run_of_the_agents_own_unit_has_no_trigger_attribute(self):
        self.assertEqual(self.run_it(), (0, ''))
        self.assertNotIn('SPAN_NOBBY_RUN_TRIGGER', self.entry())

    def test_the_transient_unit_of_nobby_run_with_another_command_sends_no_span(self):
        unit = 'agent-mail.cmd-0123456789abcdef.service'
        self.assertEqual(self.run_it(unit=unit, environ=monitor(unit=unit)), (0, ''))
        self.nothing_written()

    def test_an_instance_name_that_is_no_unit_name_sends_no_span(self):
        for unit in ('agent-mail.service.run-', 'agent-mail.service.run-0123456789abcdef', 'agent-mail.service.other',
                     'mail.run-0123456789abcdef.service', 'agent-mail.run-0123456789abcdef'):
            self.assertEqual(self.run_it(unit=unit, environ=monitor(unit='run-p77-i78.service')), (0, ''), unit)
        self.nothing_written()

    def test_a_unit_whose_name_only_resembles_a_manual_run_is_an_agent_unit_of_that_whole_name(self):
        unit = 'agent-a.run-0123.service'
        self.assertEqual(self.run_it(unit=unit, environ=monitor(unit=unit)), (0, ''))
        e = self.entry()
        self.assertEqual(e['SPAN_NOBBY_UNIT'], unit); self.assertNotIn('SPAN_NOBBY_RUN_TRIGGER', e)

    def test_no_socket_and_nothing_on_the_tcp_port_sends_nothing_logs_nothing_and_exits_0(self):
        self.proxy.close()
        self.assertEqual(self.run_it(), (0, ''))

    def test_no_socket_and_another_program_on_the_tcp_port_sends_the_run_span_there_without_nobby_source(self):
        got = self.other_program(); self.proxy.close()
        self.assertEqual(self.run_it(), (0, ''))
        self.assertEqual([path for path, _ in got], ['/v1/traces'])
        sent = got[0][1]
        self.assertEqual((the(sent)['name'], the(sent)['traceId'], the(sent)['spanId'], the(sent).get('parentSpanId')), ('invoke_agent mail', RUN, RUN[:16], None))
        self.assertNotIn(tp.SOURCE, attrs(sent)); self.assertEqual(attrs(sent)['gen_ai.agent.name'], 'mail')
        self.assertEqual(set(attrs(doc())) - set(attrs(sent)), {tp.SOURCE})          # every other attribute is sent

    def test_a_socket_file_nothing_listens_on_also_sends_the_run_span_to_the_tcp_port(self):
        got = self.other_program(); self.proxy.close()
        left = socket.socket(socket.AF_UNIX); left.bind(self.path); left.close(); self.addCleanup(os.unlink, self.path)
        self.assertEqual(self.run_it(), (0, '')); self.assertEqual(len(got), 1)

    def test_with_the_telemetry_proxy_on_the_socket_nothing_is_sent_to_the_tcp_port(self):
        got = self.other_program()
        self.assertEqual(self.run_it(), (0, '')); self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')
        self.assertEqual(got, [])

    def test_a_run_span_the_other_program_does_not_accept_is_logged_and_the_exit_status_is_0(self):
        self.other_program(status=500); self.proxy.close()
        status, said = self.run_it()
        self.assertEqual(status, 0); self.assertIn(f'the program on 127.0.0.1:{rs.TCP[1]} did not accept the run span (HTTP 500)', said)

    def test_the_tcp_address_is_the_one_the_telemetry_proxy_listens_on(self):
        self.addCleanup(setattr, rs, 'TCP', rs.TCP)
        import importlib; self.assertEqual(importlib.reload(rs).TCP, ('127.0.0.1', 4318))

    def test_without_source_removes_only_nobby_source_and_leaves_the_request_it_was_given_unchanged(self):
        d = doc(); before = json.dumps(d)
        self.assertNotIn(tp.SOURCE, attrs(rs.without_source(d))); self.assertEqual(json.dumps(d), before)

    def test_a_span_the_proxy_does_not_accept_is_logged_and_the_exit_status_is_0(self):
        self.proxy.trusted = ()
        status, said = self.run_it()
        self.assertEqual(status, 0); self.assertIn('did not accept the run span', said)

    def test_wrong_arguments_missing_monitor_variables_and_any_exception_exit_0_with_no_span(self):
        self.assertEqual(self.run_it(unit=None)[0], 0)
        self.assertEqual(self.run_it(environ={})[0], 0)
        self.assertEqual(self.run_it(environ=monitor(unit='not a unit'))[0], 0)
        self.assertEqual(self.run_it(unit='other.service')[0], 0)
        was = rs.settings; self.addCleanup(setattr, rs, 'settings', was); rs.settings = lambda unit: 1 / 0
        status, said = self.run_it()
        self.assertEqual(status, 0); self.assertIn('ZeroDivisionError', said)
        self.nothing_written()

def execstart(*words, program='/usr/libexec/nobby-agents-harness/sandbox'):
    """The ExecStart property as `systemctl show` prints it."""
    argv = ' '.join((program,) + words)
    return f'{{ path={program} ; argv[]={argv} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }}'

class Decision5(Programs):
    """Decision 5 of docs/design/run-span.md: what the harness and systemd know about the run."""
    def setUp(self):
        super().setUp()
        self.hosts = tempfile.mkdtemp(dir=TOP)
        was = rs.HOSTS; self.addCleanup(setattr, rs, 'HOSTS', was); rs.HOSTS = self.hosts
    def allowlist(self, agent, text):
        with open(os.path.join(self.hosts, f'{agent}.conf'), 'w') as f: f.write(text)
    def about(self, given=None, held=None, unit='agent-mail.service', **described):
        """rs.about() for a unit whose command is ExecStart, in the form `systemctl show` prints. Such a unit has a timer and Restart=no unless stated."""
        found = systemd_mock.commands_of(described.pop('ExecStart', None))
        if found is not None: described = {'TriggeredBy': 'agent-mail.timer', 'Restart': 'no', **described}
        return dict(rs.about(unit, given or {}, described, held or {}, found=found))

    def test_the_harness_version_and_the_unit_name_are_always_sent(self):
        from nobby_harness import __version__
        self.assertEqual(self.about(), {'nobby.version': __version__, 'nobby.unit': 'agent-mail.service'})

    def test_the_kind_is_nobby_agent_kind_and_is_omitted_when_not_set_or_not_a_kind_name(self):
        self.assertEqual(self.about({'NOBBY_AGENT_KIND': 'hermes'})['nobby.agent.kind'], 'hermes')
        for value in ('', 'Has Spaces', 'x' * 65, '../etc'):
            self.assertNotIn('nobby.agent.kind', self.about({'NOBBY_AGENT_KIND': value}), value)

    def test_the_mode_is_daemon_for_the_sandbox_option_and_scheduled_without_it(self):
        self.assertEqual(self.about(ExecStart=execstart('--daemon', '--', '/usr/bin/agent'))['nobby.agent.mode'], 'daemon')
        self.assertEqual(self.about(ExecStart=execstart('--stays-up', '--', '/usr/bin/agent'))['nobby.agent.mode'], 'daemon')      # the option's name before 0.8.3
        self.assertEqual(self.about(ExecStart=execstart('--long-running', '--', '/usr/bin/agent'))['nobby.agent.mode'], 'daemon')  # its name in 0.8.3 to 0.8.4.1
        self.assertEqual(self.about(ExecStart=execstart('--ro', '/srv/code', '--', '/usr/bin/agent'))['nobby.agent.mode'], 'scheduled')

    def test_a_unit_that_runs_no_sandbox_has_its_mode_from_what_starts_it_and_no_model_service(self):
        own = execstart('--daemon', '--model', 'local', program='/usr/bin/agent')            # the options are the program's own
        got = self.about(ExecStart=own)
        self.assertEqual(got['nobby.agent.mode'], 'scheduled'); self.assertNotIn('nobby.model.service', got)
        self.assertEqual(self.about(ExecStart=own, TriggeredBy='', Restart='always')['nobby.agent.mode'], 'daemon')      # issue 119
        self.assertEqual(self.about(ExecStart=own, TriggeredBy='agent-mail.path')['nobby.agent.mode'], 'triggered')
        self.assertEqual(self.about(ExecStart=own, TriggeredBy='')['nobby.agent.mode'], 'manual')

    def test_the_mode_is_omitted_when_systemd_gave_no_commands_or_no_property_for_it(self):
        self.assertNotIn('nobby.agent.mode', self.about())                                   # busctl gave no commands
        self.assertNotIn('nobby.agent.mode', self.about(TriggeredBy='agent-mail.timer', Restart='no'))
        for absent in ('TriggeredBy', 'Restart'):
            described = {'TriggeredBy': 'agent-mail.timer', 'Restart': 'no'}; del described[absent]
            got = dict(rs.about('agent-mail.service', {}, described, {}, found=[['/usr/libexec/nobby-agents-harness/sandbox', '--model', 'local', '--', 'a']]))
            self.assertNotIn('nobby.agent.mode', got, absent); self.assertEqual(got['nobby.model.service'], 'local')

    def test_an_argument_with_a_space_is_one_argument(self):
        found = [['/usr/libexec/nobby-agents-harness/sandbox', '--ro', '/srv/two words --daemon', '--', '/usr/bin/agent']]
        got = dict(rs.about('agent-mail.service', {}, {'TriggeredBy': 'agent-mail.timer', 'Restart': 'no'}, {}, found=found))
        self.assertEqual(got['nobby.agent.mode'], 'scheduled')                               # `systemctl show` printed --daemon as a word of its own

    def test_an_option_after_the_double_dash_is_the_agents_own_and_is_not_read(self):
        got = self.about(ExecStart=execstart('--', '/usr/bin/agent', '--daemon', '--model', 'theirs'))
        self.assertEqual(got['nobby.agent.mode'], 'scheduled'); self.assertNotIn('nobby.model.service', got)

    def test_the_model_service_is_each_name_given_with_model_joined_with_commas(self):
        self.assertEqual(self.about(ExecStart=execstart('--model', 'local', '--', 'a'))['nobby.model.service'], 'local')
        self.assertEqual(self.about(ExecStart=execstart('--model', 'local', '--ro', '/x', '--model', 'hosted', '--', 'a'))['nobby.model.service'], 'local,hosted')
        self.assertNotIn('nobby.model.service', self.about(ExecStart=execstart('--ro', '/x', '--', 'a')))

    def test_limited_is_whether_the_units_ipaddressdeny_property_is_not_empty(self):
        self.assertIs(self.about(IPAddressDeny='::/0 0.0.0.0/0')['nobby.network.limited'], True)
        self.assertIs(self.about(IPAddressDeny='')['nobby.network.limited'], False)
        self.assertNotIn('nobby.network.limited', self.about())                              # systemctl did not report the property

    def test_allowed_hosts_is_the_number_of_entries_in_the_agents_egress_allowlist(self):
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames = api.example.com *.mail.example.com:993\n')
        self.assertEqual(self.about(IPAddressDeny='::/0 0.0.0.0/0')['nobby.network.allowed_hosts'], 2)
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames =\n')
        self.assertEqual(self.about(IPAddressDeny='::/0 0.0.0.0/0')['nobby.network.allowed_hosts'], 0)

    def test_allowed_hosts_is_omitted_when_not_limited_with_no_file_an_unparsable_file_or_a_watch_in_effect(self):
        self.assertNotIn('nobby.network.allowed_hosts', self.about(IPAddressDeny='::/0 0.0.0.0/0'))          # no file
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames = api.example.com\n')
        self.assertNotIn('nobby.network.allowed_hosts', self.about(IPAddressDeny=''))                        # a file, and the unit is not limited
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames = api.example.com\nwatch = %d\n' % (time.time() + 3600))
        self.assertNotIn('nobby.network.allowed_hosts', self.about(IPAddressDeny='::/0 0.0.0.0/0'))          # every host is allowed until then
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames = api.example.com\nwatch = %d\n' % (time.time() - 3600))
        self.assertEqual(self.about(IPAddressDeny='::/0 0.0.0.0/0')['nobby.network.allowed_hosts'], 1)       # the watch has ended
        self.allowlist('mail', 'not a settings file')
        self.assertNotIn('nobby.network.allowed_hosts', self.about(IPAddressDeny='::/0 0.0.0.0/0'))

    def test_the_allowlist_is_read_from_etc_nobby_agents_hosts_and_not_from_a_directory_the_environment_names(self):
        import importlib
        elsewhere = tempfile.mkdtemp(dir=TOP); os.makedirs(os.path.join(elsewhere, 'hosts'))
        with open(os.path.join(elsewhere, 'hosts', 'mail.conf'), 'w') as f: f.write('[hosts]\naddress = 127.0.0.9\nnames = a.example.com b.example.com c.example.com\n')
        was = os.environ.get('NOBBY_AGENTS_ETC'); self.addCleanup(os.environ.__setitem__, 'NOBBY_AGENTS_ETC', was); os.environ['NOBBY_AGENTS_ETC'] = elsewhere
        self.assertNotIn('nobby.network.allowed_hosts', self.about(IPAddressDeny='::/0 0.0.0.0/0'))
        fresh = importlib.reload(rs)
        try: self.assertEqual(fresh.HOSTS, '/etc/nobby-agents/hosts')
        finally: fresh.SYSTEMCTL, fresh.JOURNALCTL = os.path.join(self.dir, 'systemctl'), os.path.join(self.dir, 'journalctl')

    def test_memory_max_is_the_limit_in_bytes_and_is_omitted_for_infinity(self):
        self.assertEqual(self.about(MemoryMax='2147483648')['nobby.memory.max'], 2147483648)
        for value in ('infinity', '', str(2 ** 64 - 1)): self.assertNotIn('nobby.memory.max', self.about(MemoryMax=value), value)

    def test_process_owner_is_the_units_user_and_root_when_it_has_none(self):
        self.assertEqual(self.about(User='nobby-agents')['process.owner'], 'nobby-agents')
        self.assertEqual(self.about(User='')['process.owner'], 'root')
        self.assertNotIn('process.owner', self.about())                                      # systemctl did not report the property

    def test_memory_peak_cpu_time_and_restarts_are_sent_when_the_unit_still_has_the_invocation_id(self):
        self.unit('agent-mail.service', InvocationID=RUN, MemoryPeak='62914560', CPUUsageNSec='1500000000', NRestarts='0', User='nobby-agents')
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry()
        self.assertEqual((e['SPAN_NOBBY_MEMORY_PEAK'], e['SPAN_NOBBY_CPU_TIME'], e['SPAN_NOBBY_RESTARTS']), ('62914560', '1.5', '0'))

    def test_they_are_omitted_when_the_unit_has_another_invocation_id_and_its_settings_are_still_sent(self):
        self.unit('agent-mail.service', InvocationID='e' * 32, MemoryPeak='62914560', CPUUsageNSec='1500000000', NRestarts='3', MemoryMax='209715200', User='nobby-agents')
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry()
        for field in ('SPAN_NOBBY_MEMORY_PEAK', 'SPAN_NOBBY_CPU_TIME', 'SPAN_NOBBY_RESTARTS'): self.assertNotIn(field, e)
        self.assertEqual((e['SPAN_NOBBY_MEMORY_MAX'], e['SPAN_PROCESS_OWNER']), ('209715200', 'nobby-agents'))

    def test_a_counter_systemd_has_no_value_for_is_omitted(self):
        self.unit('agent-mail.service', InvocationID=RUN, MemoryPeak='[not set]', CPUUsageNSec=str(2 ** 64 - 1), NRestarts='2')
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry()
        self.assertNotIn('SPAN_NOBBY_MEMORY_PEAK', e); self.assertNotIn('SPAN_NOBBY_CPU_TIME', e); self.assertEqual(e['SPAN_NOBBY_RESTARTS'], '2')

    def test_a_unit_with_the_invocation_id_and_no_execmain_timestamps_takes_its_times_from_the_journal(self):
        self.unit('agent-mail.service', InvocationID=RUN, NRestarts='0', MemoryPeak='4096')
        self.journal_has(NOW // 1000, NOW // 1000 + 2_000_000)
        self.assertEqual(self.run_it(), (0, ''))
        self.assertAlmostEqual(float(self.entry()['NOBBY_DURATION_MS']), 2000, delta=1)

    def test_the_run_span_in_the_journal_has_the_units_settings_with_their_types(self):
        self.allowlist('mail', '[hosts]\naddress = 127.0.0.9\nnames = api.example.com\n')
        self.unit('agent-mail.service', InvocationID=RUN, Environment='NOBBY_AGENT=mail NOBBY_AGENT_KIND=hermes', User='nobby-agents', MemoryMax='2147483648',
                  IPAddressDeny='::/0 0.0.0.0/0', ExecStart=execstart('--daemon', '--model', 'local', '--', '/usr/bin/agent'))
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry()
        self.assertEqual({k: e[k] for k in e if k.startswith('SPAN_NOBBY_') and k != 'SPAN_NOBBY_SOURCE' or k == 'SPAN_PROCESS_OWNER'},
                         {'SPAN_NOBBY_RUN_ID': e['NOBBY_TRACE_ID'], 'SPAN_NOBBY_VERSION': rs.__version__, 'SPAN_NOBBY_UNIT': 'agent-mail.service', 'SPAN_NOBBY_AGENT_KIND': 'hermes', 'SPAN_NOBBY_AGENT_MODE': 'daemon',
                          'SPAN_NOBBY_MODEL_SERVICE': 'local', 'SPAN_NOBBY_NETWORK_LIMITED': 'true', 'SPAN_NOBBY_NETWORK_ALLOWED_HOSTS': '1', 'SPAN_NOBBY_MEMORY_MAX': '2147483648',
                          'SPAN_PROCESS_OWNER': 'nobby-agents', 'SPAN_NOBBY_SETTINGS_KIND': 'loaded_after_run'})
        self.assertEqual(e['NOBBY_SOURCE'], 'harness')

    def test_the_values_are_otlp_bool_int_double_and_string(self):
        d = rs.span('agent-mail.service', monitor(), {}, NOW, NOW + 1, [('a.bool', True), ('a.int', 7), ('a.double', 1.5), ('a.string', 'x')])
        got = {a['key']: a['value'] for a in the(d)['attributes']}
        self.assertEqual((got['a.bool'], got['a.int'], got['a.double'], got['a.string']), ({'boolValue': True}, {'intValue': '7'}, {'doubleValue': 1.5}, {'stringValue': 'x'}))

    def test_a_transient_unit_of_nobby_run_gives_the_counters_and_the_agents_unit_gives_the_settings(self):
        self.unit('agent-mail.service', InvocationID='e' * 32, MemoryPeak='1', NRestarts='9', MemoryMax='209715200', User='nobby-agents')
        self.unit('agent-mail.run-0123456789abcdef.service', InvocationID=RUN, MemoryPeak='8192', NRestarts='0', MemoryMax='1', User='other')
        self.assertEqual(self.run_it(unit='agent-mail.run-0123456789abcdef.service', environ=monitor(unit='agent-mail.run-0123456789abcdef.service')), (0, ''))
        e = self.entry()
        self.assertEqual((e['SPAN_NOBBY_MEMORY_PEAK'], e['SPAN_NOBBY_RESTARTS'], e['SPAN_NOBBY_MEMORY_MAX'], e['SPAN_PROCESS_OWNER'], e['SPAN_NOBBY_UNIT']),
                         ('8192', '0', '209715200', 'nobby-agents', 'agent-mail.service'))

    def test_a_failure_to_read_them_still_sends_the_run_span_and_exits_0(self):
        was = rs.about; self.addCleanup(setattr, rs, 'about', was); rs.about = lambda *a: 1 / 0
        self.assertEqual(self.run_it(), (0, ''))
        e = self.entry()
        self.assertEqual(e['NOBBY_AGENT'], 'mail'); self.assertNotIn('SPAN_NOBBY_VERSION', e)

class TheStartRecord(Programs):
    """Step 7 of docs/design/agent-configuration.md: the settings on the run span are those of the start record of
    the invocation, when there is one."""
    BEGAN = 5_000_000

    def setUp(self):
        super().setUp()
        was = rs.HOSTS; self.addCleanup(setattr, rs, 'HOSTS', was); rs.HOSTS = tempfile.mkdtemp(dir=TOP)

    JOB = 1849                                                 # the job that started the invocation RUN

    def record(self, unit='agent-mail.service', at=None, realtime=1800000000.0, job=JOB, **rec):
        from nobby_harness import start_record
        given = {'version': 2, 'unit': unit, 'job': job, 'at': {'monotonic_usec': self.BEGAN - 6000 if at is None else at, 'realtime': realtime},
                 'command': [['/usr/libexec/nobby-agents-harness/sandbox', '--model', 'early', '--', '/usr/bin/agent']], 'triggered_by': ['agent-mail.timer'], 'restart': 'no',
                 'user': 'at-start', 'memory_max': 1073741824, 'ip_address_deny': ['0.0.0.0/0', '::/0'], **rec}
        return start_record.write(self.runs, unit, given)

    def now(self, **more):
        """What systemd holds after the run: other settings than those of the start."""
        self.unit('agent-mail.service', InvocationID=RUN, InactiveExitTimestampMonotonic=str(self.BEGAN), Environment='NOBBY_AGENT=mail NOBBY_AGENT_KIND=hermes', User='after-run',
                  MemoryMax='2147483648', IPAddressDeny='', ExecStart=execstart('--daemon', '--model', 'late', '--', '/usr/bin/agent'), **more)

    def settings(self):
        e = self.entry()
        return {k: e[k] for k in ('SPAN_NOBBY_SETTINGS_KIND', 'SPAN_NOBBY_AGENT_MODE', 'SPAN_NOBBY_MODEL_SERVICE', 'SPAN_NOBBY_NETWORK_LIMITED', 'SPAN_NOBBY_MEMORY_MAX', 'SPAN_PROCESS_OWNER', 'SPAN_NOBBY_AGENT_KIND') if k in e}

    def test_the_settings_are_those_the_invocation_started_with_and_not_those_loaded_after_the_run(self):
        self.record(); self.now(); self.journal_has(job=self.JOB)
        self.assertEqual(self.run_it(), (0, ''))
        self.assertEqual(self.settings(), {'SPAN_NOBBY_SETTINGS_KIND': 'started', 'SPAN_NOBBY_AGENT_MODE': 'scheduled', 'SPAN_NOBBY_MODEL_SERVICE': 'early', 'SPAN_NOBBY_NETWORK_LIMITED': 'true',
                                           'SPAN_NOBBY_MEMORY_MAX': '1073741824', 'SPAN_PROCESS_OWNER': 'at-start', 'SPAN_NOBBY_AGENT_KIND': 'hermes'})
        self.assertEqual([l for l in self.ran() if l.startswith('journalctl')], [f'journalctl -q -b --no-pager -o json --output-fields=JOB_ID _PID=1 JOB_TYPE=start INVOCATION_ID={RUN}'])

    def test_with_no_start_record_they_are_read_after_the_run_and_the_span_says_so(self):
        self.now(); self.journal_has(job=self.JOB)
        self.assertEqual(self.run_it(), (0, ''))
        self.assertEqual(self.settings(), {'SPAN_NOBBY_SETTINGS_KIND': 'loaded_after_run', 'SPAN_NOBBY_AGENT_MODE': 'daemon', 'SPAN_NOBBY_MODEL_SERVICE': 'late', 'SPAN_NOBBY_NETWORK_LIMITED': 'false',
                                           'SPAN_NOBBY_MEMORY_MAX': '2147483648', 'SPAN_PROCESS_OWNER': 'after-run', 'SPAN_NOBBY_AGENT_KIND': 'hermes'})
        self.assertFalse([l for l in self.ran() if l.startswith('journalctl')])          # a unit with no record: the journal is not asked

    def test_the_record_is_the_one_of_the_job_that_started_the_invocation_whatever_the_times(self):
        self.record(at=self.BEGAN - 9000, job=7, user='first'); self.record(at=self.BEGAN - 6000, job=8, user='second'); self.record(at=self.BEGAN + 4000, job=9, user='of-a-later-start')
        self.now()
        for job, user in ((7, 'first'), (9, 'of-a-later-start'), (8, 'second')):
            self.journal_has(job=job); self.assertEqual(rs.started_with('agent-mail.service', RUN)['user'], user)
        self.run_it(); self.assertEqual(self.settings()['SPAN_PROCESS_OWNER'], 'second')

    def test_a_run_whose_record_was_not_written_does_not_get_the_record_of_the_run_before(self):
        self.record(job=7, user='of-the-run-before'); self.now(); self.journal_has(job=8); self.run_it()
        got = self.settings()
        self.assertEqual((got['SPAN_NOBBY_SETTINGS_KIND'], got['SPAN_PROCESS_OWNER']), ('loaded_after_run', 'after-run'))

    def test_after_an_automatic_restart_the_record_is_that_of_the_restart(self):
        # InactiveExitTimestampMonotonic is of the moment systemd scheduled the restart, before the record of the restart was written
        self.record(at=self.BEGAN - 1_000_000, job=2587, user='first-start'); self.record(at=self.BEGAN + 1_290_000, job=2588, user='the-restart')
        self.now(NRestarts='1'); self.journal_has(job=2588); self.run_it()
        self.assertEqual(self.settings()['SPAN_PROCESS_OWNER'], 'the-restart')

    def test_for_a_unit_that_no_longer_holds_the_invocation_the_record_is_found_the_same_way(self):
        self.record(job=7, user='earlier-run'); self.record(at=200, job=8, user='this-run'); self.record(at=300, job=9, user='later-run')
        self.now(); self.unit('agent-mail.service', InvocationID='f' * 32, Environment='NOBBY_AGENT=mail', User='after-run')      # it has restarted
        self.journal_has(1800000001_000000, 1800000009_000000, job=8)
        self.assertEqual(self.run_it(), (0, ''))
        got = self.settings()
        self.assertEqual((got['SPAN_NOBBY_SETTINGS_KIND'], got['SPAN_PROCESS_OWNER']), ('started', 'this-run'))

    def test_when_the_journal_has_no_entry_of_the_start_no_record_is_taken(self):
        self.record(); self.now()
        for entries in ((), (1800000001_000000,)):                                           # no entry; an entry with no job ID
            self.journal_has(*entries); self.assertIsNone(rs.started_with('agent-mail.service', RUN))
        self.run_it(); self.assertEqual(self.settings()['SPAN_NOBBY_SETTINGS_KIND'], 'loaded_after_run')
        self.assertIn('journalctl --sync', self.ran())                                       # it asked the journal to write what it holds, and read once more

    def test_a_record_that_cannot_be_read_or_is_of_another_unit_is_not_used(self):
        self.journal_has(job=self.JOB)
        for text in ('not json', '{"unit": "agent-other.service", "user": "other", "job": %d}' % self.JOB, '[]'):
            os.makedirs(os.path.join(self.runs, 'agent-mail.service'), exist_ok=True)
            with open(os.path.join(self.runs, 'agent-mail.service', f'{1:020d}.json'), 'w') as f: f.write(text)
            self.assertIsNone(rs.started_with('agent-mail.service', RUN), text)
        self.now(); self.assertEqual(self.run_it(), (0, ''))
        self.assertEqual(self.settings()['SPAN_PROCESS_OWNER'], 'after-run')

    def test_a_record_with_no_limit_no_filter_and_no_sandbox(self):
        self.record(command=[['/usr/bin/some-program']], triggered_by=[], restart='always', user='', memory_max='infinity', ip_address_deny=[]); self.now(); self.journal_has(job=self.JOB); self.run_it()
        self.assertEqual(self.settings(), {'SPAN_NOBBY_SETTINGS_KIND': 'started', 'SPAN_NOBBY_AGENT_MODE': 'daemon', 'SPAN_NOBBY_NETWORK_LIMITED': 'false', 'SPAN_PROCESS_OWNER': 'root',
                                           'SPAN_NOBBY_AGENT_KIND': 'hermes'})

    def test_a_run_by_nobby_run_has_the_settings_read_after_the_run_and_its_transient_units_records_are_deleted(self):
        run = 'agent-mail.run-0123456789abcdef.service'
        self.record(unit=run, user='of-the-transient-unit'); self.record(user='of-the-agents-unit'); self.now(); self.unit(run, InvocationID=RUN)
        self.assertEqual(self.run_it(run, monitor(unit=run)), (0, ''))
        got = self.settings()
        self.assertEqual((got['SPAN_NOBBY_SETTINGS_KIND'], got['SPAN_PROCESS_OWNER']), ('loaded_after_run', 'after-run'))
        self.assertEqual(os.listdir(self.runs), ['agent-mail.service'])

    def test_the_records_of_the_transient_unit_of_a_command_are_deleted_and_nothing_is_sent(self):
        command = 'agent-mail.cmd-0123456789abcdef.service'
        self.record(unit=command); self.record()
        self.assertEqual(self.run_it(command, monitor(unit=command)), (0, '')); self.nothing_written()
        self.assertEqual(os.listdir(self.runs), ['agent-mail.service'])

    def test_the_records_of_an_agents_own_unit_are_never_deleted(self):
        self.record(); self.unit('agent-mail.service', InvocationID=RUN, Environment='NOBBY_OTEL=off')
        self.assertEqual(self.run_it(), (0, ''))
        self.assertEqual(len(os.listdir(os.path.join(self.runs, 'agent-mail.service'))), 1)
        self.now(); self.run_it(); self.entry()
        self.assertEqual(len(os.listdir(os.path.join(self.runs, 'agent-mail.service'))), 1)


class Issue47(Programs):
    """Issue #47: run-span must not take a program or a setting from the environment it is started with."""
    def test_every_program_is_run_by_absolute_path_with_an_empty_environment(self):
        calls = []
        real = subprocess.run
        def run(argv, **kw): calls.append((list(argv), kw.get('env'))); return real(argv, **kw)
        self.addCleanup(setattr, subprocess, 'run', real); subprocess.run = run
        self.unit('agent-mail.service', InvocationID='f' * 32)      # so that journalctl is run too
        self.assertEqual(self.run_it(), (0, '')); self.entry()
        self.assertEqual(sorted({os.path.basename(argv[0]) for argv, env in calls}), ['journalctl', 'systemctl'])
        for argv, env in calls:
            self.assertTrue(os.path.isabs(argv[0]), argv); self.assertEqual(env, {}, argv)
        with open(os.path.join(self.dir, 'environment')) as f: passed = {l.split('=', 1)[0] for l in f.read().splitlines()}
        self.assertFalse(passed & {'PATH', 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'NOBBY_AGENT', 'E47_MARKER'}, passed)

    def test_the_programs_it_runs_are_usr_bin_systemctl_and_usr_bin_journalctl(self):
        import importlib
        fresh = importlib.reload(rs)
        try: self.assertEqual((fresh.SYSTEMCTL, fresh.JOURNALCTL), ('/usr/bin/systemctl', '/usr/bin/journalctl'))
        finally: fresh.SYSTEMCTL, fresh.JOURNALCTL = os.path.join(self.dir, 'systemctl'), os.path.join(self.dir, 'journalctl')

    def test_a_systemctl_and_a_journalctl_first_on_path_are_not_run(self):
        hostile = tempfile.mkdtemp(dir=TOP)
        for name in ('systemctl', 'journalctl', 'python3', 'sh', 'env'):
            with open(os.path.join(hostile, name), 'w') as f: f.write(f'#!/bin/sh\necho ran >> "{hostile}/proof"\n')
            os.chmod(os.path.join(hostile, name), 0o755)
        was = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(was)))
        os.environ.update({'PATH': f'{hostile}:{was.get("PATH", "")}', 'LD_PRELOAD': os.path.join(hostile, 'absent.so'), **monitor()})
        self.unit('agent-mail.service', InvocationID='f' * 32)
        self.assertEqual(rs.main(['agent-mail.service'], None, io.StringIO()), 0)          # environ=None: the real os.environ
        self.assertEqual(self.entry()['NOBBY_AGENT'], 'mail')
        self.assertFalse(os.path.exists(os.path.join(hostile, 'proof')))
        self.assertTrue(self.ran())                                                         # the mocks at their absolute paths were run

    def test_only_the_monitor_variables_are_read_from_the_process_environment(self):
        read = []
        class Watched(dict):
            def get(self, key, default=None): read.append(key); return super().get(key, default)
            def __getitem__(self, key): read.append(key); return super().__getitem__(key)
            def __contains__(self, key): read.append(key); return super().__contains__(key)
        environ = Watched(monitor(), NOBBY_AGENT='renamed-by-the-agent', NOBBY_OTEL='off', NOBBY_OTEL_SERVICE='other', PATH='/nonexistent')
        self.assertEqual(self.run_it(environ=environ), (0, ''))
        e = self.entry()
        self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_SERVICE']), ('mail', 'agents'))        # not renamed, not off, not `other`
        self.assertEqual(sorted(set(read)), sorted(rs.MONITOR))

    def test_the_source_reads_os_environ_once_and_no_nobby_variable_from_it(self):
        with open(os.path.join(REPO, 'nobby_harness', 'run_span.py')) as f: code = f.read().split('"""', 2)[2]
        self.assertEqual(code.count('os.environ'), 1); self.assertNotIn('os.getenv', code)
        self.assertFalse(re.findall(r'environ(?:\.get\(|\[)\s*[\'"]NOBBY_', code))
        self.assertFalse(re.findall(r'subprocess\.\w+\(\s*\[\s*[\'"](?!/)', code))          # no argv[0] that is a bare program name

class ThePackage(unittest.TestCase):
    def lines(self, *path):
        with open(os.path.join(REPO, *path)) as f: return [l.rstrip('\n') for l in f if not l.startswith('#')]

    def test_the_drop_in_starts_one_template_unit_for_each_dependency_type_and_runs_no_command(self):
        self.assertEqual(self.lines('units', 'agent-.service.d', '10-nobby-run-span.conf'),
                         ['[Unit]', 'OnSuccess=nobby-run-span-success@%n.service', 'OnFailure=nobby-run-span-failure@%n.service',
                          '', '[Service]', 'Environment=NOBBY_RUN_SPAN=1'])

    def test_no_unit_of_the_package_and_not_nobby_run_start_a_command_in_an_agent_units_environment(self):
        for d, _, files in os.walk(os.path.join(REPO, 'units')):
            for name in files:
                if name.startswith('agent-') or os.path.basename(d).startswith('agent-'):
                    self.assertFalse([l for l in self.lines(d, name) if l.startswith('Exec')], name)
        self.assertNotIn('ExecStopPost', '\n'.join(self.lines('libexec', 'run-agent')))

    def test_nobby_run_names_no_handler_itself_and_gives_its_transient_unit_a_name_of_its_own(self):
        # Issue #58: systemd sets the MONITOR_ variables only when one unit names a template unit
        # instance as its handler. The drop-in names it for the transient unit, by that unit's own name.
        code = '\n'.join(l for l in self.lines('libexec', 'run-agent') if not l.lstrip().startswith('#'))
        self.assertNotIn('OnSuccess', code); self.assertNotIn('OnFailure', code); self.assertNotIn('nobby-run-span-', code)
        self.assertIn('unit=(--unit "${name%.service}.run-$run.service"); span=1', code)
        self.assertIn('unit=(--unit "${name%.service}.cmd-$run.service")', code)

    def test_the_two_template_units_differ_only_in_comments_and_run_run_span_with_the_instance_name(self):
        ok, failed = self.lines('units', 'nobby-run-span-success@.service'), self.lines('units', 'nobby-run-span-failure@.service')
        self.assertEqual(ok, failed)
        self.assertIn('ExecStart=/usr/libexec/nobby-agents-harness/run-span %i', ok)
        self.assertFalse([l for l in ok if l.startswith(('Environment', 'PassEnvironment', 'User=', 'ExecStartPre', 'ExecStopPost'))])
        for need in ('Type=oneshot', 'StartLimitIntervalSec=0', 'CollectMode=inactive-or-failed', 'NoNewPrivileges=yes', 'ProtectSystem=strict',
                     'CapabilityBoundingSet=CAP_DAC_OVERRIDE', 'RestrictAddressFamilies=AF_UNIX AF_INET', 'IPAddressDeny=any', 'IPAddressAllow=localhost',
                     'ReadWritePaths=-/run/nobby-agents-harness/runs'):
            self.assertIn(need, ok)
        self.assertEqual(len([l for l in ok if l.startswith('ReadWritePaths')]), 1); self.assertEqual(rs.RUNS, '/run/nobby-agents-harness/runs')
        self.assertLess(ok.index('CollectMode=inactive-or-failed'), ok.index('[Service]'))  # a [Unit] setting

    def test_the_package_installs_the_drop_in_the_two_template_units_and_run_span(self):
        text = '\n'.join(self.lines('packaging', 'debian', 'nobby-agents-harness.install')) + '\n'
        for line in ('units/agent-.service.d/10-nobby-run-span.conf usr/lib/systemd/system/agent-.service.d/', 'libexec/run-span usr/libexec/nobby-agents-harness/',
                     'units/nobby-run-span-success@.service usr/lib/systemd/system/', 'units/nobby-run-span-failure@.service usr/lib/systemd/system/'):
            self.assertIn(line + '\n', text)

    def test_run_span_is_started_with_python_in_isolated_mode(self):
        with open(os.path.join(REPO, 'libexec', 'run-span')) as f: self.assertIn('exec /usr/bin/python3 -I -c', f.read())
        self.assertTrue(os.access(os.path.join(REPO, 'libexec', 'run-span'), os.X_OK))

    def test_the_telemetry_proxys_unit_has_a_runtime_directory_with_mode_0755_for_the_socket(self):
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: text = f.read()
        self.assertIn('\nRuntimeDirectory=nobby-telemetry\nRuntimeDirectoryMode=0755\n', text)
        self.assertEqual(tp.SOCKET, '/run/nobby-telemetry/harness.sock')

class WhileThePortIsInUse(Base):
    """A sender on the port, where agents send, takes nothing a request of the harness needs: the harness's
    socket has its own bytes held at one time and its own connections (the review of 0.8.6 at 082294b)."""
    def raw(self, head, body=b''):
        s = socket.create_connection(self.proxy.address, timeout=5); self.addCleanup(s.close)
        s.sendall(head + body)
        return s

    def waits(self, what, seconds=3):
        until = time.monotonic() + seconds
        while time.monotonic() < until and not what(): time.sleep(0.02)
        return what()

    GZIP = b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\nContent-Length: 100\r\n\r\n'

    def test_a_run_span_is_stored_while_one_request_on_the_port_holds_all_its_bytes(self):
        self.proxy.wait = 4; self.proxy.budget = tp.Budget(self.proxy.most)        # as installed: the bytes held at one time are those of one request
        s = self.raw(self.GZIP)                                 # headers of a gzip request: it is counted as proxy.most
        def slowly():                                           # and its body a byte at a time, so that no read of it times out
            try:
                for _ in range(40): s.sendall(b'x'); time.sleep(0.25)
            except OSError: pass
        threading.Thread(target=slowly, daemon=True).start()
        self.assertTrue(self.waits(lambda: self.proxy.budget.used == self.proxy.budget.most))
        began = time.monotonic()
        self.assertEqual(rs.send(doc(), self.path), 200)        # with the sender's own timeout, rs.SEND
        self.assertLess(time.monotonic() - began, rs.SEND)
        self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')
        self.assertEqual(self.proxy.harness_budget.most, tp.HARNESS_HELD)
        self.assertTrue(self.waits(lambda: self.proxy.harness_budget.used == 0))

    def test_a_run_span_is_stored_while_the_port_holds_every_connection_it_may(self):
        held = [socket.create_connection(self.proxy.address, timeout=3) for _ in range(8)]
        for s in held: self.addCleanup(s.close)
        time.sleep(0.3)
        with self.assertRaises((http.client.HTTPException, OSError)): self.post(doc())      # the port is full
        self.assertEqual(rs.send(doc(), self.path), 200)
        self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')

    def test_a_body_that_has_not_arrived_within_the_wait_ends_the_request_however_slowly_it_is_sent(self):
        self.proxy.budget = tp.Budget(self.proxy.most)
        s = self.raw(self.GZIP); began = time.monotonic()       # proxy.wait is 2 s; a byte each 0.4 s never lets one read time out
        self.assertTrue(self.waits(lambda: self.proxy.budget.used == self.proxy.budget.most))
        closed = False
        while time.monotonic() - began < 6 and not closed:
            try: s.sendall(b'x'); time.sleep(0.4)
            except OSError: closed = True
        self.assertTrue(self.waits(lambda: self.proxy.budget.used == 0, 1))
        self.assertLess(time.monotonic() - began, 4.5)
        self.nothing_written()

    def test_the_socket_has_its_own_limit_of_one_request_and_its_own_bytes_held_at_one_time(self):
        self.proxy.harness_most = 50
        self.assertEqual(rs.send(doc(), self.path), 413); self.nothing_written(); self.there.settimeout(3)
        self.proxy.harness_most = tp.HARNESS_MOST
        self.proxy.harness_budget = tp.Budget(10); self.proxy.wait = 0.3
        self.assertTrue(self.proxy.harness_budget.take(10, 0))                              # the socket's bytes are in use
        self.assertEqual(rs.send(doc(), self.path), 503); self.nothing_written(); self.there.settimeout(3)
        self.assertEqual(self.post(body_of_an_agent())[0], 200); self.entry()               # and the port is not affected by that

    def test_the_socket_counts_its_own_connections(self):
        self.assertEqual((self.proxy.local.most, self.proxy.server.most), (tp.HARNESS_CONNECTIONS, 8))
        self.proxy.local.most = 2
        held = []
        for _ in range(2):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.connect(self.path); held.append(s); self.addCleanup(s.close)
        time.sleep(0.3)
        self.assertEqual(rs.send(doc(), self.path), 0)                                      # one more than it holds is dropped
        self.assertEqual(self.post(body_of_an_agent())[0], 200); self.entry()               # the port still has its own

def body_of_an_agent():
    return {'resourceSpans': [{'scopeSpans': [{'spans': [{'traceId': '1' * 32, 'spanId': '2' * 16, 'name': 'step', 'startTimeUnixNano': str(NOW), 'endTimeUnixNano': str(NOW + 5)}]}]}]}

if __name__ == '__main__':
    unittest.main()
