# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The telemetry proxy (nobby_harness/telemetry_proxy.py). journald is a mock: a socket in
a temporary directory that accepts entries in journald's native protocol. The OTLP clients are
this file and the harness's own library. A backend is a mock server here. Nothing leaves the
machine. So these test what the proxy parses, answers, writes and forwards, not that the real
journald stores it or that a real backend accepts it. In WhoseName the sender's unit is a value
the test sets, and the unit files are in a temporary directory: those test what the proxy does
with a unit, not that the kernel reports the right one (tests/test_peer.py, and the runs in
docs/trials/agent-identity.md)."""
import gzip, http.client, json, os, shutil, socket, struct, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-telemetry-proxy-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
sys.path.insert(0, REPO)
from nobby_harness import peer, run_span, span_context, telemetry_proxy as tp
import systemd_mock
run_span._show = lambda unit, *properties: {}     # no test here starts systemctl: span_context.Context reads a unit's properties with it
sys.path.insert(0, os.path.join(REPO, 'tests'))
import test_otlp_protobuf as pb     # the encoder of OTLP/protobuf requests
tp.UNIT_DIRS = ()                # no agent of this machine is an installed agent to these tests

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
    def test_a_span_is_answered_and_stored_in_full_as_one_entry_with_each_attribute_a_field(self):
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
        self.assertNotIn('NOBBY_TRUNCATED', e); self.assertNotIn('NOBBY_STATUS_MESSAGE', e)

    def test_each_span_of_a_request_is_an_entry_of_its_own(self):
        self.post(body(span('a', sid='1' * 16), span('b', sid='2' * 16), span('c', sid='3' * 16)))
        self.assertEqual([self.entry()['NOBBY_SPAN_NAME'] for _ in range(3)], ['a', 'b', 'c']); self.nothing_written()

    def test_a_span_that_failed_says_so_with_its_message_and_a_higher_priority(self):
        for code in (2, 'STATUS_CODE_ERROR'):
            self.post(body(span('publish', status={'code': code, 'message': 'RuntimeError'}, gen_ai__agent__name='bot')))
            e = self.entry()
            self.assertEqual((e['NOBBY_STATUS'], e['NOBBY_STATUS_MESSAGE'], e['PRIORITY'], e['MESSAGE']), ('error', 'RuntimeError', '4', 'bot: publish, 250 ms, failed: RuntimeError'))
        self.post(body(span('fine', status={'code': 1}))); self.assertEqual(self.entry()['NOBBY_STATUS'], 'ok')

    def test_a_value_with_newlines_and_one_that_looks_like_a_field_arrive_unchanged(self):
        text = 'first line\nNOBBY_AGENT=another\n_SYSTEMD_UNIT=agent-x.service\nlast'
        self.post(body(span(note=text, gen_ai__agent__name='bot')))
        e = self.entry()
        self.assertEqual((e['SPAN_NOTE'], e['NOBBY_AGENT']), (text, 'bot')); self.assertNotIn('_SYSTEMD_UNIT', e)

    def test_an_attributes_name_is_converted_to_upper_case_digits_and_underscores_and_truncated_at_64(self):
        s = span(**{'a-b c/d': 1, 'x' * 80: 2, 'ünï': 3})
        self.post(body(s)); e = self.entry()
        self.assertEqual((e['SPAN_A_B_C_D'], e['SPAN_' + 'X' * 59], e['SPAN__N_']), ('1', '2', '3'))
        self.assertEqual(tp.field('SPAN_', 'gen_ai.agent.name'), 'SPAN_GEN_AI_AGENT_NAME')
        for name in e: self.assertRegex(name, r'\A[A-Z][A-Z0-9_]{0,63}\Z')

    def test_two_attributes_that_map_to_one_name_store_the_first_as_a_field_and_both_in_the_span_as_json(self):
        s = span(); s['attributes'] = [{'key': 'a.b', 'value': {'stringValue': 'first'}}, {'key': 'a_b', 'value': {'stringValue': 'second'}}]
        self.post(body(s)); e = self.entry()
        self.assertEqual(e['SPAN_A_B'], 'first')
        self.assertEqual([a['value']['stringValue'] for a in json.loads(e['NOBBY_SPAN_JSON'])['span']['attributes']], ['first', 'second'])

    def test_a_long_value_many_attributes_and_a_long_span_are_truncated_and_the_entry_says_so(self):
        self.post(body(span(big='v' * (tp.VALUE + 500)))); e = self.entry()
        self.assertEqual((len(e['SPAN_BIG']), e['NOBBY_TRUNCATED']), (tp.VALUE, 'value'))
        self.post(body(span(**{f'k{i}': i for i in range(tp.FIELDS + 20)}))); e = self.entry()
        self.assertEqual((sum(1 for k in e if k.startswith('SPAN_K')), e['NOBBY_TRUNCATED']), (tp.FIELDS, 'attributes'))
        self.post(body(span(**{f'k{i}': 'v' * 12000 for i in range(8)}))); e = self.entry()
        self.assertEqual(e['NOBBY_TRUNCATED'], 'json size'); self.assertNotIn('NOBBY_SPAN_JSON', e)
        self.assertLess(sum(len(k) + len(v) for k, v in e.items()), tp.BUDGET + 4000)

    def test_an_entry_journald_rejects_is_written_again_without_the_span_as_json(self):
        seen = []
        def write(e): seen.append(e); return 'NOBBY_SPAN_JSON' not in e
        p = tp.Proxy(write, ('127.0.0.1', 0)); self.addCleanup(p.server.server_close)
        p.keep(tp.entries(body(span('s'))))
        self.assertEqual((len(seen), 'NOBBY_SPAN_JSON' in seen[0], 'NOBBY_SPAN_JSON' in seen[1], seen[1]['NOBBY_TRUNCATED'], p.kept, p.lost), (2, True, False, 'json', 1, 0))
        p.write = lambda e: False; p.keep(tp.entries(body(span('s'))))
        self.assertEqual(p.lost, 1); self.assertIn('1 spans journald rejected', p.tell()['MESSAGE'])

    def test_what_the_harness_own_library_sends_is_parsed(self):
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
        self.assertEqual(e['MESSAGE'], 'not stored: 2 of logs as json, 1 of metrics as protobuf, 1 of traces as protobuf')
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_NOT_STORED_LOGS_JSON'], e['NOBBY_NOT_STORED_TRACES_PROTOBUF']), ('not-stored', '2', '1'))
        self.there.settimeout(3); self.assertEqual(self.entry()['NOBBY_NOT_STORED_METRICS_PROTOBUF'], '1')
        self.assertIsNone(self.proxy.tell())

    def test_a_body_that_is_gzip_is_parsed_and_one_that_decompresses_to_more_than_the_request_limit_is_refused(self):
        self.assertEqual(self.post(gzip.compress(json.dumps(body(span('packed'))).encode()), **{'Content-Encoding': 'gzip'})[0], 200)
        self.assertEqual(self.entry()['NOBBY_SPAN_NAME'], 'packed')
        self.assertEqual(self.post(gzip.compress(b'{"a":"' + b'x' * 400000 + b'"}'), **{'Content-Encoding': 'gzip'})[0], 413)
        self.assertEqual(self.post(b'not gzip', **{'Content-Encoding': 'gzip'})[0], 400)
        self.assertEqual(self.post(b'{}', **{'Content-Encoding': 'br'})[0], 415)
        self.nothing_written()

    def test_what_is_not_a_request_it_accepts_is_refused_and_nothing_is_written(self):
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
        # An empty Transfer-Encoding header before another, and two different lengths: headers.get() returns the first of a name.
        for head in (b'Transfer-Encoding:\r\nTransfer-Encoding: chunked\r\nContent-Length: 2', b'Content-Length: 2\r\nContent-Length: 20', b'Transfer-Encoding:\r\nContent-Length: 2'):
            s = socket.create_connection(self.proxy.address, timeout=5)
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n' + head + b'\r\n\r\n{}')
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 411 '), head); s.close()
        s = socket.create_connection(self.proxy.address, timeout=5)                         # the same length twice is one length
        s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}')
        self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 200 ')); s.close()
        self.nothing_written()

    def test_a_content_length_of_digits_that_are_not_ascii_is_answered_411_and_nothing_is_written(self):
        # str.isdigit() is true for each of these and int() raises ValueError for the first: U+00B2, and U+0663 as UTF-8, which http.server decodes as ISO-8859-1.
        for length in (b'\xb2', b'1\xb2', '\u0663'.encode()):
            s = socket.create_connection(self.proxy.address, timeout=5)
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: ' + length + b'\r\nConnection: close\r\n\r\n{}')
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 411 '), length); s.close()
        self.assertEqual(self.post(b'{}')[0], 200)                                           # and it serves the next request
        self.nothing_written()

    def test_a_body_in_no_form_it_recognizes_is_answered_and_never_raises(self):
        for odd in ({}, {'resourceSpans': 'no'}, {'resourceSpans': [1, None, {'scopeSpans': {}}, {'resource': 7, 'scopeSpans': [{'spans': [3, 'x']}]}]},
                    {'resourceSpans': [{'scopeSpans': [{'spans': [{'attributes': 'no', 'status': 4, 'kind': [], 'startTimeUnixNano': 'soon', 'name': {'a': 1}}]}]}]}):
            self.assertEqual(self.post(odd)[0], 200, odd)
        e = self.entry()
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_SPAN_NAME'], e['NOBBY_STATUS'], e['MESSAGE']), ('span', '{"a":1}', 'unset', '-: {"a":1}'))
        self.nothing_written()

class Connections(Base):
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

class Backend:
    """A mock backend on this machine: records what it is sent, and responds with `status`."""
    def __init__(self, status=200, port=0, to=None):
        self.got, self.status, self.to = [], status, to
        me = self
        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *a): pass
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                me.got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                self.send_response(me.status)
                if me.to: self.send_header('Location', me.to)
                self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
            def do_GET(self):
                me.got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, b'GET'))
                self.send_response(me.status); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', port), H); self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
    def close(self): self.server.shutdown(); self.server.server_close()

def until(what, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what(): return True
        time.sleep(0.05)
    return False

def a_free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close(); return port

class SendingOn(Base):
    KEY = 'SECRET-key-0123'
    def to(self, port, **more): return {'name': 'mock', 'address': f'http://127.0.0.1:{port}', 'header': 'x-mock-key', 'key': self.KEY, 'through': None, 'host': '127.0.0.1', **more}
    def sender(self, port, **how):
        s = tp.Sender(self.to(port), again=(0.1,), wait=3, **how); self.addCleanup(s.close); self.proxy.sender = s; return s
    def backend(self, **how):
        b = Backend(**how); self.addCleanup(b.close); return b

    def test_the_test_request_is_one_with_no_span_or_one_at_the_backends_check_path_and_has_the_key(self):
        b = self.backend()
        self.assertEqual(tp.check(self.to(b.port), tries=1), ('sent', 200))
        self.assertEqual([(p, h['x-mock-key'], sent) for p, h, sent in b.got], [('/v1/traces', self.KEY, tp.EMPTY)])
        del b.got[:]; self.assertEqual(tp.check(self.to(b.port, check='/auth'), tries=1), ('sent', 200))
        self.assertEqual([(p, h['x-mock-key'], sent) for p, h, sent in b.got], [('/auth', self.KEY, b'GET')])
        b.status = 401; self.assertEqual(tp.check(self.to(b.port), tries=3, gap=0), ('refused', 401)); self.assertEqual(len(b.got), 2)   # not sent again
        b.status = 503; self.assertEqual(tp.check(self.to(b.port), tries=3, gap=0), ('later', 503))
        del b.got[:]; port = a_free_port()
        self.assertEqual(tp.check(self.to(port), tries=2, gap=0, wait=2), ('later', None)); self.assertEqual(b.got, [])

    def test_the_entry_for_the_test_request_has_its_result_and_never_the_key(self):
        to = self.to(1)
        e = tp.checked(to, 'sent', 200)
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_BACKEND'], e['NOBBY_EXPORT_CHECK'], e['NOBBY_EXPORT_STATUS'], e['PRIORITY']), ('export-check', 'mock', 'sent', '200', '6'))
        self.assertIn('accepted it (status 200)', e['MESSAGE'])
        e = tp.checked(to, 'refused', 401); self.assertEqual((e['NOBBY_EXPORT_CHECK'], e['NOBBY_EXPORT_STATUS'], e['PRIORITY']), ('refused', '401', '4')); self.assertIn('refused it, with status 401', e['MESSAGE'])
        e = tp.checked(to, 'later', None); self.assertEqual((e['NOBBY_EXPORT_CHECK'], e['NOBBY_EXPORT_STATUS']), ('later', '')); self.assertIn('did not respond (no response)', e['MESSAGE'])
        for how, status in (('sent', 200), ('refused', 401), ('later', None)): self.assertNotIn(self.KEY, json.dumps(tp.checked(to, how, status)))

    def test_every_request_it_accepts_is_forwarded_unchanged_with_the_key_added_and_spans_are_still_stored(self):
        b = self.backend(); self.sender(b.port)
        traces = json.dumps(body(span('one'))).encode(); packed = gzip.compress(json.dumps(body(span('two'))).encode())
        self.post(traces); self.post(b'\x0a\x00', kind='application/x-protobuf'); self.post(b'{"resourceLogs":[]}', path='/v1/logs'); self.post(packed, **{'Content-Encoding': 'gzip'})
        self.assertTrue(until(lambda: len(b.got) == 4))
        self.assertEqual([(p, h['content-type'], h.get('content-encoding'), sent) for p, h, sent in b.got],
                         [('/v1/traces', 'application/json', None, traces), ('/v1/traces', 'application/x-protobuf', None, b'\x0a\x00'),
                          ('/v1/logs', 'application/json', None, b'{"resourceLogs":[]}'), ('/v1/traces', 'application/json', 'gzip', packed)])
        self.assertEqual({h['x-mock-key'] for _, h, _ in b.got}, {self.KEY})
        self.assertEqual([self.entry()['NOBBY_SPAN_NAME'] for _ in range(2)], ['one', 'two'])
        self.assertIsNone(self.proxy.tell_sent())

    def test_a_backend_that_does_not_answer_gets_each_request_once_it_does_in_the_order_received(self):
        port = a_free_port(); s = self.sender(port)
        for n in ('a', 'b', 'c'): self.post(body(span(n)))
        self.assertTrue(until(lambda: s.failing == 'no answer' and len(s.items) == 3))      # a client gets its response before its request is queued
        e = self.proxy.tell_sent()
        self.assertEqual((e['MESSAGE'], e['NOBBY_TELEMETRY'], e['NOBBY_NOT_EXPORTED_WAITING']), ('not exported to mock: the backend is not accepting requests (no answer); queued: 3', 'not-exported', '3'))
        b = self.backend(port=port)
        self.assertTrue(until(lambda: len(b.got) == 3))
        self.assertEqual([json.loads(sent)['resourceSpans'][0]['scopeSpans'][0]['spans'][0]['name'] for _, _, sent in b.got], ['a', 'b', 'c'])
        self.assertTrue(until(lambda: self.proxy.tell_sent() is None))

    def test_when_the_queue_is_full_the_oldest_request_is_dropped_and_a_line_says_how_many(self):
        port = a_free_port(); s = self.sender(port, most=2)
        for n in ('a', 'b', 'c', 'd'): s.put('/v1/traces', 'application/json', '', n.encode())
        self.assertTrue(until(lambda: s.failing))
        e = self.proxy.tell_sent()
        self.assertIn('2 requests were dropped, the oldest first: the queue was full', e['MESSAGE']); self.assertEqual(e['NOBBY_NOT_EXPORTED_DROPPED'], '2')
        b = self.backend(port=port)
        self.assertTrue(until(lambda: len(b.got) == 2)); self.assertEqual([sent for _, _, sent in b.got], [b'c', b'd'])
        s2 = self.sender(a_free_port(), most_bytes=10)
        for n in (b'x' * 8, b'y' * 8, b'z' * 30): s2.put('/v1/traces', 'application/json', '', n)
        self.assertEqual((len(s2.items), s2.items[0][3][:1]), (1, b'z'))                     # one request larger than the queue still waits its turn

    def test_a_request_the_backend_refuses_is_not_retried_and_no_line_holds_the_key(self):
        b = self.backend(status=401); s = self.sender(b.port)
        self.post(body(span('a'))); self.post(body(span('b')))
        self.assertTrue(until(lambda: sum(s.refused.values()) == 2)); time.sleep(0.4)
        self.assertEqual(len(b.got), 2)
        e = self.proxy.tell_sent()
        self.assertEqual((e['MESSAGE'], e['NOBBY_NOT_EXPORTED_REFUSED']), ('not exported to mock: 2 requests were refused with status 401', '2'))
        self.assertNotIn(self.KEY, json.dumps(e) + json.dumps([self.entry(), self.entry()]))

    def test_a_backend_that_is_busy_is_retried_until_it_accepts_the_request(self):
        b = self.backend(status=503); s = self.sender(b.port)
        self.post(body(span('a')))
        self.assertTrue(until(lambda: len(b.got) >= 3)); self.assertEqual(s.failing, 'status 503')
        b.status = 200
        self.assertTrue(until(lambda: s.sent == 1)); n = len(b.got); time.sleep(0.4); self.assertEqual(len(b.got), n)

    def test_a_send_that_has_not_returned_is_reported_as_waiting(self):
        held = threading.Event(); self.addCleanup(held.set)
        class Slow(tp.Sender):
            def _post(self, item): held.wait(10); return 'sent', 200
        s = Slow(self.to(a_free_port()), wait=0.1); self.addCleanup(s.close); self.proxy.sender = s
        s.put('/v1/traces', 'application/json', '', b'{}')
        self.assertIsNone(self.proxy.tell_sent()); time.sleep(0.4)
        self.assertEqual(self.proxy.tell_sent()['MESSAGE'], 'not exported to mock: the backend is not accepting requests (no answer yet); queued: 1')
        held.set(); self.assertTrue(until(lambda: s.sent == 1)); self.assertIsNone(self.proxy.tell_sent())

    def test_a_backend_that_redirects_is_not_followed_so_the_key_goes_to_its_address_only(self):
        other = self.backend(); b = self.backend(status=307, to=f'http://127.0.0.1:{other.port}/v1/traces'); s = self.sender(b.port)
        self.post(body(span('a')))
        self.assertTrue(until(lambda: s.refused == {307: 1})); time.sleep(0.3)
        self.assertEqual((len(b.got), other.got), (1, []))

    def test_with_through_set_the_request_goes_to_that_address_and_names_the_backend(self):
        way = self.backend()                                                               # stands in for the egress proxy: it is asked for the backend by name
        s = tp.Sender({**self.to(0), 'address': 'http://backend.example:8080', 'through': f'127.0.0.1:{way.port}'}, again=(0.1,), wait=3); self.addCleanup(s.close)
        s.put('/v1/traces', 'application/json', '', b'{}')
        self.assertTrue(until(lambda: len(way.got) == 1))
        self.assertEqual((way.got[0][0], way.got[0][1]['x-mock-key'], way.got[0][2]), ('http://backend.example:8080/v1/traces', self.KEY, b'{}'))

    def test_proxy_variables_in_the_environment_are_ignored(self):
        b = self.backend(); old = {k: os.environ.get(k) for k in ('http_proxy', 'HTTP_PROXY')}
        os.environ['http_proxy'] = os.environ['HTTP_PROXY'] = f'http://127.0.0.1:{a_free_port()}'
        try:
            s = self.sender(b.port); s.put('/v1/traces', 'application/json', '', b'{}')
            self.assertTrue(until(lambda: len(b.got) == 1))
        finally:
            for k, v in old.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v

def named(value, key='gen_ai.agent.name'): return {'key': key, 'value': value if isinstance(value, dict) else {'stringValue': value}}
MAIL = peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', None)
SHELL = peer.Peer('user@1000.service', None, 1000, '/user.slice/user-1000.slice/user@1000.service/app.slice/x.scope', None)

class WhoseName(Base):
    """The check of gen_ai.agent.name against the sender's unit (docs/design/agent-identity.md)."""
    def setUp(self):
        super().setUp()
        self.proxy.close()
        self.units = tempfile.mkdtemp(dir=TOP); self.who, self.lookups = MAIL, 0
        for name in ('mail', 'news'):
            with open(os.path.join(self.units, f'agent-{name}.service'), 'w') as f: f.write('[Service]\n')
        def of(conn):
            self.lookups += 1
            if isinstance(self.who, Exception): raise self.who
            return self.who
        self.proxy = tp.Proxy(self.journal.write, ('127.0.0.1', 0), most=200000, connections=8, wait=2, peer=of, units=(os.path.join(TOP, 'absent'), self.units))
        threading.Thread(target=self.proxy.serve, daemon=True).start()
        self.addCleanup(self.proxy.close)

    def test_an_agents_unit_that_states_its_own_name_or_none_is_stored_with_the_name_and_the_unit(self):
        self.assertEqual(self.post(body(span(gen_ai__agent__name='mail')))[0], 200)
        e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_UNIT']), ('mail', 'agent-mail.service'))
        self.assertEqual(self.post(body(span()))[0], 200)                      # no name: the unit's
        e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_UNIT']), ('mail', 'agent-mail.service')); self.assertTrue(e['MESSAGE'].startswith('mail: '))
        doc = body(span(gen_ai__agent__name='mail')); doc['resourceSpans'][0]['resource']['attributes'].append(named('mail'))
        self.assertEqual(self.post(doc)[0], 200); self.assertEqual(self.entry()['RESOURCE_GEN_AI_AGENT_NAME'], 'mail')

    def test_the_transient_unit_of_a_manual_run_is_the_agent_and_the_entry_names_that_unit(self):
        unit = 'agent-mail.run-0123456789abcdef.service'
        self.who = peer.Peer(unit, peer.agent_of(unit), 980, f'/system.slice/{unit}', None)
        self.assertEqual(self.post(body(span()))[0], 200)
        e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_UNIT']), ('mail', unit))
        self.assertEqual(self.post(body(span(gen_ai__agent__name='news')))[0], 400)

    def test_an_agents_unit_that_states_any_other_name_anywhere_is_answered_400_and_nothing_is_stored(self):
        def on_resource(a): d = body(span()); d['resourceSpans'][0]['resource']['attributes'].append(a); return d
        def on_scope(a): d = body(span()); d['resourceSpans'][0]['scopeSpans'][0]['scope']['attributes'] = [a]; return d
        def on_event(a): s = span(); s['events'] = [{'name': 'e', 'attributes': [a]}]; return body(s)
        def on_link(a): s = span(); s['links'] = [{'traceId': 'a' * 32, 'spanId': 'b' * 16, 'attributes': [a]}]; return body(s)
        def on_span(a): s = span(gen_ai__agent__name='mail'); s['attributes'].append(a); return body(s)   # its own name first, another after
        for where in (on_resource, on_scope, on_event, on_link, on_span):
            status, _, said = self.post(where(named('news')))
            self.assertEqual(status, 400, where.__name__); self.assertIn(b'must be \\"mail\\" or absent', said); self.assertIn(b'agent-mail.service', said)
        for other in (named('other'), named('Mail'), named(''), named({'intValue': '7'}), named({'arrayValue': {'values': [{'stringValue': 'mail'}]}}), {'key': 'gen_ai.agent.name'},
                      named('news', 'GEN_AI_AGENT_NAME'), named('news', 'gen_ai-agent.name'), named('news', 'gen_ai agent name'), named('news', 'gen\u00b7ai.agent.name')):
            self.assertEqual(self.post(on_span(other))[0], 400, other)
        self.nothing_written()
        self.assertEqual(self.post(body(span(agent__name='news', gen_ai__agent__id='news', x_gen_ai__agent__name='news')))[0], 200)   # keys that are written to other fields
        self.assertEqual(self.entry()['NOBBY_AGENT'], 'mail')

    def test_a_sender_in_no_agents_unit_may_not_state_an_installed_agents_name_and_may_state_any_other(self):
        self.who = SHELL
        for name in ('mail', 'news'):
            status, _, said = self.post(body(span(gen_ai__agent__name=name)))
            self.assertEqual(status, 400); self.assertIn(b'an installed agent', said)
        d = body(span()); d['resourceSpans'][0]['resource']['attributes'].append(named('mail'))
        self.assertEqual(self.post(d)[0], 400)
        self.nothing_written(); self.there.settimeout(3)
        for name in ('trial', '', 'Mail', '../' + os.path.basename(self.units) + '/agent-mail', 'mail.service', 'a' * 300, 'mail\n'):
            self.assertEqual(self.post(body(span(gen_ai__agent__name=name)))[0], 200, name)
            e = self.entry(); self.assertEqual(e.get('NOBBY_AGENT', ''), name); self.assertNotIn('NOBBY_UNIT', e)
        self.assertEqual(self.post(body(span()))[0], 200); self.assertNotIn('NOBBY_UNIT', self.entry())
        self.who = peer.Peer(None, None, 1000, '/user.slice/user-1000.slice/session-3.scope', None)    # in no unit at all
        self.assertEqual(self.post(body(span(gen_ai__agent__name='mail')))[0], 400)
        self.assertEqual(self.post(body(span(gen_ai__agent__name='trial')))[0], 200)

    def test_an_installed_agent_is_a_unit_file_in_one_of_the_directories_and_a_masked_unit_is_one(self):
        a, b = tempfile.mkdtemp(dir=TOP), tempfile.mkdtemp(dir=TOP)
        open(os.path.join(a, 'agent-one.service'), 'w').close(); os.symlink('/dev/null', os.path.join(b, 'agent-two.service'))
        open(os.path.join(a, 'agent-three.timer'), 'w').close(); os.mkdir(os.path.join(b, 'agent-four.service.d'))
        self.assertEqual([tp.installed(n, (a, b)) for n in ('one', 'two', 'three', 'four', '', '.', '../x', 'one/', None)], [True, True, False, False, False, False, False, False, False])
        self.assertEqual(tp.UNIT_DIRS, ()); self.assertFalse(tp.installed('one'))
        self.assertIs(tp.Proxy.__init__.__defaults__[-4], None)                 # peer: the kernel's answer, peer.of, unless a test gives another
        p = tp.Proxy(lambda e: True, ('127.0.0.1', 0)); self.addCleanup(p.server.server_close); self.assertIs(p.peer, peer.of)

    def test_the_unit_is_looked_up_once_for_a_connection_and_before_a_request_is_read(self):
        c = http.client.HTTPConnection(*self.proxy.address, timeout=5); self.addCleanup(c.close)
        c.connect(); self.assertTrue(until(lambda: self.lookups == 1))                           # nothing was sent yet
        for _ in range(3):
            c.request('POST', '/v1/traces', body=json.dumps(body(span())).encode(), headers={'Content-Type': 'application/json'})
            r = c.getresponse(); r.read(); self.assertEqual(r.status, 200); self.entry()
        self.assertEqual(self.lookups, 1)

    def test_when_the_unit_cannot_be_determined_every_request_is_answered_503_and_one_entry_counts_them(self):
        self.who = peer.Unknown('the peer\'s socket was not found')
        self.assertEqual(self.post(body(span()))[0], 503)
        self.assertEqual(self.post(b'\x0a\x00', kind='application/x-protobuf')[0], 503)
        self.assertEqual(self.post({'resourceLogs': []}, path='/v1/logs')[0], 503)
        self.who = RuntimeError('x'); self.assertEqual(self.post(body(span()))[0], 503)    # any failure of the lookup is one
        self.nothing_written(); self.there.settimeout(3)
        e, = self.proxy.tell_rejected(); self.assertEqual(self.entry(), e)
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_UNIDENTIFIED_COUNT']), ('unidentified', '4')); self.assertIn('socket was not found', e['MESSAGE'])
        self.assertEqual(self.proxy.tell_rejected(), [])
        self.assertIsNone(self.proxy.tell())                                    # none of them is counted as not stored for its form

    def test_each_pair_of_unit_and_name_rejected_is_one_entry_with_its_count_and_the_pairs_above_the_limit_are_one_more(self):
        for _ in range(3): self.post(body(span(gen_ai__agent__name='news')))
        self.who = SHELL; self.post(body(span(gen_ai__agent__name='mail')))
        self.who = peer.Peer(None, None, 1000, '/user.slice/x.scope', None); self.post(body(span(gen_ai__agent__name='mail')))
        got = self.proxy.tell_rejected()
        self.assertEqual([(e['NOBBY_REJECTED_UNIT'], e['NOBBY_REJECTED_NAME'], e['NOBBY_REJECTED_COUNT']) for e in got],
                         [('', 'mail', '1'), ('agent-mail.service', 'news', '3'), ('user@1000.service', 'mail', '1')])
        self.assertTrue(all(e['NOBBY_TELEMETRY'] == 'rejected' for e in got))
        self.assertIn('3 from agent-mail.service with gen_ai.agent.name "news"; the agent of that unit is "mail"', got[1]['MESSAGE'])
        self.assertIn('1 from user@1000.service with gen_ai.agent.name "mail"; that is an installed agent', got[2]['MESSAGE'])
        self.assertIn('from a sender in no unit', got[0]['MESSAGE'])
        written = [self.entry() for _ in got]; self.assertNotIn('NOBBY_REJECTED_UNIT', written[0]); self.assertEqual(written[1]['NOBBY_REJECTED_COUNT'], '3')
        self.assertEqual(self.proxy.tell_rejected(), [])
        self.who = MAIL
        for i in range(tp.PAIRS + 5): self.proxy.reject(MAIL, f'name-{i:02}')
        self.proxy.reject(MAIL, 'name-00'); self.proxy.reject(MAIL, 'x' * 5000)
        got = self.proxy.tell_rejected()
        self.assertEqual(len(got), tp.PAIRS + 1); self.assertEqual(got[0]['NOBBY_REJECTED_COUNT'], '2')
        self.assertEqual(got[-1]['NOBBY_REJECTED_COUNT'], '6'); self.assertNotIn('NOBBY_REJECTED_NAME', got[-1])
        self.proxy.reject(MAIL, 'y' * 5000); e, = self.proxy.tell_rejected(); self.assertEqual(e['NOBBY_REJECTED_NAME'], 'y' * tp.SHOWN)

    def test_a_body_another_reader_may_read_differently_is_rejected_and_nothing_of_it_is_stored_or_forwarded(self):
        # Each of these was checked as one thing and forwarded, byte for byte, as another (an outside review of f2be888):
        # the checks read the first gzip member, the last of two equal keys, and the lowerCamelCase names only.
        b = Backend(); self.addCleanup(b.close)
        sender = tp.Sender({'name': 'mock', 'address': f'http://127.0.0.1:{b.port}', 'header': None, 'key': None, 'through': None, 'host': '127.0.0.1'}); self.addCleanup(sender.close)
        self.proxy.sender = sender
        forged = pb.traces(span=[pb.name('harness', 'nobby.source')])
        two = gzip.compress(b'') + gzip.compress(forged)
        self.assertEqual(gzip.decompress(two), forged)                              # what a reader of every member gets
        status, _, said = self.post(two, kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})
        self.assertEqual((status, json.loads(said)['message']), (400, 'the gzip body is not one complete gzip member: it ends early, or has bytes after its end'))
        whole = gzip.compress(json.dumps(body(span())).encode())
        self.assertEqual(self.post(whole[:-10], **{'Content-Encoding': 'gzip'})[0], 400)        # a member that ends early
        self.assertEqual(self.post(whole + b'x', **{'Content-Encoding': 'gzip'})[0], 400)       # bytes after its end
        mine = json.dumps(body(span(gen_ai__agent__name='news')))                   # the name of another installed agent
        twice = ('{"resourceSpans":' + mine[len('{"resourceSpans": '):-1] + ',"resourceSpans":[]}').encode()
        self.assertEqual(json.loads(twice), {'resourceSpans': []})                  # json.loads keeps the last
        status, _, said = self.post(twice)
        self.assertEqual((status, json.loads(said)['message']), (400, 'the key "resourceSpans" is in one object twice'))
        snake = {'resource_spans': [{'scope_spans': [{'spans': [{'trace_id': '0af7651916cd43dd8448eb211c80319c', 'span_id': 'b7ad6b7169203331', 'name': 'x',
                                                                   'attributes': [{'key': 'gen_ai.agent.name', 'value': {'string_value': 'news'}}]}]}]}]}
        status, _, said = self.post(snake)
        self.assertEqual(status, 400); self.assertIn('"string_value" is not a field name of OTLP/JSON: the keys are in lowerCamelCase', json.loads(said)['message'])   # the innermost object is read first
        doc = body(span()); doc['resourceSpans'][0]['scopeSpans'][0]['spans'][0]['parent_span_id'] = 'x'                  # at any depth
        self.assertEqual(self.post(doc)[0], 400)
        doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].append(named('v', 'an_attribute_key.with_underscores'))
        self.assertEqual(self.post(doc)[0], 200); self.entry()                      # an attribute's key is a value, not an object key
        until(lambda: len(b.got) == 1); time.sleep(0.3)
        self.assertEqual(len(b.got), 1); self.nothing_written()                     # of the seven requests, the last alone was forwarded and stored

    def test_the_name_of_another_agent_with_spaces_around_its_key_is_rejected_as_the_key_is(self):
        # add_json() compares keys without surrounding whitespace, so it added no gen_ai.agent.name beside " gen_ai.agent.name ".
        for key in (' gen_ai.agent.name ', '\tgen_ai.agent.name', 'gen_ai.agent.name\n'):
            doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].append(named('news', key))
            self.assertEqual(self.post(doc)[0], 400, repr(key))
            self.assertEqual(tp.names(doc), ['news'])
        self.nothing_written()

    def test_unpack_takes_one_complete_gzip_member_and_no_more(self):
        self.assertEqual(tp._unpack(gzip.compress(b'abc'), 100), b'abc')
        for bad in (gzip.compress(b'') + gzip.compress(b'abc'), gzip.compress(b'abc') + b'\0', gzip.compress(b'abc')[:-4]):
            with self.assertRaises(tp.NotOneMember): tp._unpack(bad, 100)
        with self.assertRaises(OverflowError): tp._unpack(gzip.compress(b'a' * 101), 100)

    def test_a_request_that_is_rejected_is_not_forwarded_and_one_that_is_accepted_is_forwarded_with_the_units_attributes(self):
        b = Backend(); self.addCleanup(b.close)
        sender = tp.Sender({'name': 'mock', 'address': f'http://127.0.0.1:{b.port}', 'header': None, 'key': None, 'through': None, 'host': '127.0.0.1'}); self.addCleanup(sender.close)
        self.proxy.sender = sender
        self.assertEqual(self.post(body(span(gen_ai__agent__name='news')))[0], 400)
        sent = json.dumps(body(span())).encode()
        self.assertEqual(self.post(sent)[0], 200); self.entry()
        until(lambda: len(b.got) == 1); time.sleep(0.3)
        self.assertEqual(len(b.got), 1)
        want = body(span()); want['resourceSpans'][0]['resource']['attributes'] += [named('mail'), named('agent-mail.service', 'nobby.unit'), named(tp.span_context.__version__, 'nobby.version')]
        self.assertEqual(json.loads(b.got[0][-1]), want)                        # what the harness has for the sender's unit, on the resource (docs/design/span-context.md)
        self.who = SHELL; self.assertEqual(self.post(sent)[0], 200); self.entry()
        until(lambda: len(b.got) == 2); self.assertEqual(b.got[1][-1], sent)    # a sender in no agent's unit: byte for byte

    PROTOBUF = 'application/x-protobuf'
    def requests(self, value):
        """One request of each signal and encoding that is not stored, with gen_ai.agent.name = value on an attribute list of its own."""
        return [(pb.traces(link=[pb.name(value)]), '/v1/traces', self.PROTOBUF), (pb.logs(record=[pb.name(value)]), '/v1/logs', self.PROTOBUF),
                (pb.metrics(kind='summary', point=[pb.name(value)]), '/v1/metrics', self.PROTOBUF),
                (json.dumps({'resourceLogs': [{'scopeLogs': [{'logRecords': [{'attributes': [named(value)]}]}]}]}).encode(), '/v1/logs', 'application/json'),
                (json.dumps({'resourceMetrics': [{'resource': {'attributes': [named(value)]}}]}).encode(), '/v1/metrics', 'application/json')]

    def test_protobuf_and_logs_and_metrics_from_an_agents_unit_are_accepted_with_its_own_name_and_rejected_with_another(self):
        for data, path, kind in self.requests('mail'):
            self.assertEqual(self.post(data, path=path, kind=kind), (200, kind, b'' if kind == self.PROTOBUF else b'{}'), path + kind)
        for data, path, kind in self.requests('news'):
            status, _, said = self.post(data, path=path, kind=kind)
            self.assertEqual(status, 400, path + kind); self.assertIn(b'must be \\"mail\\" or absent', said)
        self.assertEqual(self.post(pb.traces(span=[pb.kv('gen_ai.agent.name', pb.num(3, 7))]), kind=self.PROTOBUF)[0], 400)    # a value that is no string is another value
        self.nothing_written(); self.there.settimeout(3)
        told = self.proxy.tell(); self.assertEqual({k: v for k, v in told.items() if k.startswith('NOBBY_NOT_STORED_') and v},
                                                   {'NOBBY_NOT_STORED_TRACES_PROTOBUF': '1', 'NOBBY_NOT_STORED_LOGS_PROTOBUF': '1', 'NOBBY_NOT_STORED_METRICS_PROTOBUF': '1',
                                                    'NOBBY_NOT_STORED_LOGS_JSON': '1', 'NOBBY_NOT_STORED_METRICS_JSON': '1'})

    def test_the_rejected_requests_of_every_encoding_are_counted_by_unit_and_name(self):
        for data, path, kind in self.requests('news'): self.post(data, path=path, kind=kind)
        self.post(pb.traces(span=[pb.kv('gen_ai.agent.name', pb.num(3, 7))]), kind=self.PROTOBUF)
        got = {(e['NOBBY_REJECTED_UNIT'], e.get('NOBBY_REJECTED_NAME', '')): e['NOBBY_REJECTED_COUNT'] for e in self.proxy.tell_rejected()}
        self.assertEqual(got, {('agent-mail.service', 'news'): '5', ('agent-mail.service', ''): '1'})

    def test_a_sender_in_no_agents_unit_may_not_state_an_installed_agents_name_in_protobuf_or_in_logs_or_metrics(self):
        self.who = SHELL
        for data, path, kind in self.requests('mail'):
            status, _, said = self.post(data, path=path, kind=kind)
            self.assertEqual(status, 400, path + kind); self.assertIn(b'an installed agent', said)
        for data, path, kind in self.requests('trial') + [(pb.traces(span=[pb.kv('gen_ai.agent.name', pb.num(3, 7))]), '/v1/traces', self.PROTOBUF), (b'', '/v1/traces', self.PROTOBUF)]:
            self.assertEqual(self.post(data, path=path, kind=kind)[0], 200, path + kind)
        self.nothing_written()

    def test_nobby_source_is_refused_on_the_port_in_protobuf_and_in_logs_and_metrics(self):
        for where in ('resource', 'scope', 'span', 'event', 'link'):
            status, _, said = self.post(pb.traces(**{where: [pb.name('harness', 'nobby.source')]}), kind=self.PROTOBUF)
            self.assertEqual(status, 400, where); self.assertIn(b'only the harness sends', said)
        self.assertEqual(self.post(pb.logs(record=[pb.name('x', 'Nobby.Source')]), path='/v1/logs', kind=self.PROTOBUF)[0], 400)
        self.assertEqual(self.post(pb.metrics(metadata=[pb.kv('nobby.source', pb.num(2, 1))]), path='/v1/metrics', kind=self.PROTOBUF)[0], 400)
        self.assertEqual(self.post({'resourceLogs': [{'resource': {'attributes': [named('harness', 'nobby.source')]}}]}, path='/v1/logs')[0], 400)
        self.nothing_written()
        self.assertEqual(self.proxy.tell()['NOBBY_NOT_STORED_REFUSED'], '8'); self.assertEqual(self.proxy.tell_rejected(), [])

    def test_a_body_that_cannot_be_read_is_answered_400_in_either_encoding_and_for_every_signal(self):
        whole = pb.traces(span=[pb.name()])
        for data in (whole[:-1], b'\x0b', b'\xff' * 12, pb.traces(span=[pb.kv('gen_ai.agent.name', pb.text('news') + pb.text('mail'))])):
            status, _, said = self.post(data, kind=self.PROTOBUF)
            self.assertEqual(status, 400, data[:20]); self.assertIn(b'cannot be parsed as OTLP in protobuf', said)
        for path in ('/v1/logs', '/v1/metrics'):
            self.assertEqual(self.post(b'\x0a\x05ab', path=path, kind=self.PROTOBUF)[0], 400)
            for data in (b'not json', b'[1]', b'"x"'):
                status, _, said = self.post(data, path=path); self.assertEqual(status, 400, data); self.assertIn(b'cannot be parsed as OTLP in JSON', said)
        self.nothing_written(); self.assertIsNone(self.proxy.tell())            # refused, not counted as received and not stored

    def test_a_protobuf_body_that_is_gzip_is_read_and_forwarded_as_gzip(self):
        b = Backend(); self.addCleanup(b.close)
        sender = tp.Sender({'name': 'mock', 'address': f'http://127.0.0.1:{b.port}', 'header': None, 'key': None, 'through': None, 'host': '127.0.0.1'}); self.addCleanup(sender.close)
        self.proxy.sender = sender
        mine, other = gzip.compress(pb.logs(record=[pb.name('mail')])), gzip.compress(pb.logs(record=[pb.name('news')]))
        self.assertEqual(self.post(other, path='/v1/logs', kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 400)
        self.assertEqual(self.post(mine, path='/v1/logs', kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 200)
        self.assertEqual(self.post(gzip.compress(bytes(self.proxy.most + 1)), kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 413)
        self.assertTrue(until(lambda: len(b.got) == 1)); time.sleep(0.3); self.assertEqual(len(b.got), 1)
        path, headers, body = b.got[0]; self.assertEqual((path, headers['content-type'], headers['content-encoding']), ('/v1/logs', self.PROTOBUF, 'gzip'))
        want = pb.op.add(pb.logs(record=[pb.name('mail')]), [('gen_ai.agent.name', 'mail'), ('nobby.unit', 'agent-mail.service'), ('nobby.version', tp.span_context.__version__)])
        self.assertEqual(gzip.decompress(body), want)                          # from an agent's unit: with the unit's attributes (docs/design/span-context.md)
        self.who = SHELL; self.assertEqual(self.post(mine, path='/v1/logs', kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 400)    # a sender in no agent's unit may not state an installed agent's name
        plain = gzip.compress(pb.logs())
        self.assertEqual(self.post(plain, path='/v1/logs', kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 200)
        self.assertTrue(until(lambda: len(b.got) == 2)); self.assertEqual(b.got[1][-1], plain)       # and its request is forwarded as received

    def test_the_socket_of_the_harness_makes_no_lookup_and_its_spans_keep_the_name_they_state(self):
        path = os.path.join(TOP, f'h-{time.monotonic_ns()}.sock')
        self.proxy.trusted = (os.getuid(),); self.proxy.listen(path)
        threading.Thread(target=self.proxy.local.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        self.who = peer.Unknown('not looked up'); was = self.lookups
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(path); self.addCleanup(s.close)
        data = json.dumps(body(span(gen_ai__agent__name='news', nobby__source='harness'))).encode()
        s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(data) + data)
        self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 200'))
        e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_SOURCE']), ('news', 'harness')); self.assertNotIn('NOBBY_UNIT', e)
        self.assertEqual(self.lookups, was)
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(path); self.addCleanup(s.close)       # and it takes traces as JSON only
        data = pb.traces(span=[pb.name('news')])
        s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/x-protobuf\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(data) + data)
        self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 415'))

    def test_a_gzip_body_on_the_socket_of_the_harness_is_decompressed_to_that_sockets_limit_and_no_more(self):
        # It was decompressed to the port's limit, 4 MiB, on the socket whose limit and bytes held are 1 MiB (an outside review of f2be888).
        path = os.path.join(TOP, f'z-{time.monotonic_ns()}.sock')
        self.proxy.trusted = (os.getuid(),); self.proxy.listen(path)
        threading.Thread(target=self.proxy.local.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        self.proxy.harness_most = 2000; self.assertGreater(self.proxy.most, 6000)
        def send(doc):
            data = gzip.compress(json.dumps(doc).encode())
            s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(path); self.addCleanup(s.close)
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(data) + data)
            return s.recv(4096)[:12]
        self.assertEqual(send(body(span(gen_ai__agent__name='news', nobby__source='harness'))), b'HTTP/1.1 200'); self.entry()
        self.assertEqual(send(body(span('x' * 5000, gen_ai__agent__name='news', nobby__source='harness'))), b'HTTP/1.1 413')
        self.nothing_written()

    def test_a_span_the_harness_sends_on_its_socket_is_forwarded_with_host_name_and_none_of_the_units_attributes(self):
        b = Backend(); self.addCleanup(b.close)
        sender = tp.Sender({'name': 'mock', 'address': f'http://127.0.0.1:{b.port}', 'header': None, 'key': None, 'through': None, 'host': '127.0.0.1'}); self.addCleanup(sender.close)
        self.proxy.sender, self.proxy.hostname = sender, 'machine-1'
        path = os.path.join(TOP, f'n-{time.monotonic_ns()}.sock')
        self.proxy.trusted = (os.getuid(),); self.proxy.listen(path)
        threading.Thread(target=self.proxy.local.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        doc = body(span(gen_ai__agent__name='mail', nobby__source='harness'))
        self.assertTrue(self.unix(path, doc).startswith(b'HTTP/1.1 200'))
        e = self.entry(); self.assertNotIn('RESOURCE_HOST_NAME', e); self.assertNotIn('RESOURCE_NOBBY_UNIT', e)
        self.assertTrue(until(lambda: len(b.got) == 1))
        want = body(span(gen_ai__agent__name='mail', nobby__source='harness')); want['resourceSpans'][0]['resource']['attributes'].append(named('machine-1', 'host.name'))
        self.assertEqual(json.loads(b.got[0][-1]), want)

    def unix(self, path, doc):
        """POST one request on the Unix domain socket -> the first bytes of the answer, b'' when the connection was closed."""
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(path); self.addCleanup(s.close)
        data = json.dumps(doc).encode()
        try:
            s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(data) + data)
            return s.recv(4096)
        except OSError: return b''

    def test_the_socket_of_the_harness_has_mode_0666_and_accepts_the_units_of_the_key_proxy_and_the_egress_proxy(self):
        path = os.path.join(TOP, f'a-{time.monotonic_ns()}.sock')
        self.proxy.trusted = (); self.proxy.listen(path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o666)
        threading.Thread(target=self.proxy.local.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        self.assertEqual(tp.ADMITTED, ('nobby-key-proxy.service', 'nobby-host-proxy.service'))
        for n, unit in enumerate(tp.ADMITTED):
            self.who = peer.Peer(unit, None, 981 + n, f'/system.slice/{unit}', None)
            self.assertTrue(self.unix(path, body(span(sid=f'{n:016x}', gen_ai__agent__name='news', nobby__source='harness'))).startswith(b'HTTP/1.1 200'))
            e = self.entry(); self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_SOURCE']), ('news', 'harness')); self.assertNotIn('NOBBY_UNIT', e)
        self.assertEqual(self.proxy.unadmitted, 0); self.assertIsNone(self.proxy.tell_unadmitted())

    def test_the_socket_of_the_harness_closes_any_other_unit_and_a_peer_whose_unit_is_not_determined_and_counts_them(self):
        path = os.path.join(TOP, f'b-{time.monotonic_ns()}.sock')
        self.proxy.trusted = (); self.proxy.listen(path)
        threading.Thread(target=self.proxy.local.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        others = (MAIL, peer.Peer('nobby-telemetry-proxy.service', None, 983, '/system.slice/nobby-telemetry-proxy.service', None),
                  peer.Peer(None, None, 1000, '/user.slice/user-1000.slice/session-3.scope', None), peer.Unknown('the peer has no pidfd'), RuntimeError('x'))
        for n, who in enumerate(others):
            self.who = who
            self.assertFalse(self.unix(path, body(span(sid=f'{n + 16:016x}', gen_ai__agent__name='news', nobby__source='harness'))).startswith(b'HTTP/1.1 200'))
        self.assertTrue(until(lambda: self.proxy.unadmitted == len(others)))
        self.nothing_written()
        e = self.proxy.tell_unadmitted()
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_NOT_ADMITTED_COUNT']), ('not-admitted', str(len(others))))
        self.assertEqual(self.entry()['NOBBY_NOT_ADMITTED_COUNT'], str(len(others)))
        self.assertIsNone(self.proxy.tell_unadmitted())

class HarnessKeys(Base):
    """A request that states a key only the harness states (docs/design/span-context.md, decision 3)."""
    RUN = '5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f'
    SHOWN = {'ExecStart': '{ path=/usr/libexec/nobby-agents-harness/sandbox ; argv[]=/usr/libexec/nobby-agents-harness/sandbox --model claude -- /usr/bin/true ; ignore_errors=no }',
             'TriggeredBy': 'agent-mail.timer', 'Restart': 'no', 'Environment': 'NOBBY_AGENT=mail NOBBY_AGENT_KIND=hermes', 'MemoryMax': '1073741824', 'IPAddressDeny': ''}
    PROTOBUF = 'application/x-protobuf'
    def setUp(self):
        super().setUp()
        self.proxy.close()
        self.shown, self.reads = dict(self.SHOWN), 0
        def show(unit, *properties): self.reads += 1; return dict(self.shown)
        self.who = peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', self.RUN)
        self.proxy = tp.Proxy(self.journal.write, ('127.0.0.1', 0), most=200000, connections=8, wait=2, peer=lambda conn: self.who, units=(),
                              context=span_context.Context(show=show, hosts=os.path.join(TOP, 'no-hosts'), commands=lambda unit: systemd_mock.commands_of(self.shown.get('ExecStart'))))
        threading.Thread(target=self.proxy.serve, daemon=True).start()
        self.addCleanup(self.proxy.close)

    def test_the_same_value_is_accepted_and_another_is_rejected_with_400_and_not_stored(self):
        same = dict(nobby__run_id=self.RUN, nobby__unit='agent-mail.service', nobby__agent__kind='hermes', nobby__agent__mode='scheduled', nobby__model__service='claude',
                    nobby__network__limited=False, nobby__memory__max=1073741824, nobby__version=tp.span_context.__version__)
        self.assertEqual(self.post(body(span(**same)))[0], 200); self.entry()
        for key, other in (('nobby.run_id', 'f' * 32), ('nobby.unit', 'agent-news.service'), ('nobby.agent.kind', 'other'), ('nobby.agent.mode', 'daemon'),
                           ('nobby.model.service', 'local'), ('nobby.network.limited', True), ('nobby.network.limited', 'false'), ('nobby.memory.max', 1),
                           ('nobby.memory.max', '1073741824'), ('nobby.version', '0.0.1'), ('nobby.network.allowed_hosts', 3), (' Nobby.Unit ', 'x')):
            status, _, said = self.post(body(span(**{key.replace('.', '__'): other})))
            self.assertEqual(status, 400, key); self.assertIn(f'{key.strip().lower()} is an attribute the harness sets for the unit agent-mail.service', json.loads(said)['message'])
        self.nothing_written(); self.there.settimeout(3)
        doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].append({'key': 'nobby.agent.kind', 'value': {'stringValue': 'x'}})
        self.assertEqual(self.post(doc)[0], 400)                                # on a resource too
        doc = body(span()); doc['resourceSpans'][0]['scopeSpans'][0]['spans'][0]['events'] = [{'attributes': [{'key': 'nobby.unit', 'value': {'stringValue': 'x'}}]}]
        self.assertEqual(self.post(doc)[0], 400)                                # and on a span event
        self.assertEqual(self.post(body(span(nobby__agent='mail', nobby__other='x')))[0], 200)    # a key that is not one of them

    def test_nobby_source_written_with_another_separator_is_refused_as_it_is_stored_in_the_same_field(self):
        # nobby_source and nobby-source are written to the journal field SPAN_NOBBY_SOURCE, as nobby.source is (the security review of 0.8.6).
        for key in ('nobby_source', 'nobby-source', 'NOBBY.Source', ' nobby source '):
            doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].append(named('harness', key))
            status, _, said = self.post(doc)
            self.assertEqual(status, 400, key); self.assertIn(b'nobby.source', said)
        self.nothing_written()

    def test_a_check_that_fails_with_an_error_stores_nothing_and_is_answered_503_and_counted(self):
        # Through commit 363bd34 each of the three went on as if the check had found nothing.
        def fails(*a, **k): raise RuntimeError('a defect')
        for module, name in ((tp, 'count_spans'), (tp, 'has_run_span'), (tp.span_context, 'differs')):
            was = getattr(module, name); setattr(module, name, fails)
            try: status, _, said = self.post(body(span()))
            finally: setattr(module, name, was)
            self.assertEqual((status, json.loads(said)['message']), (503, 'the telemetry proxy could not check this request, and stores nothing of it'), name)
        self.nothing_written(); self.there.settimeout(3)
        e = [x for x in self.proxy.tell_rejected() if x.get('NOBBY_REJECTED_KEY') == 'check'][0]
        self.assertEqual((e['NOBBY_REJECTED_UNIT'], e['NOBBY_REJECTED_COUNT']), ('agent-mail.service', '3'))
        self.assertIn('requests rejected because a check of them failed with an error in the telemetry proxy: 3 from agent-mail.service', e['MESSAGE'])
        self.assertEqual(self.post(body(span()))[0], 200); self.entry()

    def test_a_key_that_is_written_to_the_journal_field_of_one_of_them_is_that_key(self):
        # field() writes `nobby.unit`, `nobby-unit` and `Nobby_Unit` to one journal field. Through commit abd35f9 the rule
        # compared the exact key, and the sender's value, which precedes the appended one, was the value of the field (issue 88).
        for key, other in (('nobby-unit', 'agent-other.service'), ('nobby_run_id', 'f' * 32), ('NOBBY/AGENT/KIND', 'x'), ('nobby unit', 'x'), ('nobby\u00e9unit', 'x'), (' nobby:version\t', '0')):
            for where in ('span', 'resource'):
                doc = body(span(**({key: other} if where == 'span' else {})))
                if where == 'resource': doc['resourceSpans'][0]['resource']['attributes'].insert(0, named(other, key))
                status, _, said = self.post(doc)
                self.assertEqual(status, 400, (key, where)); self.assertIn('is an attribute the harness sets', json.loads(said)['message'])
        self.nothing_written(); self.there.settimeout(3)
        doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].insert(0, named('agent-mail.service', 'Nobby_Unit'))    # the same value: accepted
        self.assertEqual(self.post(doc)[0], 200); self.assertEqual(self.entry()['RESOURCE_NOBBY_UNIT'], 'agent-mail.service')
        self.assertEqual(self.post(body(span(nobbyunit='x', nobby__units='y')))[0], 200)       # another field: not one of them

    def test_the_entry_has_the_units_values_in_their_fields_whatever_the_resource_states_and_the_run_id_in_a_field_of_its_own(self):
        doc = {'resourceSpans': [{'resource': {'attributes': [named('agent-other.service', 'nobby-unit'), named('f' * 32, 'nobby_run_id'), named('x', 'nobby-agent-kind'), named('agents', 'service.name')]},
                                  'scopeSpans': [{'spans': [span(), 'not a span']}]}]}
        values = {'gen_ai.agent.name': 'mail', 'nobby.unit': 'agent-mail.service', 'nobby.run_id': self.RUN, 'nobby.network.limited': True, 'nobby.memory.max': 5}
        e, = tp.entries(doc, '', 'agent-mail.service', 'mail', values)
        self.assertEqual({k: e[k] for k in e if k.startswith('RESOURCE_')},
                         {'RESOURCE_NOBBY_UNIT': 'agent-mail.service', 'RESOURCE_NOBBY_RUN_ID': self.RUN, 'RESOURCE_NOBBY_AGENT_KIND': 'x', 'RESOURCE_SERVICE_NAME': 'agents',
                          'RESOURCE_GEN_AI_AGENT_NAME': 'mail', 'RESOURCE_NOBBY_NETWORK_LIMITED': 'true', 'RESOURCE_NOBBY_MEMORY_MAX': '5'})
        self.assertEqual((e['NOBBY_RUN_ID'], e['NOBBY_UNIT'], e['NOBBY_AGENT']), (self.RUN, 'agent-mail.service', 'mail'))
        e, = tp.entries(doc)                                                    # no values: a sender in no agent's unit, or the harness's socket
        self.assertEqual((e['RESOURCE_NOBBY_UNIT'], e['NOBBY_RUN_ID']), ('agent-other.service', ''))        # an empty field is not written
        # through the service: a key whose value could not be determined is stored as stated, and NOBBY_RUN_ID is then absent
        self.who = peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', None)
        doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'].append(named('f' * 32, 'nobby_run_id'))
        self.assertEqual(self.post(doc)[0], 200); e = self.entry()
        self.assertEqual((e['RESOURCE_NOBBY_RUN_ID'], e.get('NOBBY_RUN_ID'), e['RESOURCE_NOBBY_UNIT']), ('f' * 32, None, 'agent-mail.service'))

    def test_a_span_with_the_ids_of_a_run_span_is_rejected_in_both_encodings_whichever_units_run_it_names(self):
        # A run span's IDs are the invocation ID and its first 16 digits (run_span.py). An agent knows its own, and its span was stored first (issue 89).
        # Through commit c07a86b only the sender's own run was checked: the run span of another unit, and any from a sender with no invocation ID, were accepted.
        other = 'c0ffee' + 'd' * 26
        for trace, sid in ((self.RUN, self.RUN[:16]), (self.RUN.upper(), self.RUN[:16].upper()), (f' {self.RUN} ', self.RUN[:16]), (other, other[:16])):
            status, _, said = self.post(body(span(), span(trace=trace, sid=sid, name='invoke_agent mail')))
            self.assertEqual(status, 400, trace); self.assertIn('which are the IDs of a run span, and only the harness sends a run span', json.loads(said)['message'])
        self.nothing_written(); self.there.settimeout(3)
        for trace, sid in ((self.RUN, 'b' * 16), ('a' * 31 + 'e', self.RUN[:16]), (self.RUN, self.RUN[16:]), (self.RUN, self.RUN[1:17])):      # a child of the run span has its trace ID and another span ID
            self.assertEqual(self.post(body(span(trace=trace, sid=sid, parent=self.RUN[:16])))[0], 200, (trace, sid)); self.entry()
        run, first = bytes.fromhex(self.RUN), bytes.fromhex(self.RUN[:16])
        def request(trace, sid): return pb.ld(1, pb.ld(2, pb.ld(2, pb.ld(1, b'\x01' * 16) + pb.ld(2, b'\x02' * 8) + pb.ld(5, b'a')) + pb.ld(2, pb.ld(1, trace) + pb.ld(2, sid) + pb.ld(5, b'b'))))
        self.assertEqual(self.post(request(run, first), kind=self.PROTOBUF)[0], 400)
        self.assertEqual(self.post(request(bytes.fromhex(other), bytes.fromhex(other[:16])), kind=self.PROTOBUF)[0], 400)
        self.assertEqual(self.post(request(run, b'\x02' * 8), kind=self.PROTOBUF)[0], 200)
        self.assertEqual(self.post(request(run, first), path='/v1/logs', kind=self.PROTOBUF)[0], 200)     # logs have no span
        e = [x for x in self.proxy.tell_rejected() if x.get('NOBBY_REJECTED_KEY') == 'span_id'][0]
        self.assertEqual((e['NOBBY_REJECTED_UNIT'], e['NOBBY_REJECTED_COUNT']), ('agent-mail.service', '6'))
        self.assertIn('with the IDs of a run span, which only the harness sends: 6 from agent-mail.service', e['MESSAGE'])
        # every other sender on this port: another agent's unit naming this unit's run, a unit with no invocation ID, a hand-written unit, and a process in no unit
        for who in (peer.Peer('agent-news.service', 'news', 981, '/system.slice/agent-news.service', 'c' * 32),
                    peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', None),
                    peer.Peer('other.service', None, 1000, '/system.slice/other.service', None), peer.Peer(None, None, 1000, '/user.slice', None)):
            self.who = who
            self.assertEqual(self.post(body(span(trace=self.RUN, sid=self.RUN[:16])))[0], 400, who)
        counted = {x['NOBBY_REJECTED_UNIT']: x for x in self.proxy.tell_rejected() if x.get('NOBBY_REJECTED_KEY') == 'span_id'}
        self.assertEqual(sorted(counted), ['', 'agent-mail.service', 'agent-news.service', 'other.service'])
        self.assertIn('1 from a sender in no unit', counted['']['MESSAGE'])

    def test_the_harness_sends_a_run_span_on_its_own_socket(self):
        self.assertTrue(tp.has_run_span(body(span(trace=self.RUN, sid=self.RUN[:16]))))
        self.assertFalse(tp.has_run_span(body(span(trace=self.RUN, sid='b' * 16)))); self.assertFalse(tp.has_run_span({'resourceSpans': [{'scopeSpans': [{'spans': [{}, 'x']}]}]}))
        self.assertFalse(tp.has_run_span(body(span(trace='', sid=''))))                # two absent IDs are not a run span's

    def test_the_rejections_are_counted_for_each_unit_and_key_and_written_as_entries(self):
        for n in range(3): self.post(body(span(nobby__unit='x')))
        self.post(body(span(nobby__agent__kind='x')))
        out = self.proxy.tell_rejected()
        self.assertEqual([(e['NOBBY_REJECTED_UNIT'], e['NOBBY_REJECTED_KEY'], e['NOBBY_REJECTED_COUNT'], e['NOBBY_TELEMETRY']) for e in out],
                         [('agent-mail.service', 'nobby.agent.kind', '1', 'rejected'), ('agent-mail.service', 'nobby.unit', '3', 'rejected')])
        self.assertIn('3 from agent-mail.service with another value of nobby.unit than the harness has for that unit', out[1]['MESSAGE'])
        self.assertEqual(self.proxy.tell_rejected(), [])

    def test_a_key_whose_value_could_not_be_determined_is_not_checked(self):
        self.shown = {}                                                         # systemctl show failed
        self.assertEqual(self.post(body(span(nobby__agent__kind='anything', nobby__memory__max=5)))[0], 200)
        self.assertEqual(self.post(body(span(nobby__unit='x')))[0], 400)        # known without systemctl
        self.who = peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', None)     # the kernel gave no invocation ID
        self.assertEqual(self.post(body(span(nobby__run_id='f' * 32)))[0], 200)

    def test_the_properties_are_read_once_for_an_invocation_id_and_again_for_the_next(self):
        for n in range(3): self.assertEqual(self.post(body(span(sid=f'{n:016x}')))[0], 200)
        self.assertEqual(self.reads, 1)
        self.who = peer.Peer('agent-mail.service', 'mail', 980, '/system.slice/agent-mail.service', 'a' * 32)
        self.post(body(span())); self.assertEqual(self.reads, 2)

    def test_in_protobuf_a_string_equal_to_the_harnesss_is_accepted_and_any_other_value_is_rejected_for_every_signal(self):
        ok = pb.traces(span=[pb.kv('nobby.run_id', pb.text(self.RUN)), pb.kv('nobby.unit', pb.text('agent-mail.service'))])
        self.assertEqual(self.post(ok, kind=self.PROTOBUF)[0], 200)
        for data, path in ((pb.traces(span=[pb.kv('nobby.run_id', pb.text('f' * 32))]), '/v1/traces'), (pb.traces(resource=[pb.kv('nobby.agent.kind', pb.text('x'))]), '/v1/traces'),
                           (pb.logs(record=[pb.kv('nobby.unit', pb.text('x'))]), '/v1/logs'), (pb.metrics(resource=[pb.kv('NOBBY.Agent.Mode', pb.text('daemon'))]), '/v1/metrics')):
            status, _, said = self.post(data, path=path, kind=self.PROTOBUF)
            self.assertEqual(status, 400, path); self.assertIn('is an attribute the harness sets', json.loads(said)['message'])
        self.assertEqual(self.post(pb.traces(span=[pb.kv('nobby.agent', pb.text('x'))]), kind=self.PROTOBUF)[0], 200)

    def backend(self):
        b = Backend(); self.addCleanup(b.close)
        s = tp.Sender({'name': 'mock', 'address': f'http://127.0.0.1:{b.port}', 'header': None, 'key': None, 'through': None, 'host': '127.0.0.1'}); self.addCleanup(s.close)
        self.proxy.sender = s
        return b
    ADDED = [('gen_ai.agent.name', {'stringValue': 'mail'}), ('nobby.unit', {'stringValue': 'agent-mail.service'}), ('nobby.run_id', {'stringValue': RUN}),
             ('nobby.version', {'stringValue': tp.span_context.__version__}), ('nobby.agent.kind', {'stringValue': 'hermes'}), ('nobby.agent.mode', {'stringValue': 'scheduled'}),
             ('nobby.model.service', {'stringValue': 'claude'}), ('nobby.network.limited', {'boolValue': False}), ('nobby.memory.max', {'intValue': '1073741824'})]

    PLAIN = {'gen_ai.agent.name': 'mail', 'nobby.unit': 'agent-mail.service', 'nobby.run_id': RUN, 'nobby.version': tp.span_context.__version__, 'nobby.agent.kind': 'hermes',
             'nobby.agent.mode': 'scheduled', 'nobby.model.service': 'claude', 'nobby.network.limited': False, 'nobby.memory.max': 1073741824}

    def test_the_attributes_are_on_each_resource_of_the_forwarded_request_and_in_the_journal_entry(self):
        b = self.backend()
        doc = body(span()); doc['resourceSpans'].append({'scopeSpans': [{'spans': [span(sid='c' * 16)]}]})      # a second, with no resource
        doc['later'] = {'member': [1, 2.5, None, 'é']}                         # a member this process does not know is kept
        self.assertEqual(self.post(doc)[0], 200)
        first, second = self.entry(), self.entry()
        for e in (first, second):
            self.assertEqual({k: e[k] for k in e if k.startswith('RESOURCE_NOBBY_') or k == 'RESOURCE_GEN_AI_AGENT_NAME'},
                             {'RESOURCE_GEN_AI_AGENT_NAME': 'mail', 'RESOURCE_NOBBY_UNIT': 'agent-mail.service', 'RESOURCE_NOBBY_RUN_ID': self.RUN, 'RESOURCE_NOBBY_VERSION': tp.span_context.__version__,
                              'RESOURCE_NOBBY_AGENT_KIND': 'hermes', 'RESOURCE_NOBBY_AGENT_MODE': 'scheduled', 'RESOURCE_NOBBY_MODEL_SERVICE': 'claude',
                              'RESOURCE_NOBBY_NETWORK_LIMITED': 'false', 'RESOURCE_NOBBY_MEMORY_MAX': '1073741824'})
        self.assertEqual(first['RESOURCE_SERVICE_NAME'], 'agents'); self.assertEqual((first['NOBBY_AGENT'], first['NOBBY_UNIT']), ('mail', 'agent-mail.service'))
        self.assertEqual([(a['key'], a['value']) for a in json.loads(first['NOBBY_SPAN_JSON'])['resource']['attributes'][1:]], self.ADDED)
        until(lambda: len(b.got) == 1)
        got = json.loads(b.got[0][-1])
        self.assertEqual([(a['key'], a['value']) for a in got['resourceSpans'][0]['resource']['attributes']], [('service.name', {'stringValue': 'agents'})] + self.ADDED)
        self.assertEqual([(a['key'], a['value']) for a in got['resourceSpans'][1]['resource']['attributes']], self.ADDED)
        self.assertEqual(got['later'], doc['later']); self.assertEqual(got['resourceSpans'][0]['scopeSpans'], doc['resourceSpans'][0]['scopeSpans'])

    def test_a_key_the_resource_states_is_not_added_a_second_time(self):
        b = self.backend()
        doc = body(span()); doc['resourceSpans'][0]['resource']['attributes'] += [named('mail'), named(self.RUN, ' Nobby.Run_ID ')]
        self.assertEqual(self.post(doc)[0], 200); self.entry(); until(lambda: len(b.got) == 1)
        keys = [a['key'] for a in json.loads(b.got[0][-1])['resourceSpans'][0]['resource']['attributes']]
        self.assertEqual(keys, ['service.name', 'gen_ai.agent.name', ' Nobby.Run_ID '] + [k for k, _ in self.ADDED if k not in ('gen_ai.agent.name', 'nobby.run_id')])

    def test_logs_and_metrics_as_json_are_forwarded_with_the_attributes_and_a_gzip_request_is_forwarded_as_gzip(self):
        b = self.backend()
        self.assertEqual(self.post({'resourceLogs': [{'scopeLogs': []}]}, path='/v1/logs')[0], 200)
        self.assertEqual(self.post({'resourceMetrics': [{'resource': {}, 'scopeMetrics': []}]}, path='/v1/metrics')[0], 200)
        self.assertEqual(self.post(gzip.compress(json.dumps(body(span())).encode()), **{'Content-Encoding': 'gzip'})[0], 200); self.entry()
        until(lambda: len(b.got) == 3)
        by = {path: (headers, data) for path, headers, data in b.got}
        self.assertEqual([(a['key'], a['value']) for a in json.loads(by['/v1/logs'][1])['resourceLogs'][0]['resource']['attributes']], self.ADDED)
        self.assertEqual([(a['key'], a['value']) for a in json.loads(by['/v1/metrics'][1])['resourceMetrics'][0]['resource']['attributes']], self.ADDED)
        self.assertEqual(by['/v1/traces'][0].get('content-encoding'), 'gzip')
        self.assertEqual([a['key'] for a in json.loads(gzip.decompress(by['/v1/traces'][1]))['resourceSpans'][0]['resource']['attributes']], ['service.name'] + [k for k, _ in self.ADDED])

    def test_with_a_failed_read_the_first_four_are_added(self):
        b = self.backend(); self.shown = {}
        self.assertEqual(self.post(body(span()))[0], 200); self.entry(); until(lambda: len(b.got) == 1)
        self.assertEqual([a['key'] for a in json.loads(b.got[0][-1])['resourceSpans'][0]['resource']['attributes']], ['service.name', 'gen_ai.agent.name', 'nobby.unit', 'nobby.run_id', 'nobby.version'])

    def test_a_protobuf_request_is_forwarded_with_the_attributes_for_every_signal_and_as_gzip_when_it_was(self):
        b = self.backend()
        want = pb.op.add(pb.traces(span=[pb.kv('a', pb.text('b'))]), [(k, self.PLAIN[k]) for k, _ in self.ADDED])
        data = pb.traces(span=[pb.kv('a', pb.text('b'))])
        self.assertEqual(self.post(data, kind=self.PROTOBUF)[0], 200); until(lambda: len(b.got) == 1)
        self.assertEqual(b.got[0][-1], want); self.assertNotEqual(want, data)
        for key in (b'gen_ai.agent.name', b'nobby.unit', b'nobby.run_id', self.RUN.encode(), b'nobby.memory.max', b'nobby.network.limited'): self.assertIn(key, want)
        self.assertEqual(self.post(pb.logs(), path='/v1/logs', kind=self.PROTOBUF)[0], 200)
        self.assertEqual(self.post(pb.metrics(), path='/v1/metrics', kind=self.PROTOBUF)[0], 200)
        self.assertEqual(self.post(gzip.compress(data), kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 200)
        until(lambda: len(b.got) == 4)
        by = {path: (headers, got) for path, headers, got in b.got[1:]}
        self.assertEqual(by['/v1/logs'][1], pb.op.add(pb.logs(), [(k, self.PLAIN[k]) for k, _ in self.ADDED]))
        self.assertEqual(by['/v1/metrics'][1], pb.op.add(pb.metrics(), [(k, self.PLAIN[k]) for k, _ in self.ADDED]))
        self.assertEqual(by['/v1/traces'][0].get('content-encoding'), 'gzip'); self.assertEqual(gzip.decompress(by['/v1/traces'][1]), want)
        self.nothing_written()                                                  # a protobuf span is not stored (issue 66)
        self.who = SHELL; self.assertEqual(self.post(data, kind=self.PROTOBUF)[0], 200); until(lambda: len(b.got) == 5); self.assertEqual(b.got[4][-1], data)

    def test_host_name_is_added_to_each_resource_of_the_forwarded_request_that_states_none_and_not_to_the_journal_entry(self):
        b = self.backend(); self.proxy.hostname = 'machine-1'
        doc = body(span()); doc['resourceSpans'].append({'resource': {'attributes': [named('theirs', 'host.name')]}, 'scopeSpans': [{'spans': [span(sid='c' * 16)]}]})
        self.assertEqual(self.post(doc)[0], 200)
        for e in (self.entry(), self.entry()): self.assertNotEqual(e.get('RESOURCE_HOST_NAME'), 'machine-1'); self.assertNotIn('machine-1', e['NOBBY_SPAN_JSON'])
        until(lambda: len(b.got) == 1); got = json.loads(b.got[0][-1])['resourceSpans']
        self.assertEqual([(a['key'], a['value']) for a in got[0]['resource']['attributes']], [('service.name', {'stringValue': 'agents'})] + self.ADDED + [('host.name', {'stringValue': 'machine-1'})])
        self.assertEqual([a['value'] for a in got[1]['resource']['attributes'] if a['key'] == 'host.name'], [{'stringValue': 'theirs'}])
        data = pb.traces(span=[pb.kv('a', pb.text('b'))])                       # protobuf: the unit's attributes, then host.name
        self.assertEqual(self.post(data, kind=self.PROTOBUF)[0], 200); until(lambda: len(b.got) == 2)
        self.assertEqual(b.got[1][-1], pb.op.add(pb.op.add(data, [(k, self.PLAIN[k]) for k, _ in self.ADDED]), [('host.name', 'machine-1')]))
        self.who = SHELL                                                        # a sender in no agent's unit: host.name alone, in both encodings
        self.assertEqual(self.post(body(span()))[0], 200); self.entry(); until(lambda: len(b.got) == 3)
        self.assertEqual([a['key'] for a in json.loads(b.got[2][-1])['resourceSpans'][0]['resource']['attributes']], ['service.name', 'host.name'])
        self.assertEqual(self.post(gzip.compress(data), kind=self.PROTOBUF, **{'Content-Encoding': 'gzip'})[0], 200); until(lambda: len(b.got) == 4)
        self.assertEqual(gzip.decompress(b.got[3][-1]), pb.op.add(data, [('host.name', 'machine-1')]))
        self.proxy.hostname = None                                              # --no-host-name: as received
        sent = json.dumps(body(span())).encode(); self.assertEqual(self.post(sent)[0], 200); self.entry(); until(lambda: len(b.got) == 5); self.assertEqual(b.got[4][-1], sent)

    def test_a_request_with_more_resources_than_the_limit_is_stored_and_forwarded_as_received_and_counted(self):
        b = self.backend()
        sent = json.dumps({'resourceSpans': [{'scopeSpans': []}] * (span_context.RESOURCES + 1) + body(span())['resourceSpans']}).encode()
        self.assertEqual(self.post(sent)[0], 200)
        e = self.entry()                                                        # the entry's fields have the unit's values; the request as stored and as forwarded has none added
        self.assertEqual((e['RESOURCE_NOBBY_UNIT'], e['NOBBY_RUN_ID']), ('agent-mail.service', self.RUN)); self.assertNotIn('nobby.unit', e['NOBBY_SPAN_JSON'])
        until(lambda: len(b.got) == 1); self.assertEqual(b.got[0][-1], sent)
        e, = self.proxy.tell_rejected(); self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_NOT_ADDED_COUNT']), ('not-added', '1'))

    def test_a_sender_in_no_agents_unit_is_not_checked_for_these_keys(self):
        self.who = SHELL
        self.assertEqual(self.post(body(span(nobby__unit='x', nobby__run_id='y')))[0], 200)
        self.assertEqual(self.reads, 0)

class Settings(unittest.TestCase):
    def setUp(self):
        self.etc = os.environ['NOBBY_AGENTS_ETC']; shutil.rmtree(self.etc, ignore_errors=True); os.makedirs(os.path.join(self.etc, 'telemetry-backends'))
        self.shipped = os.path.join(TOP, 'shipped'); shutil.rmtree(self.shipped, ignore_errors=True); os.makedirs(self.shipped)
        os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = self.shipped
        self.held = os.path.join(TOP, 'held'); shutil.rmtree(self.held, ignore_errors=True); os.makedirs(self.held)
    def write(self, path, text):
        with open(path, 'w') as f: f.write(text)
    def settings(self, text): self.write(os.path.join(self.etc, 'telemetry.conf'), text)
    def owners(self, name, text): self.write(os.path.join(self.etc, 'telemetry-backends', f'{name}.conf'), text)
    def packaged(self, name, text): self.write(os.path.join(self.shipped, f'{name}.conf'), text)
    def key(self, text): self.write(os.path.join(self.held, tp.CREDENTIAL), text)

    def test_with_no_settings_or_no_backend_named_nothing_is_forwarded(self):
        self.assertIsNone(tp.export()); self.settings('[export]\n'); self.assertIsNone(tp.export())

    def test_a_backend_the_package_ships_is_found_by_name_and_its_key_is_the_units_credential(self):
        self.packaged('example', '[backend]\naddress = https://api.example.com/\nheader = x-example-key\n'); self.key('  abc123\n')
        self.settings('[export]\nbackend = example\nthrough = 127.0.1.2:9401\n')
        to = tp.export(self.held)
        self.assertEqual({k: to[k] for k in ('name', 'address', 'header', 'host', 'port', 'through', 'key')},
                         {'name': 'example', 'address': 'https://api.example.com', 'header': 'x-example-key', 'host': 'api.example.com', 'port': 443, 'through': '127.0.1.2:9401', 'key': 'abc123'})

    def test_host_name_is_yes_unless_the_settings_say_no_and_any_other_value_is_an_error(self):
        self.packaged('example', '[backend]\naddress = http://127.0.0.1:4320\n')
        for text, want in (('', True), ('host_name = yes\n', True), ('host_name = no\n', False)):
            self.settings('[export]\nbackend = example\n' + text); self.assertIs(tp.export(self.held)['host_name'], want, text)
        self.settings('[export]\nbackend = example\nhost_name = maybe\n')
        with self.assertRaises(tp.config.ConfigError) as e: tp.export(self.held)
        self.assertIn('"host_name" is yes or no', str(e.exception))

    def test_the_owners_file_takes_precedence_over_the_packages_and_a_backend_with_no_header_has_no_key(self):
        self.packaged('example', '[backend]\naddress = https://api.example.com\nheader = x-example-key\n')
        self.owners('example', '[backend]\naddress = http://127.0.0.1:4320\n')
        self.settings('[export]\nbackend = example\n')
        to = tp.export(self.held)
        self.assertEqual((to['address'], to['header'], to['key'], to['through'], to['port']), ('http://127.0.0.1:4320', None, None, None, 4320))

    def test_a_backend_that_requires_a_key_and_a_service_that_holds_none_cannot_be_parsed_and_says_how_to_set_it(self):
        self.packaged('example', '[backend]\naddress = https://api.example.com\nheader = x-example-key\n'); self.settings('[export]\nbackend = example\n')
        for held in (None, '', '\n', 'two\nlines', 'kéy'):
            if held is not None: self.key(held)
            with self.assertRaises(tp.config.ConfigError, msg=repr(held)) as c: tp.export(self.held)
            self.assertIn('sudo nobby telemetry export example', str(c.exception))

    def test_what_cannot_be_parsed_as_a_backend_or_as_settings_is_refused(self):
        self.settings('[export]\nbackend = nowhere\n')
        with self.assertRaises(tp.config.ConfigError) as c: tp.export(self.held)
        self.assertIn('there is no backend named "nowhere"', str(c.exception))
        for bad in ('[backend]\naddress = api.example.com\n', '[backend]\naddress = ftp://example.com\n', '[backend]\naddress = https://user:pw@example.com\n', '[backend]\naddress = https://example.com/?a=1\n',
                    '[backend]\naddress = https://example.com\nheader = two words\n', '[backend]\nheader = x\n', '[other]\naddress = https://example.com\n', '[backend]\naddress = https://example.com\nkey = abc\n'):
            self.owners('odd', bad); self.settings('[export]\nbackend = odd\n')
            with self.assertRaises(tp.config.ConfigError, msg=bad): tp.export(self.held)
        self.owners('fine', '[backend]\naddress = https://example.com\n')
        for bad in ('[export]\nbackend = Fine\n', '[export]\nbackend = ../fine\n', '[export]\nbackend = fine\nthrough = example.com:9401\n', '[export]\nbackend = fine\nthrough = 10.0.0.1:9401\n', '[other]\nbackend = fine\n', '[export]\nbackend = fine\nkey = abc\n'):
            self.settings(bad)
            with self.assertRaises(tp.config.ConfigError, msg=bad): tp.export(self.held)

class Service(unittest.TestCase):
    def test_when_the_port_is_in_use_it_does_not_start_and_says_so_with_its_own_status(self):
        other = socket.socket(); other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); other.bind(('127.0.0.1', 0)); other.listen(1)
        import contextlib, io
        said = io.StringIO()
        journal = tp.Journal(os.path.join(TOP, 'nowhere'))
        with contextlib.redirect_stderr(said): status = tp.run(other.getsockname(), journal=journal)
        other.close(); journal.close()
        self.assertEqual(status, tp.TAKEN); self.assertIn('is in use by another program', said.getvalue())

    def test_it_makes_one_lookup_before_it_serves_and_does_not_start_when_that_fails(self):
        self.assertIsNone(tp.identifies())                                      # this process, on this machine
        def fails(conn): raise peer.Unknown('NETLINK_SOCK_DIAG: Address family not supported by protocol')
        self.assertIn('NETLINK_SOCK_DIAG', tp.identifies(fails))
        import contextlib, io
        wrote, said = [], io.StringIO()
        class J:
            path = 'x'
            def write(self, e): wrote.append(e); return True
        port = a_free_port(); was = tp.identifies; self.addCleanup(setattr, tp, 'identifies', was); tp.identifies = lambda: 'no netlink'
        with contextlib.redirect_stderr(said): status = tp.run(('127.0.0.1', port), journal=J(), path=os.path.join(TOP, 'never.sock'))
        self.assertEqual(status, tp.UNIDENTIFIED); self.assertIn('no netlink', said.getvalue()); self.assertIn('does not start', said.getvalue())
        self.assertEqual([(e['NOBBY_TELEMETRY'], e['PRIORITY']) for e in wrote], [('unidentified', '3')])
        self.assertFalse(os.path.exists(os.path.join(TOP, 'never.sock')))
        s = socket.socket(); s.bind(('127.0.0.1', port)); s.close()             # the port is free again

    def test_what_was_counted_and_not_yet_reported_is_written_when_the_service_is_stopped(self):
        import signal, subprocess
        units = tempfile.mkdtemp(dir=TOP); open(os.path.join(units, 'agent-mail.service'), 'w').close()
        path = os.path.join(TOP, f'journal-{time.monotonic_ns()}'); there = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); there.bind(path); there.settimeout(10); self.addCleanup(there.close)
        port = a_free_port()
        code = f'import sys; sys.path.insert(0, {REPO!r}); from nobby_harness import telemetry_proxy as tp; tp.UNIT_DIRS = ({units!r},); sys.exit(tp.run(("127.0.0.1", {port}), journal=tp.Journal({path!r}), path={os.path.join(TOP, "stop.sock")!r}))'
        p = subprocess.Popen([sys.executable, '-c', code], stderr=subprocess.DEVNULL); self.addCleanup(p.kill)
        self.assertEqual(parse(there.recv(1 << 20))['NOBBY_TELEMETRY'], 'started')
        def post(data, kind='application/json'):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request('POST', '/v1/traces', body=data, headers={'Content-Type': kind})
            status = c.getresponse().status; c.close(); return status
        self.assertTrue(until(lambda: post(json.dumps(body(span(gen_ai__agent__name='mail'))).encode()) == 400))
        self.assertEqual(post(b'\x0a\x00', 'application/x-protobuf'), 200)
        p.send_signal(signal.SIGTERM); self.assertEqual(p.wait(10), 0)
        got = {e['NOBBY_TELEMETRY']: e for e in (parse(there.recv(1 << 20)) for _ in range(2))}
        self.assertEqual(got['not-stored']['NOBBY_NOT_STORED_TRACES_PROTOBUF'], '1')
        self.assertEqual((got['rejected']['NOBBY_REJECTED_NAME'], got['rejected']['NOBBY_REJECTED_COUNT']), ('mail', '1'))

    def test_started_with_a_backend_set_it_sends_the_test_request_itself_and_writes_the_result(self):
        import subprocess
        b = Backend(); self.addCleanup(b.close)
        etc, held = tempfile.mkdtemp(dir=TOP), tempfile.mkdtemp(dir=TOP); os.makedirs(os.path.join(etc, 'telemetry-backends'))
        with open(os.path.join(etc, 'telemetry-backends', 'mock.conf'), 'w') as f: f.write(f'[backend]\naddress = http://127.0.0.1:{b.port}\nheader = x-mock-key\n')
        with open(os.path.join(etc, 'telemetry.conf'), 'w') as f: f.write('[export]\nbackend = mock\n')
        with open(os.path.join(held, tp.CREDENTIAL), 'w') as f: f.write('SECRET-key-0123\n')
        path = os.path.join(TOP, f'journal-{time.monotonic_ns()}'); there = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); there.bind(path); there.settimeout(15); self.addCleanup(there.close)
        code = f'import sys; sys.path.insert(0, {REPO!r}); from nobby_harness import telemetry_proxy as tp; sys.exit(tp.run(("127.0.0.1", {a_free_port()}), journal=tp.Journal({path!r}), path={os.path.join(TOP, "check.sock")!r}))'
        p = subprocess.Popen([sys.executable, '-c', code], stderr=subprocess.DEVNULL, env={**os.environ, 'NOBBY_AGENTS_ETC': etc, 'CREDENTIALS_DIRECTORY': held}); self.addCleanup(p.kill)
        self.assertEqual(parse(there.recv(1 << 20))['NOBBY_TELEMETRY'], 'started')
        e = parse(there.recv(1 << 20))
        self.assertEqual((e['NOBBY_TELEMETRY'], e['NOBBY_BACKEND'], e['NOBBY_EXPORT_CHECK'], e['NOBBY_EXPORT_STATUS']), ('export-check', 'mock', 'sent', '200'))
        self.assertEqual([(p_, h['x-mock-key'], sent) for p_, h, sent in b.got], [('/v1/traces', 'SECRET-key-0123', tp.EMPTY)])

    def test_the_unit_may_open_a_netlink_socket_and_is_not_restarted_and_has_failed_after_that_status(self):
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: unit = f.read()
        self.assertIn('\nRestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK\n', unit)
        self.assertIn(f'\nRestartPreventExitStatus={tp.TAKEN} {tp.UNIDENTIFIED}\n', unit)
        self.assertIn(f'\nSuccessExitStatus={tp.TAKEN}\n', unit)

    def test_the_unit_allows_the_address_family_and_the_address_of_a_backend_at_ipv6_loopback_which_export_sets_with_no_egress_proxy(self):
        # The unit file's text only: systemd does not apply the directives here, and no connection to [::1] is made.
        from nobby_harness import telemetry_export
        self.assertTrue(telemetry_export._here('::1'))              # nobby telemetry export writes no `through` for it: the service connects to [::1] itself
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: unit = f.read()
        families, = [l.split('=', 1)[1].split() for l in unit.splitlines() if l.startswith('RestrictAddressFamilies=')]
        self.assertIn('AF_INET6', families); self.assertIn('AF_INET', families)
        self.assertIn('\nIPAddressDeny=any\nIPAddressAllow=localhost\n', unit)   # localhost: 127.0.0.0/8 and ::1/128

    def test_a_span_with_no_agent_name_takes_the_one_of_its_resource_and_its_own_name_wins(self):
        def doc(*span_attrs):
            return {'resourceSpans': [{'resource': {'attributes': [{'key': 'gen_ai.agent.name', 'value': {'stringValue': 'mail'}}, {'key': 'service.name', 'value': {'stringValue': 'claude-code'}}]},
                                       'scopeSpans': [{'spans': [{'traceId': 'a' * 32, 'spanId': 'b' * 16, 'name': 'claude_code.llm_request', 'attributes': list(span_attrs)}]}]}]}
        e, = tp.entries(doc())
        self.assertEqual((e['NOBBY_AGENT'], e['NOBBY_SERVICE']), ('mail', 'claude-code')); self.assertTrue(e['MESSAGE'].startswith('mail: '))
        e, = tp.entries(doc({'key': 'gen_ai.agent.name', 'value': {'stringValue': 'other'}}))
        self.assertEqual(e['NOBBY_AGENT'], 'other')
        e, = tp.entries({'resourceSpans': [{'scopeSpans': [{'spans': [{'traceId': 'a' * 32, 'spanId': 'b' * 16, 'name': 'x'}]}]}]})
        self.assertEqual(e['NOBBY_AGENT'], '')

    def test_the_unit_does_not_restart_it_when_the_port_is_in_use_and_names_the_account_the_package_creates(self):
        with open(os.path.join(REPO, 'units', 'nobby-telemetry-proxy.service')) as f: unit = f.read()
        self.assertIn(f'RestartPreventExitStatus={tp.TAKEN}', unit); self.assertIn('User=nobby-telemetry\n', unit)
        self.assertIn(f'\nSuccessExitStatus={tp.TAKEN}\n', unit)                    # and the unit is then inactive, not failed
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.postinst')) as f: self.assertIn('nobby-telemetry', f.read())

    def test_a_journald_socket_that_does_not_exist_accepts_nothing_and_does_not_raise(self):
        journal = tp.Journal(os.path.join(TOP, 'nowhere')); self.addCleanup(journal.close)
        self.assertFalse(journal.write({'MESSAGE': 'x'}))

class Limits(Base):
    """Issue 97: the spans of one request, the bytes of requests held at one time, and entries made one at a time."""
    def test_a_request_with_more_spans_than_the_limit_is_answered_413_and_nothing_of_it_is_stored(self):
        self.proxy.spans = 5
        def many(n): return body(*[span(sid=f'{i + 1:016x}') for i in range(n)])
        status, _, said = self.post(many(6))
        self.assertEqual((status, json.loads(said)['message']), (413, 'a traces request has at most 5 spans, and this one has 6; send them in several requests'))
        self.nothing_written(); self.there.settimeout(3)
        self.assertEqual(self.post(many(5))[0], 200)
        self.assertEqual(sorted(self.entry()['NOBBY_SPAN_ID'] for _ in range(5)), [f'{i + 1:016x}' for i in range(5)])
        doc = many(3); doc['resourceSpans'].append({'scopeSpans': [{'spans': [span(sid='a' * 16)]}, {'spans': ['not a span', {}]}]})      # the sum over every array, whatever is in it
        self.assertEqual(self.post(doc)[0], 413)
        one = pb.ld(2, pb.ld(1, b'\x01' * 16) + pb.ld(2, b'\x02' * 8) + pb.ld(5, b'a'))
        self.assertEqual(self.post(pb.ld(1, pb.ld(2, one * 6)), kind=self.PROTOBUF)[0], 413)          # OTLP/protobuf: the same limit
        self.assertEqual(self.post(pb.ld(1, pb.ld(2, one * 5)), kind=self.PROTOBUF)[0], 200)
        self.assertEqual(self.post(pb.ld(1, pb.ld(2, one * 6)), path='/v1/logs', kind=self.PROTOBUF)[0], 200)    # logs have no span
        e, = [x for x in self.proxy.tell_rejected() if x.get('NOBBY_REJECTED_KEY') == 'spans']
        self.assertEqual((e['NOBBY_REJECTED_COUNT'], e['NOBBY_TELEMETRY']), ('3', 'rejected')); self.assertIn('requests rejected for more than 5 spans: 3 from', e['MESSAGE'])
        self.assertEqual((tp.SPANS, tp.HELD), (10000, tp.MOST))
    PROTOBUF = 'application/x-protobuf'

    def test_the_spans_are_counted_in_both_encodings(self):
        self.assertEqual([tp.count_spans(d) for d in ({}, [], {'resourceSpans': 'x'}, body(), body(span(), span()), {'resourceSpans': [{'scopeSpans': [{'spans': [1, 2]}, {'spans': [3]}]}, {'scopeSpans': [{}]}]})], [0, 0, 0, 0, 2, 3])
        one = pb.ld(2, pb.ld(1, b'\x01' * 16))
        self.assertEqual([tp.otlp_protobuf.count_spans(d) for d in (b'', pb.ld(1, b''), pb.ld(1, pb.ld(2, one * 3)) + pb.ld(1, pb.ld(2, one) + pb.ld(1, one)))], [0, 0, 4])
        with self.assertRaises(tp.otlp_protobuf.Malformed): tp.otlp_protobuf.count_spans(b'\x0a\x05ab')

    def test_the_entries_are_made_one_at_a_time_and_no_list_of_them_is_held(self):
        import tracemalloc, types
        doc = {'resourceSpans': [{'scopeSpans': [{'spans': [{}] * 200000}]}]}          # one empty span, 200,000 times in the array
        self.assertIsInstance(tp.each_entry(doc), types.GeneratorType)
        tracemalloc.start()
        try: n = sum(1 for _ in tp.each_entry(doc)); peak = tracemalloc.get_traced_memory()[1]
        finally: tracemalloc.stop()
        self.assertEqual(n, 200000); self.assertLess(peak, 256 * 1024)                 # as a list these were 120 MB
        self.assertEqual(tp.entries(body(span(), span())), list(tp.each_entry(body(span(), span()))))

    def test_bytes_are_taken_until_the_budget_is_full_and_a_request_that_cannot_have_them_in_time_is_told_so(self):
        b = tp.Budget(100)
        self.assertEqual((b.take(60, 0), b.take(40, 0), b.take(1, 0.05), b.used), (True, True, False, 100))
        b.give(40); self.assertEqual((b.take(40, 0), b.take(0, 0)), (True, True))
        b.give(60); b.give(40); self.assertEqual(b.used, 0)
        self.assertTrue(b.take(1000, 0)); self.assertEqual(b.used, 100); b.give(1000); self.assertEqual(b.used, 0)     # more than it holds is all of it: such a request runs alone
        self.assertTrue(b.take(100, 0)); got = []
        waiting = threading.Thread(target=lambda: got.append(b.take(10, 5))); waiting.start(); time.sleep(0.1); b.give(100); waiting.join(5)
        self.assertEqual((got, b.used), ([True], 10))

    def test_a_request_whose_bytes_do_not_fit_within_the_wait_is_answered_503_before_its_body_is_read_and_is_counted(self):
        self.assertEqual(self.proxy.budget.most, tp.HELD)
        self.proxy.budget = tp.Budget(1000); self.proxy.wait = 0.3
        self.assertTrue(self.proxy.budget.take(900, 0))                                 # another request is being handled
        data = json.dumps(body(span())).encode(); self.assertGreater(len(data), 100)
        status, _, said = self.post(data)
        self.assertEqual(status, 503); self.assertIn('holds 1000 bytes of requests at one time and has them now; send the request again', json.loads(said)['message'])
        self.nothing_written(); self.there.settimeout(3)
        self.assertEqual(self.proxy.budget.used, 900)
        self.proxy.budget.give(900)
        self.assertEqual(self.post(data)[0], 200); self.entry()
        self.assertEqual(self.unused(), 0)                                              # given back when the request is handled
        self.assertEqual(self.post(b'{', )[0], 400); self.assertEqual(self.unused(), 0) # and when it is refused
        self.assertEqual(self.post(gzip.compress(data), **{'Content-Encoding': 'gzip'})[0], 200); self.entry(); self.assertEqual(self.unused(), 0)
        line = self.proxy.tell()
        self.assertEqual(line['NOBBY_NOT_STORED_BUSY'], '1'); self.assertIn('1 requests answered 503 because the bytes of requests held at one time were in use', line['MESSAGE'])
        self.assertIsNone(self.proxy.tell())

    def test_a_request_that_waited_for_its_bytes_has_the_whole_wait_to_send_its_body(self):
        # The time by which the body has arrived was set before the wait for the bytes, so a request that had
        # waited was closed with part of that time, or none of it, left (an outside review of f2be888).
        self.proxy.budget = tp.Budget(1000); self.proxy.wait = 1.0
        self.assertTrue(self.proxy.budget.take(900, 0))                                 # another request is being handled
        data = json.dumps(body(span())).encode(); self.assertGreater(len(data), 100)
        s = socket.create_connection(self.proxy.address, timeout=5); self.addCleanup(s.close)
        s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(data))
        time.sleep(0.7); self.proxy.budget.give(900)                                    # its bytes are free 0.7 s after it arrived
        time.sleep(0.6); s.sendall(data)                                                # the body, 1.3 s after it arrived and 0.6 s after its turn
        self.assertEqual(s.recv(4096)[:12], b'HTTP/1.1 200'); self.entry()
        self.assertEqual(self.unused(), 0)

    def unused(self, budget=None):
        """budget.used, once the handler of the last request has given its bytes back: it does so after it answers."""
        budget = budget or self.proxy.budget
        for _ in range(100):
            if not budget.used: break
            time.sleep(0.02)
        return budget.used

    def test_a_gzip_body_is_counted_as_the_most_it_can_become(self):
        self.proxy.budget = tp.Budget(self.proxy.most); self.proxy.wait = 0.3
        self.assertTrue(self.proxy.budget.take(1, 0))                                   # one byte is held: a gzip body, counted as proxy.most, does not fit
        data = json.dumps(body(span())).encode()
        self.assertEqual(self.post(gzip.compress(data), **{'Content-Encoding': 'gzip'})[0], 503)
        self.assertEqual(self.post(data)[0], 200); self.entry()                         # the same body uncompressed is counted as its length

    def test_two_requests_of_4_mib_of_empty_spans_at_once_stay_under_the_memory_one_takes(self):
        # 4 MiB of `{},` is 1.4 million spans. Through commit 6fa2bd4 one such request took 888 MB and 137 s; the unit has MemoryMax=256M.
        import tracemalloc
        written = []
        proxy = tp.Proxy(lambda e: written.append(1) or True, ('127.0.0.1', 0), wait=30)
        threading.Thread(target=proxy.serve, daemon=True).start(); self.addCleanup(proxy.close)
        data = b'{"resourceSpans":[{"scopeSpans":[{"spans":[' + b'{},' * ((tp.MOST - 60) // 3) + b'{}]}]}]}'
        self.assertGreater(len(data), tp.MOST - 64); self.assertLessEqual(len(data), tp.MOST)
        got = []
        def send():
            c = http.client.HTTPConnection(*proxy.address, timeout=120)
            c.request('POST', '/v1/traces', body=data, headers={'Content-Type': 'application/json'}); got.append(c.getresponse().status); c.close()
        tracemalloc.start(); began = time.monotonic()
        try:
            both = [threading.Thread(target=send) for _ in range(2)]
            for t in both: t.start()
            for t in both: t.join(120)
            peak = tracemalloc.get_traced_memory()[1]
        finally: tracemalloc.stop()
        self.assertEqual((got, written), ([413, 413], []))
        self.assertLess(peak, 160 * 1024 * 1024)                                        # one body parsed at a time, and no entry made: about 110 MB, with the two bodies this test holds
        self.assertLess(time.monotonic() - began, 100)

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
