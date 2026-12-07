# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The span for a run, sent by the harness (nobby_harness/run_span.py), and the telemetry proxy's
socket for it. systemd is a stand-in: the environment and the timestamps are given by the test.
The telemetry proxy is the real program, on a port and a socket in a temporary folder, taking
this user where the real one takes root; the journal is a stand-in socket. Nothing leaves the
machine. So these prove what is sent, taken, marked and refused, not that systemd starts the
program after a run, runs it as root, or that only root opens the real socket."""
import http.client, io, json, os, socket, struct, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-run-span-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
sys.path.insert(0, REPO)
from nobby_harness import run_span as rs, telemetry_proxy as tp

RUN = '0af7651916cd43dd8448eb211c80319c'

def parse(data):
    out, i = {}, 0
    while i < len(data):
        j = data.index(b'\n', i); line = data[i:j]
        if b'=' in line: k, v = line.split(b'=', 1); out[k.decode()] = v.decode(); i = j + 1
        else: n = struct.unpack('<Q', data[j + 1:j + 9])[0]; out[line.decode()] = data[j + 9:j + 9 + n].decode(); i = j + 9 + n + 1
    return out

def env(result='success', code='exited', status='0', **more):
    return {'INVOCATION_ID': RUN, 'SERVICE_RESULT': result, 'EXIT_CODE': code, 'EXIT_STATUS': status, **more}

def the(doc): return doc['resourceSpans'][0]['scopeSpans'][0]['spans'][0]
def attrs(doc): return {a['key']: list(a['value'].values())[0] for a in the(doc)['attributes']}

class TheSpan(unittest.TestCase):
    def test_a_run_that_ended_well_is_invoke_agent_with_the_runs_id_and_the_mark(self):
        doc = rs.span('agent-mail.service', env(NOBBY_AGENT='mail'), {})
        s = the(doc)
        self.assertEqual((s['name'], s['traceId'], s['spanId'], s['status']), ('invoke_agent mail', RUN, RUN[:16], {}))
        self.assertNotIn('parentSpanId', s)
        self.assertEqual(attrs(doc), {'gen_ai.operation.name': 'invoke_agent', 'gen_ai.agent.name': 'mail', 'gen_ai.conversation.id': RUN,
                                      'nobby.source': 'harness', 'process.exit.code': '0'})
        self.assertEqual(doc['resourceSpans'][0]['resource']['attributes'][0]['value'], {'stringValue': 'agents'})

    def test_the_run_id_is_taken_with_or_without_dashes(self):
        dashed = f'{RUN[:8]}-{RUN[8:12]}-{RUN[12:16]}-{RUN[16:20]}-{RUN[20:]}'
        self.assertEqual(the(rs.span('agent-mail.service', {**env(), 'INVOCATION_ID': dashed}, {}))['traceId'], RUN)

    def test_how_a_run_ended_is_systemds_word_for_it_and_the_status_or_the_signal(self):
        for given, type_, said, exit_code in ((env('exit-code', 'exited', '3'), 'exit-code', 'exit-code: exit status 3', '3'),
                                              (env('signal', 'killed', 'KILL'), 'signal', 'signal: signal KILL', None),
                                              (env('oom-kill', 'killed', 'KILL'), 'oom-kill', 'oom-kill: signal KILL', None),
                                              (env('timeout', 'killed', 'TERM'), 'timeout', 'timeout: signal TERM', None),
                                              (env('core-dump', 'dumped', 'SEGV'), 'core-dump', 'core-dump: signal SEGV', None)):
            doc = rs.span('agent-mail.service', given, {})
            self.assertEqual(the(doc)['status'], {'code': 2, 'message': said}, given)
            self.assertEqual((attrs(doc)['error.type'], attrs(doc).get('process.exit.code')), (type_, exit_code), given)

    def test_a_long_running_agent_that_was_stopped_is_not_an_error(self):
        doc = rs.span('agent-hermes.service', env('success', 'killed', 'TERM'), {})
        self.assertEqual(the(doc)['status'], {}); self.assertNotIn('error.type', attrs(doc)); self.assertNotIn('process.exit.code', attrs(doc))

    def test_the_name_is_the_units_own_when_the_unit_sets_none(self):
        self.assertEqual(the(rs.span('agent-by-hand.service', env(), {}))['name'], 'invoke_agent by-hand')
        self.assertEqual(attrs(rs.span('agent-x.service', env(NOBBY_AGENT='other'), {}))['gen_ai.agent.name'], 'other')

    def test_no_span_for_a_unit_with_telemetry_off_a_unit_that_is_no_agents_or_a_run_with_no_id(self):
        self.assertIsNone(rs.span('agent-mail.service', env(NOBBY_OTEL='off'), {}))
        for unit in ('mail.service', 'agent-.service', 'agent-mail.timer', 'agent-a/b.service', '', 'agent-mail.service\n'):
            self.assertIsNone(rs.span(unit, env(), {}), unit)
        self.assertIsNone(rs.span('agent-mail.service', {**env(), 'INVOCATION_ID': 'nope'}, {}))
        self.assertIsNone(rs.span('agent-mail.service', {**env(), 'INVOCATION_ID': '0' * 32}, {}))

    def test_the_times_are_systemds_on_its_own_clock_and_now_for_what_it_does_not_give(self):
        now, mono = 1_800_000_000 * 10**9, 5_000 * 10**9
        shown = {'ExecMainStartTimestampMonotonic': 4_990 * 10**6, 'ExecMainExitTimestampMonotonic': 4_998 * 10**6}
        self.assertEqual(rs.times(shown, now, mono), (now - 10 * 10**9, now - 2 * 10**9))
        self.assertEqual(rs.times({'InactiveExitTimestampMonotonic': 4_990 * 10**6}, now, mono), (now - 10 * 10**9, now))
        self.assertEqual(rs.times({}, now, mono), (now, now))
        # A long-running agent started again: the exit systemd still holds is the earlier run's.
        self.assertEqual(rs.times({'ExecMainStartTimestampMonotonic': 4_990 * 10**6, 'ExecMainExitTimestampMonotonic': 4_000 * 10**6}, now, mono),
                         (now - 10 * 10**9, now))

    def test_the_unit_it_was_started_in_is_read_from_its_control_group(self):
        self.assertEqual(rs._within('0::/system.slice/agent-mail.service\n'), 'agent-mail.service')
        self.assertEqual(rs._within('0::/system.slice/run-u123.service\n'), 'run-u123.service')
        self.assertEqual(rs._within('0::/system.slice/agent-oc.service/.control\n'), 'agent-oc.service')
        self.assertEqual(rs._within('0::/system.slice/system-nobby.slice/agent-x.service/sub\n'), 'agent-x.service')
        self.assertEqual(rs._within('0::/user.slice/user-1000.slice/session-3.scope\n'), '')
        self.assertEqual(rs._within('0::/a/bad name.service\n'), '')

    def test_a_long_word_from_the_environment_is_cut(self):
        doc = rs.span('agent-mail.service', env('x' * 5000, NOBBY_AGENT='n' * 5000), {})
        self.assertEqual((len(attrs(doc)['gen_ai.agent.name']), len(attrs(doc)['error.type'])), (200, 200))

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
    def post(self, doc, kind='application/json'):
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5)
        c.request('POST', '/v1/traces', body=json.dumps(doc).encode() if isinstance(doc, dict) else doc, headers={'Content-Type': kind})
        r = c.getresponse(); got = r.status, r.read(); c.close()
        return got

class TheSocket(Base):
    def test_a_span_handed_over_on_the_socket_is_kept_with_the_mark(self):
        self.assertEqual(rs.send(rs.span('agent-mail.service', env('exit-code', 'exited', '3'), {}), self.path), 200)
        e = self.entry()
        self.assertEqual((e['NOBBY_SOURCE'], e['NOBBY_AGENT'], e['NOBBY_SPAN_NAME'], e['NOBBY_STATUS'], e['NOBBY_TRACE_ID'], e['NOBBY_SPAN_ID']),
                         ('harness', 'mail', 'invoke_agent mail', 'error', RUN, RUN[:16]))
        self.assertEqual((e['SPAN_NOBBY_SOURCE'], e['SPAN_ERROR_TYPE'], e['NOBBY_STATUS_MESSAGE']), ('harness', 'exit-code', 'exit-code: exit status 3'))

    def test_a_span_sent_to_the_port_has_no_mark_in_its_entry(self):
        doc = rs.span('agent-mail.service', env(), {})
        the(doc)['attributes'] = [a for a in the(doc)['attributes'] if a['key'] != 'nobby.source']
        self.assertEqual(self.post(doc)[0], 200)
        self.assertNotIn('NOBBY_SOURCE', self.entry())

    def test_the_mark_is_refused_on_the_port_wherever_it_is_and_nothing_is_kept(self):
        mark = {'key': 'nobby.source', 'value': {'stringValue': 'harness'}}
        plain = rs.span('agent-mail.service', env(), {}); the(plain)['attributes'] = []
        def with_(change):
            doc = json.loads(json.dumps(plain)); change(doc); return doc
        claims = [rs.span('agent-mail.service', env(), {}),
                  with_(lambda d: d['resourceSpans'][0]['resource']['attributes'].append(mark)),
                  with_(lambda d: d['resourceSpans'][0]['scopeSpans'][0]['scope'].update(attributes=[mark])),
                  with_(lambda d: the(d).update(events=[{'name': 'e', 'attributes': [mark]}])),
                  with_(lambda d: the(d).update(links=[{'traceId': RUN, 'spanId': RUN[:16], 'attributes': [mark]}])),
                  with_(lambda d: the(d)['attributes'].append({'key': ' Nobby.Source ', 'value': {'stringValue': 'x'}})),
                  with_(lambda d: the(d)['attributes'].append({'key': 'k', 'value': {'kvlistValue': {'values': [mark]}}}))]
        for doc in claims:
            status, said = self.post(doc)
            self.assertEqual(status, 400, doc); self.assertIn(b'nobby.source', said)
        self.nothing_written()
        self.assertEqual(self.proxy.refused, len(claims))
        line = self.proxy.tell()
        self.assertIn(f'{len(claims)} requests refused on the port for carrying nobby.source', line['MESSAGE'])
        self.assertEqual(line['NOBBY_NOT_KEPT_REFUSED'], str(len(claims)))

    def test_a_span_with_the_word_as_a_value_and_not_as_a_key_is_kept(self):
        doc = rs.span('agent-mail.service', env(), {})
        the(doc)['attributes'] = [{'key': 'note', 'value': {'stringValue': 'nobby.source'}}]
        self.assertEqual(self.post(doc)[0], 200); self.assertEqual(self.entry()['SPAN_NOTE'], 'nobby.source')

    def test_the_socket_takes_only_spans_that_carry_the_mark_and_only_traces_as_json(self):
        doc = rs.span('agent-mail.service', env(), {})
        the(doc)['attributes'] = [a for a in the(doc)['attributes'] if a['key'] != 'nobby.source']
        self.assertEqual(rs.send(doc, self.path), 400)
        self.assertEqual(rs.send({'resourceSpans': []}, self.path), 400)
        self.nothing_written()

    def test_a_sender_that_goes_away_before_the_answer_has_its_span_kept_on_the_socket_and_on_the_port(self):
        doc = rs.span('agent-mail.service', env(), {})
        body = json.dumps(doc).encode()
        plain = json.loads(body); the(plain)['attributes'] = []; plain = json.dumps(plain).encode()
        def gone(s, body):
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n' + f'Content-Length: {len(body)}\r\n\r\n'.encode() + body)
            s.close()                                              # closed at once, nothing read
        for i in range(20):
            s = socket.socket(socket.AF_UNIX); s.connect(self.path); gone(s, body)
            self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')
            s = socket.create_connection(self.proxy.address); gone(s, plain)
            self.assertNotIn('NOBBY_SOURCE', self.entry())

    def test_a_user_who_is_not_trusted_is_not_taken_on_the_socket(self):
        self.proxy.trusted = (os.getuid() + 1,)
        self.assertEqual(rs.send(rs.span('agent-mail.service', env(), {}), self.path), 0)
        self.nothing_written()

    def test_what_arrives_on_the_socket_is_sent_on_as_it_came(self):
        got = []
        class Sender:
            def put(self, path, kind, packed, body): got.append((path, kind, json.loads(body)))
        self.proxy.sender = Sender()
        doc = rs.span('agent-mail.service', env(), {})
        self.assertEqual(rs.send(doc, self.path), 200); self.entry()
        self.assertEqual(got, [('/v1/traces', 'application/json', doc)])

    def test_closing_the_proxy_takes_the_socket_away_and_a_socket_left_behind_is_replaced(self):
        other = tp.Proxy(self.journal.write, ('127.0.0.1', 0), trusted=(os.getuid(),))
        path = os.path.join(TOP, 'left.sock')
        left = socket.socket(socket.AF_UNIX); left.bind(path); left.close()          # the file stays
        other.listen(path); threading.Thread(target=other.serve, daemon=True).start()
        self.assertEqual(rs.send(rs.span('agent-mail.service', env(), {}), path), 200); self.entry()
        other.close()
        self.assertFalse(os.path.exists(path))

class TheProgram(Base):
    within = ''

    def test_the_times_are_asked_of_the_unit_it_was_started_in_and_the_name_is_the_agents(self):
        self.within = 'run-u77.service'
        self.assertEqual(self.run_it('agent-mail.service', env()), (0, ''))
        self.assertEqual((self.asked, self.entry()['NOBBY_AGENT']), (['run-u77.service'], 'mail'))

    def run_it(self, unit, environ):
        was = (rs._show, tp.SOCKET, rs._within)
        self.addCleanup(lambda: (setattr(rs, '_show', was[0]), setattr(tp, 'SOCKET', was[1]), setattr(rs, '_within', was[2])))
        self.asked = []
        rs._show = lambda unit: self.asked.append(unit) or {}; tp.SOCKET = self.path; rs._within = lambda: self.within
        err = io.StringIO()
        return rs.main([unit] if unit is not None else [], environ, err), err.getvalue()

    def test_it_sends_the_span_and_its_status_is_0(self):
        self.assertEqual(self.run_it('agent-mail.service', env()), (0, ''))
        self.assertEqual(self.entry()['NOBBY_SOURCE'], 'harness')

    def test_with_no_socket_it_sends_nothing_says_nothing_and_its_status_is_0(self):
        self.proxy.close()
        self.assertEqual(self.run_it('agent-mail.service', env()), (0, ''))

    def test_a_span_the_proxy_does_not_take_is_said_and_its_status_is_0(self):
        self.proxy.trusted = ()
        status, said = self.run_it('agent-mail.service', env())
        self.assertEqual(status, 0); self.assertIn('did not take the span', said)

    def test_a_wrong_command_line_or_whatever_goes_wrong_is_status_0(self):
        self.assertEqual(self.run_it(None, env())[0], 0)
        self.assertEqual(self.run_it('agent-mail.service', {})[0], 0)
        rs._show = lambda unit: 1 / 0
        status, said = rs.main(['agent-mail.service'], env(), err := io.StringIO()), err.getvalue()
        self.assertEqual(status, 0); self.assertIn('ZeroDivisionError', said)
        self.nothing_written()

class ThePackage(unittest.TestCase):
    def test_the_drop_in_runs_the_program_as_root_after_a_run_and_its_failure_is_not_the_units(self):
        with open(os.path.join(REPO, 'units', 'agent-.service.d', '10-nobby-run-span.conf')) as f: lines = [l.strip() for l in f if not l.startswith('#')]
        self.assertEqual(lines, ['[Service]', 'ExecStopPost=-+/usr/libexec/nobby-agents-harness/run-span %n'])
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.install')) as f: text = f.read()
        self.assertIn('units/agent-.service.d/10-nobby-run-span.conf usr/lib/systemd/system/agent-.service.d/\n', text)
        self.assertIn('libexec/run-span usr/libexec/nobby-agents-harness/\n', text)

    def test_the_program_is_started_without_the_units_python_variables(self):
        with open(os.path.join(REPO, 'libexec', 'run-span')) as f: self.assertIn('exec /usr/bin/python3 -I -c', f.read())
        self.assertTrue(os.access(os.path.join(REPO, 'libexec', 'run-span'), os.X_OK))

    def test_the_telemetry_proxys_unit_gives_it_a_folder_for_the_socket_that_no_other_user_enters(self):
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: text = f.read()
        self.assertIn('\nRuntimeDirectory=nobby-telemetry\nRuntimeDirectoryMode=0700\n', text)
        self.assertEqual(tp.SOCKET, '/run/nobby-telemetry/harness.sock')

if __name__ == '__main__':
    unittest.main()
