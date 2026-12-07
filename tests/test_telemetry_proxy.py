# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The telemetry proxy (nobby_harness/telemetry_proxy.py). The journal is a stand-in: a socket in
a temporary folder that takes entries as the journal's own socket does. The senders are this
file and the harness's own library. Nothing leaves the machine. So these prove what the proxy
reads, answers and writes, not that the real journal keeps it."""
import gzip, http.client, json, os, shutil, socket, struct, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-telemetry-proxy-test-')
sys.path.insert(0, REPO)
from nobby_harness import telemetry_proxy as tp

def parse(data):
    """One entry as the journal's socket is sent it -> {field: text}."""
    out, i = {}, 0
    while i < len(data):
        j = data.index(b'\n', i); line = data[i:j]
        if b'=' in line: k, v = line.split(b'=', 1); out[k.decode()] = v.decode(); i = j + 1
        else: n = struct.unpack('<Q', data[j + 1:j + 9])[0]; out[line.decode()] = data[j + 9:j + 9 + n].decode(); i = j + 9 + n + 1
    return out

def span(name='chat m', trace='0af7651916cd43dd8448eb211c80319c', sid='b7ad6b7169203331', parent=None, start=1000000000, end=1250000000, status=None, **attrs):
    def value(v):
        if isinstance(v, bool): return {'boolValue': v}
        if isinstance(v, int): return {'intValue': str(v)}
        if isinstance(v, float): return {'doubleValue': v}
        if isinstance(v, list): return {'arrayValue': {'values': [{'stringValue': str(x)} for x in v]}}
        return {'stringValue': str(v)}
    s = {'traceId': trace, 'spanId': sid, 'name': name, 'kind': 3, 'startTimeUnixNano': str(start), 'endTimeUnixNano': str(end),
         'attributes': [{'key': k.replace('__', '.'), 'value': value(v)} for k, v in attrs.items()], 'status': status or {}}
    if parent: s['parentSpanId'] = parent
    return s

def body(*spans, service='agents'):
    return {'resourceSpans': [{'resource': {'attributes': [{'key': 'service.name', 'value': {'stringValue': service}}]},
                               'scopeSpans': [{'scope': {'name': 'nobby-agents'}, 'spans': list(spans)}]}]}

class Base(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(TOP, f'journal-{time.monotonic_ns()}')
        self.there = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.there.bind(self.path); self.there.settimeout(3)
        self.journal = tp.Journal(self.path)
        self.proxy = tp.Proxy(self.journal.write, ('127.0.0.1', 0), most=200000, connections=8, wait=2)
        threading.Thread(target=self.proxy.serve, daemon=True).start()
        self.addCleanup(self.proxy.close); self.addCleanup(self.there.close); self.addCleanup(self.journal.close)

    def post(self, data, path='/v1/traces', kind='application/json', **headers):
        if isinstance(data, (dict, list)): data = json.dumps(data).encode()
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5)
        c.request('POST', path, body=data, headers={'Content-Type': kind, **headers})
        r = c.getresponse(); got = r.status, r.getheader('Content-Type'), r.read(); c.close()
        return got

    def entry(self): return parse(self.there.recv(1 << 20))
    def nothing_written(self):
        self.there.settimeout(0.3)
        with self.assertRaises(socket.timeout): self.there.recv(1 << 20)

class Spans(Base):
    def test_a_span_is_answered_and_kept_whole_as_one_entry_with_each_attribute_a_field(self):
        s = span('chat deepseek-flash', parent='00f067aa0ba902b7', gen_ai__agent__name='hermes', gen_ai__usage__input_tokens=11123, ok=True, cost=0.5, tools=['a', 'b'], mine='what the author chose')
        self.assertEqual(self.post(body(s)), (200, 'application/json', b'{}'))
        e = self.entry()
        self.assertEqual({k: e[k] for k in ('NOBBY_TELEMETRY', 'NOBBY_AGENT', 'NOBBY_SERVICE', 'NOBBY_TRACE_ID', 'NOBBY_SPAN_ID', 'NOBBY_PARENT_SPAN_ID', 'NOBBY_SPAN_NAME', 'NOBBY_SPAN_KIND', 'NOBBY_START_NS', 'NOBBY_END_NS', 'NOBBY_DURATION_MS', 'NOBBY_STATUS', 'PRIORITY', 'SYSLOG_IDENTIFIER')},
                         {'NOBBY_TELEMETRY': 'span', 'NOBBY_AGENT': 'hermes', 'NOBBY_SERVICE': 'agents', 'NOBBY_TRACE_ID': '0af7651916cd43dd8448eb211c80319c', 'NOBBY_SPAN_ID': 'b7ad6b7169203331', 'NOBBY_PARENT_SPAN_ID': '00f067aa0ba902b7',
                          'NOBBY_SPAN_NAME': 'chat deepseek-flash', 'NOBBY_SPAN_KIND': 'client', 'NOBBY_START_NS': '1000000000', 'NOBBY_END_NS': '1250000000', 'NOBBY_DURATION_MS': '250', 'NOBBY_STATUS': 'unset', 'PRIORITY': '6', 'SYSLOG_IDENTIFIER': 'nobby-telemetry'})
        self.assertEqual({k: e[k] for k in ('SPAN_GEN_AI_AGENT_NAME', 'SPAN_GEN_AI_USAGE_INPUT_TOKENS', 'SPAN_OK', 'SPAN_COST', 'SPAN_TOOLS', 'SPAN_MINE', 'RESOURCE_SERVICE_NAME')},
                         {'SPAN_GEN_AI_AGENT_NAME': 'hermes', 'SPAN_GEN_AI_USAGE_INPUT_TOKENS': '11123', 'SPAN_OK': 'true', 'SPAN_COST': '0.5', 'SPAN_TOOLS': '["a","b"]', 'SPAN_MINE': 'what the author chose', 'RESOURCE_SERVICE_NAME': 'agents'})
        self.assertEqual(e['MESSAGE'], 'hermes: chat deepseek-flash, 250 ms')
        self.assertEqual(json.loads(e['NOBBY_SPAN_JSON']), {'resource': body()['resourceSpans'][0]['resource'], 'scope': {'name': 'nobby-agents'}, 'span': s})
        self.assertNotIn('NOBBY_CUT', e); self.assertNotIn('NOBBY_STATUS_MESSAGE', e)

    def test_each_span_of_a_request_is_an_entry_of_its_own(self):
        self.post(body(span('a', sid='1' * 16), span('b', sid='2' * 16), span('c', sid='3' * 16)))
        self.assertEqual([self.entry()['NOBBY_SPAN_NAME'] for _ in range(3)], ['a', 'b', 'c']); self.nothing_written()

    def test_a_span_that_failed_says_so_with_its_message_and_a_higher_priority(self):
        for code in (2, 'STATUS_CODE_ERROR'):
            self.post(body(span('publish', status={'code': code, 'message': 'RuntimeError'}, gen_ai__agent__name='bot')))
            e = self.entry()
            self.assertEqual((e['NOBBY_STATUS'], e['NOBBY_STATUS_MESSAGE'], e['PRIORITY'], e['MESSAGE']), ('error', 'RuntimeError', '4', 'bot: publish, 250 ms, failed: RuntimeError'))
        self.post(body(span('fine', status={'code': 1}))); self.assertEqual(self.entry()['NOBBY_STATUS'], 'ok')

    def test_a_value_with_line_breaks_and_one_that_reads_like_a_field_arrive_as_they_were_sent(self):
        text = 'first line\nNOBBY_AGENT=another\n_SYSTEMD_UNIT=agent-x.service\nlast'
        self.post(body(span(note=text, gen_ai__agent__name='bot')))
        e = self.entry()
        self.assertEqual((e['SPAN_NOTE'], e['NOBBY_AGENT']), (text, 'bot')); self.assertNotIn('_SYSTEMD_UNIT', e)

    def test_an_attributes_name_is_written_in_capitals_digits_and_underscores_and_cut_at_64(self):
        s = span(**{'a-b c/d': 1, 'x' * 80: 2, 'ünï': 3})
        self.post(body(s)); e = self.entry()
        self.assertEqual((e['SPAN_A_B_C_D'], e['SPAN_' + 'X' * 59], e['SPAN__N_']), ('1', '2', '3'))
        self.assertEqual(tp.field('SPAN_', 'gen_ai.agent.name'), 'SPAN_GEN_AI_AGENT_NAME')
        for name in e: self.assertRegex(name, r'\A[A-Z][A-Z0-9_]{0,63}\Z')

    def test_two_attributes_that_come_to_one_name_keep_the_first_as_a_field_and_both_in_the_span_as_json(self):
        s = span(); s['attributes'] = [{'key': 'a.b', 'value': {'stringValue': 'first'}}, {'key': 'a_b', 'value': {'stringValue': 'second'}}]
        self.post(body(s)); e = self.entry()
        self.assertEqual(e['SPAN_A_B'], 'first')
        self.assertEqual([a['value']['stringValue'] for a in json.loads(e['NOBBY_SPAN_JSON'])['span']['attributes']], ['first', 'second'])

    def test_a_long_value_many_attributes_and_a_long_span_are_cut_and_the_entry_says_so(self):
        self.post(body(span(big='v' * (tp.VALUE + 500)))); e = self.entry()
        self.assertEqual((len(e['SPAN_BIG']), e['NOBBY_CUT']), (tp.VALUE, 'value'))
        self.post(body(span(**{f'k{i}': i for i in range(tp.FIELDS + 20)}))); e = self.entry()
        self.assertEqual((sum(1 for k in e if k.startswith('SPAN_K')), e['NOBBY_CUT']), (tp.FIELDS, 'attributes'))
        self.post(body(span(**{f'k{i}': 'v' * 12000 for i in range(8)}))); e = self.entry()
        self.assertEqual(e['NOBBY_CUT'], 'json size'); self.assertNotIn('NOBBY_SPAN_JSON', e)
        self.assertLess(sum(len(k) + len(v) for k, v in e.items()), tp.BUDGET + 4000)

    def test_an_entry_the_journal_does_not_take_whole_is_written_again_without_the_span_as_json(self):
        seen = []
        def write(e): seen.append(e); return 'NOBBY_SPAN_JSON' not in e
        p = tp.Proxy(write, ('127.0.0.1', 0)); self.addCleanup(p.server.server_close)
        p.keep(tp.entries(body(span('s'))))
        self.assertEqual((len(seen), 'NOBBY_SPAN_JSON' in seen[0], 'NOBBY_SPAN_JSON' in seen[1], seen[1]['NOBBY_CUT'], p.kept, p.lost), (2, True, False, 'json', 1, 0))
        p.write = lambda e: False; p.keep(tp.entries(body(span('s'))))
        self.assertEqual(p.lost, 1); self.assertIn('1 spans the journal did not take', p.tell()['MESSAGE'])

    def test_what_the_harness_own_library_sends_is_read(self):
        code = "from nobby_harness import otel\nwith otel.step('fetch', items=3): pass\notel.note('done', count=3)\n"
        env = {**os.environ, 'PYTHONPATH': REPO, 'NOBBY_AGENT': 'bot', 'NOBBY_OTEL_ENDPOINT': f'http://127.0.0.1:{self.proxy.address[1]}/v1/traces'}
        env.pop('INVOCATION_ID', None)
        import subprocess
        subprocess.run([sys.executable, '-c', code], env=env, check=True, timeout=30)
        got = [self.entry() for _ in range(3)]
        self.assertEqual([e['NOBBY_SPAN_NAME'] for e in got], ['fetch', 'done', 'invoke_agent bot'])
        self.assertEqual(({e['NOBBY_AGENT'] for e in got}, len({e['NOBBY_TRACE_ID'] for e in got}), got[0]['SPAN_ITEMS'], got[0]['NOBBY_PARENT_SPAN_ID']), ({'bot'}, 1, '3', got[2]['NOBBY_SPAN_ID']))

class NotKept(Base):
    def test_protobuf_logs_and_metrics_are_answered_counted_and_not_written(self):
        self.assertEqual(self.post(b'\x0a\x00', kind='application/x-protobuf'), (200, 'application/x-protobuf', b''))
        self.assertEqual(self.post(b'\x0a\x00', path='/v1/metrics', kind='application/x-protobuf')[0], 200)
        self.assertEqual(self.post({'resourceLogs': []}, path='/v1/logs'), (200, 'application/json', b'{}'))
        self.assertEqual(self.post({'resourceLogs': []}, path='/v1/logs')[0], 200)
        self.nothing_written()
        e = self.proxy.tell()
        self.assertEqual(e['MESSAGE'], 'not kept on this machine: 2 of logs as json, 1 of metrics as protobuf, 1 of traces as protobuf')
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_NOT_KEPT_LOGS_JSON'], e['NOBBY_NOT_KEPT_TRACES_PROTOBUF']), ('not-kept', '2', '1'))
        self.there.settimeout(3); self.assertEqual(self.entry()['NOBBY_NOT_KEPT_METRICS_PROTOBUF'], '1')
        self.assertIsNone(self.proxy.tell())

    def test_a_body_that_is_gzip_is_read_and_one_that_unpacks_to_more_than_a_request_may_hold_is_refused(self):
        self.assertEqual(self.post(gzip.compress(json.dumps(body(span('packed'))).encode()), **{'Content-Encoding': 'gzip'})[0], 200)
        self.assertEqual(self.entry()['NOBBY_SPAN_NAME'], 'packed')
        self.assertEqual(self.post(gzip.compress(b'{"a":"' + b'x' * 400000 + b'"}'), **{'Content-Encoding': 'gzip'})[0], 413)
        self.assertEqual(self.post(b'not gzip', **{'Content-Encoding': 'gzip'})[0], 400)
        self.assertEqual(self.post(b'{}', **{'Content-Encoding': 'br'})[0], 415)
        self.nothing_written()

    def test_what_is_not_a_request_it_takes_is_refused_and_nothing_is_written(self):
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5)                 # the length alone is enough: it is refused before a body is read
        c.putrequest('POST', '/v1/traces'); c.putheader('Content-Type', 'application/json'); c.putheader('Content-Length', '200001'); c.endheaders()
        self.assertEqual(c.getresponse().status, 413); c.close()
        self.assertEqual(self.post(b'{}', path='/v1/other')[0], 404)
        self.assertEqual(self.post(b'{}', kind='text/plain')[0], 415)
        for bad in (b'{not json', b'[]', b'"text"', b'[' * 100000):
            self.assertEqual(self.post(bad)[0], 400, bad[:12])
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5); c.request('GET', '/v1/traces'); self.assertEqual(c.getresponse().status, 405); c.close()
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5)
        c.putrequest('POST', '/v1/traces'); c.putheader('Content-Type', 'application/json'); c.putheader('Transfer-Encoding', 'chunked'); c.endheaders()
        self.assertEqual(c.getresponse().status, 411); c.close()
        self.nothing_written()

    def test_a_body_in_no_shape_it_knows_is_answered_and_never_raises(self):
        for odd in ({}, {'resourceSpans': 'no'}, {'resourceSpans': [1, None, {'scopeSpans': {}}, {'resource': 7, 'scopeSpans': [{'spans': [3, 'x']}]}]},
                    {'resourceSpans': [{'scopeSpans': [{'spans': [{'attributes': 'no', 'status': 4, 'kind': [], 'startTimeUnixNano': 'soon', 'name': {'a': 1}}]}]}]}):
            self.assertEqual(self.post(odd)[0], 200, odd)
        e = self.entry()
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_SPAN_NAME'], e['NOBBY_STATUS'], e['MESSAGE']), ('span', '{"a":1}', 'unset', '-: {"a":1}'))
        self.nothing_written()

class Limits(Base):
    def test_one_more_connection_than_it_holds_is_dropped_and_the_rest_are_served(self):
        held = [socket.create_connection(self.proxy.address, timeout=3) for _ in range(8)]
        time.sleep(0.3)
        with self.assertRaises((http.client.HTTPException, OSError)): self.post(body(span('over')))
        for s in held: s.close()
        time.sleep(0.5)
        self.assertEqual(self.post(body(span('after')))[0], 200); self.assertEqual(self.entry()['NOBBY_SPAN_NAME'], 'after')

    def test_a_connection_that_sends_nothing_is_dropped_after_the_wait(self):
        s = socket.create_connection(self.proxy.address, timeout=6); began = time.monotonic()
        self.assertEqual(s.recv(100), b''); self.assertLess(time.monotonic() - began, 5); s.close()

class Service(unittest.TestCase):
    def test_when_the_port_is_taken_it_does_not_start_and_says_so_with_its_own_status(self):
        other = socket.socket(); other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); other.bind(('127.0.0.1', 0)); other.listen(1)
        import contextlib, io
        said = io.StringIO()
        journal = tp.Journal(os.path.join(TOP, 'nowhere'))
        with contextlib.redirect_stderr(said): status = tp.run(other.getsockname(), journal=journal)
        other.close(); journal.close()
        self.assertEqual(status, tp.TAKEN); self.assertIn('is in use by another program', said.getvalue())

    def test_the_unit_does_not_start_it_again_when_the_port_is_taken_and_names_the_account_the_package_makes(self):
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: unit = f.read()
        self.assertIn(f'RestartPreventExitStatus={tp.TAKEN}', unit); self.assertIn('User=nobby-telemetry\n', unit)
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.postinst')) as f: self.assertIn('nobby-telemetry', f.read())

    def test_a_journal_that_is_not_there_takes_nothing_and_does_not_raise(self):
        journal = tp.Journal(os.path.join(TOP, 'nowhere')); self.addCleanup(journal.close)
        self.assertFalse(journal.write({'MESSAGE': 'x'}))

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
