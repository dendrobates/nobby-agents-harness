# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The sender of a harness service's spans (nobby_harness/harness_spans.py). The telemetry proxy is
a mock here: an HTTP server on a Unix domain socket in a temporary directory, which records each
request and answers with the status the test sets. Nothing leaves the machine. So these test what
the sender builds, queues, sends and counts, not that nobby-telemetry-proxy.service accepts it
(tests/test_telemetry_proxy.py for the admission by unit, and the runs in docs/trials/)."""
import http.server, json, os, shutil, socketserver, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-harness-spans-test-')
sys.path.insert(0, REPO)
from nobby_harness import agent_config, harness_spans as hs, telemetry_proxy as tp
import systemd_mock
RUN = '4bf92f3577b34da6a3ce929d0e0e4736'

def until(what, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what(): return True
        time.sleep(0.02)
    return what()

class Mock:
    """An HTTP server on a Unix domain socket. got: the spans of each request, in order."""
    def __init__(self, status=200, delay=0):
        self.path = os.path.join(TOP, f'm-{time.monotonic_ns()}.sock'); self.got, self.status, self.delay = [], status, delay
        mock = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                doc = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                time.sleep(mock.delay)
                mock.got.append((self.path, self.headers['Content-Type'], doc['resourceSpans'][0]['scopeSpans'][0]['spans']))
                self.send_response(mock.status); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
            def get_request(self): request, _ = super().get_request(); return request, ('local', 0)
            def handle_error(self, request, client_address): pass       # a sender that stopped waiting for the answer
        self.server = Server(self.path, Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
    def close(self): self.server.shutdown(); self.server.server_close()

def one(n=0): return hs.span(f'chat m{n}', '0af7651916cd43dd8448eb211c80319c', 1000, 2000, {'gen_ai.agent.name': 'mail'})

class Span(unittest.TestCase):
    def test_a_span_is_of_kind_client_with_the_source_attribute_and_no_attribute_whose_value_is_none(self):
        s = hs.span('CONNECT', 'a' * 32, 5, 9, {'server.address': 'example.org', 'server.port': 443, 'nobby.end': None, 'nobby.usage.unread': True, 'gen_ai.response.finish_reasons': ['stop']}, parent='b' * 16)
        self.assertEqual((s['kind'], s['traceId'], s['parentSpanId'], s['startTimeUnixNano'], s['endTimeUnixNano'], s['status']), (3, 'a' * 32, 'b' * 16, '5', '9', {}))
        attrs = {a['key']: a['value'] for a in s['attributes']}
        self.assertEqual(attrs, {'server.address': {'stringValue': 'example.org'}, 'server.port': {'intValue': '443'}, 'nobby.usage.unread': {'boolValue': True},
                                 'gen_ai.response.finish_reasons': {'arrayValue': {'values': [{'stringValue': 'stop'}]}}, tp.SOURCE: {'stringValue': tp.HARNESS}})
        self.assertRegex(s['spanId'], r'\A[0-9a-f]{16}\Z')

    def test_a_root_span_has_no_parent_and_an_error_gives_status_error_with_the_message(self):
        s = hs.span('chat', hs.trace_id(), 9, 5, {}, error='daily-limit-exceeded', ident='c' * 16)
        self.assertNotIn('parentSpanId', s); self.assertEqual(s['spanId'], 'c' * 16)
        self.assertEqual(s['status'], {'code': 2, 'message': 'daily-limit-exceeded'})
        self.assertEqual(s['endTimeUnixNano'], '9')                # an end before the start is sent as the start

    def test_the_source_attribute_cannot_be_given_another_value_and_a_text_value_is_truncated(self):
        s = hs.span('x', 'a' * 32, 1, 2, {tp.SOURCE: 'agent', 'url.path': 'p' * 1000})
        attrs = [(a['key'], a['value']) for a in s['attributes']]
        self.assertEqual([v for k, v in attrs if k == tp.SOURCE], [{'stringValue': tp.HARNESS}])
        self.assertEqual(len(dict(attrs)['url.path']['stringValue']), hs.TEXT)

class Sending(unittest.TestCase):
    def setUp(self):
        self.mock = Mock(); self.addCleanup(self.mock.close)

    def test_spans_are_posted_as_otlp_json_to_v1_traces_in_requests_of_at_most_batch_spans(self):
        s = hs.Sender(self.mock.path, batch=4, start=False)
        for n in range(10): s.put(one(n))
        s.thread.start(); self.addCleanup(s.close)
        self.assertTrue(until(lambda: sum(len(spans) for _, _, spans in self.mock.got) == 10))
        self.assertEqual([len(spans) for _, _, spans in self.mock.got], [4, 4, 2])
        self.assertEqual({(path, kind) for path, kind, _ in self.mock.got}, {('/v1/traces', 'application/json')})
        self.assertEqual([x['name'] for _, _, spans in self.mock.got for x in spans], [f'chat m{n}' for n in range(10)])
        self.assertEqual(s.said(), {'sent': 10, 'dropped': 0, 'failed': 0, 'why': '', 'waiting': 0})
        self.assertIsNone(hs.line(s.said()))

    def test_put_returns_at_once_while_a_send_is_in_progress(self):
        self.mock.delay = 1
        s = hs.Sender(self.mock.path); self.addCleanup(s.close)
        s.put(one()); time.sleep(0.2); began = time.monotonic()
        for n in range(100): s.put(one(n))
        self.assertLess(time.monotonic() - began, 0.2)

    def test_with_no_socket_put_does_not_raise_and_the_spans_are_counted_as_not_accepted(self):
        s = hs.Sender(os.path.join(TOP, 'absent.sock')); self.addCleanup(s.close)
        for n in range(3): s.put(one(n))
        self.assertTrue(until(lambda: s.failed == 3))
        said = s.said(); self.assertEqual((said['sent'], said['failed'], said['why']), (0, 3, 'FileNotFoundError'))
        self.assertEqual(hs.line(said), 'spans not sent to the telemetry proxy: 3 in requests the telemetry proxy did not answer with 200 (the first: FileNotFoundError)')

    def test_a_request_that_is_not_answered_200_is_counted_and_not_sent_again(self):
        self.mock.status = 400
        s = hs.Sender(self.mock.path); self.addCleanup(s.close)
        s.put(one())
        self.assertTrue(until(lambda: s.failed == 1)); time.sleep(0.3)
        self.assertEqual(len(self.mock.got), 1); self.assertEqual(s.said()['why'], '400')

    def test_a_full_queue_drops_the_oldest_span_and_counts_it(self):
        s = hs.Sender(self.mock.path, most=5, start=False)
        for n in range(8): s.put(one(n))
        self.assertEqual([x['name'] for x in s.items], [f'chat m{n}' for n in range(3, 8)])
        said = s.said(); self.assertEqual((said['dropped'], said['waiting']), (3, 5))
        self.assertEqual(hs.line(said), 'spans not sent to the telemetry proxy: 3 dropped, the oldest first: the queue of 1024 spans was full')

    def test_a_send_that_gets_no_answer_ends_after_the_timeout_and_the_next_spans_are_sent(self):
        self.mock.delay = 1.5
        s = hs.Sender(self.mock.path, wait=0.3, batch=1); self.addCleanup(s.close)
        s.put(one(1)); self.assertTrue(until(lambda: s.failed == 1, 3))
        self.mock.delay = 0; s.put(one(2))
        self.assertTrue(until(lambda: s.sent == 1, 3))

    def test_close_sends_what_is_queued_and_a_span_put_after_it_is_counted_as_dropped(self):
        s = hs.Sender(self.mock.path, start=False)
        for n in range(3): s.put(one(n))
        s.thread.start()
        self.assertTrue(s.close(5)); self.assertEqual(sum(len(spans) for _, _, spans in self.mock.got), 3)
        s.put(one(9)); self.assertEqual(s.said()['dropped'], 1); self.assertFalse(s.thread.is_alive())

    def test_close_returns_after_the_seconds_given_when_the_queue_cannot_be_sent_in_them(self):
        self.mock.delay = 2
        s = hs.Sender(self.mock.path, wait=5, batch=1)
        for n in range(3): s.put(one(n))
        began = time.monotonic(); self.assertFalse(s.close(0.3)); self.assertLess(time.monotonic() - began, 1.5)

class Context(unittest.TestCase):
    def test_traceparent_takes_version_00_with_a_trace_id_and_a_span_id_that_are_not_zeros(self):
        self.assertEqual(hs.traceparent(' 00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01 '), ('0af7651916cd43dd8448eb211c80319c', 'b7ad6b7169203331'))
        for bad in (None, '', '00-0AF7651916CD43DD8448EB211C80319C-b7ad6b7169203331-01', 'ff-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01',
                    '00-' + '0' * 32 + '-b7ad6b7169203331-01', '00-0af7651916cd43dd8448eb211c80319c-' + '0' * 16 + '-01', '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331',
                    '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01-more'):
            self.assertIsNone(hs.traceparent(bad), bad)

    def test_context_by_the_header_then_the_kind_of_unit_then_the_mode(self):
        header = '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-00'
        self.assertEqual(hs.context(header, 'agent-a.service', RUN, 'daemon'), ('0af7651916cd43dd8448eb211c80319c', 'b7ad6b7169203331'))
        self.assertEqual(hs.context(None, 'agent-a.service', RUN, 'scheduled'), (RUN, RUN[:16]))
        for ends in ('triggered', 'manual'): self.assertEqual(hs.context(None, 'agent-a.service', RUN, ends), (RUN, RUN[:16]), ends)     # a run of it ends, so it has a run span
        self.assertEqual(hs.context(None, 'agent-a.service', RUN, 'daemon')[1], None)
        self.assertEqual(hs.context('junk', 'agent-a.run-0123456789abcdef.service', RUN, None), (RUN, RUN[:16]))
        self.assertEqual(hs.context(None, 'agent-a.cmd-0123456789abcdef.service', RUN, 'scheduled'), (RUN, None))
        for unit, run, mode in (('agent-a.service', RUN, 'daemon'), ('agent-a.service', RUN, None), ('agent-a.service', None, 'scheduled'), ('agent-a.run-0123456789abcdef.service', None, None)):
            trace, parent = hs.context(None, unit, run, mode)
            self.assertIsNone(parent); self.assertRegex(trace, r'\A[0-9a-f]{32}\Z'); self.assertNotEqual(trace, RUN)

class UnitSettings(unittest.TestCase):
    SANDBOX = '{ path=/usr/libexec/nobby-agents-harness/sandbox ; argv[]=/usr/libexec/nobby-agents-harness/sandbox %s--code /c -- /c/a.py ; ignore_errors=no ; start_time=[n/a] }'
    def units(self, shown):
        self.reads = []
        def show(unit, *properties):
            self.reads.append((unit, properties))
            if isinstance(shown, Exception): raise shown
            return {'TriggeredBy': 'agent-a.timer', 'Restart': 'no', **shown} if 'ExecStart' in shown else dict(shown)      # a unit with a command has a timer and Restart=no unless stated
        commands = lambda unit: None if isinstance(shown, Exception) else systemd_mock.commands_of(shown.get('ExecStart'))
        return hs.Units(show=show, most=2, commands=commands)

    def test_the_mode_is_from_the_options_execstart_gives_the_sandbox_and_off_from_environment(self):
        self.assertEqual(self.units({'ExecStart': self.SANDBOX % '', 'Environment': 'NOBBY_AGENT=a'}).of('agent-a.service', RUN), ('scheduled', False))
        self.assertEqual(self.reads, [('agent-a.service', ('TriggeredBy', 'Restart', 'Environment'))])
        self.assertEqual(self.units({'ExecStart': self.SANDBOX % '--daemon ', 'Environment': 'NOBBY_OTEL=off NOBBY_AGENT=a'}).of('agent-a.service', RUN), ('daemon', True))
        own = '{ path=/bin/true ; argv[]=/bin/true --daemon ; ignore_errors=no }'      # no sandbox: the option is the program's own
        self.assertEqual(self.units({'ExecStart': own}).of('agent-a.service', RUN), ('scheduled', False))
        self.assertEqual(self.units({'ExecStart': own, 'TriggeredBy': '', 'Restart': 'always'}).of('agent-a.service', RUN), ('daemon', False))     # issue 119
        self.assertEqual(self.units({'ExecStart': own, 'TriggeredBy': 'agent-a.path'}).of('agent-a.service', RUN), ('triggered', False))
        self.assertEqual(self.units({'ExecStart': own, 'TriggeredBy': ''}).of('agent-a.service', RUN), ('manual', False))
        for old in ('--long-running ', '--stays-up '):                              # the option's names in units an earlier release wrote
            self.assertEqual(self.units({'ExecStart': self.SANDBOX % old}).of('agent-a.service', RUN), ('daemon', False), old)
        self.assertEqual(self.units({'ExecStart': self.SANDBOX % '', 'Environment': 'X=NOBBY_OTEL=off NOBBY_OTEL=offline'}).of('agent-a.service', RUN)[1], False)
        self.assertEqual(self.units({'ExecStart': self.SANDBOX % '', 'Environment': 'NOBBY_OTEL=harness NOBBY_AGENT=a'}).of('agent-a.service', RUN)[1], False)   # harness: the proxies' spans are still sent

    def test_a_unit_is_read_once_for_a_run_id_and_again_for_the_next_run_id(self):
        u = self.units({'ExecStart': self.SANDBOX % ''})
        for _ in range(3): u.of('agent-a.service', RUN)
        self.assertEqual(len(self.reads), 1)
        u.of('agent-a.service', 'b' * 32); self.assertEqual(len(self.reads), 2)
        u.of('agent-a.service', 'c' * 32); self.assertEqual(len(u.known), 2, 'at most `most` run IDs are remembered')
        u.of('agent-a.service', RUN); self.assertEqual(len(self.reads), 4)

    def test_a_read_that_fails_gives_no_mode_and_is_made_again_and_nothing_is_read_with_no_run_id(self):
        for shown in ({}, {'Environment': 'NOBBY_OTEL=off'}, RuntimeError('x')):
            u = self.units(shown)
            self.assertIsNone(u.of('agent-a.service', RUN)[0]); u.of('agent-a.service', RUN); self.assertEqual(len(self.reads), 2)
        u = self.units({'ExecStart': self.SANDBOX % ''})
        self.assertEqual((u.of('agent-a.service', None), u.of(None, RUN), self.reads), ((None, False), (None, False), []))

class Limiting(unittest.TestCase):
    def test_at_most_sixteen_events_for_a_key_in_ten_seconds_and_the_rest_are_counted_once(self):
        now = [100.0]; limit = hs.Limit(clock=lambda: now[0])
        self.assertEqual((limit.most, limit.seconds), (16, 10))
        self.assertEqual([limit.allow('a') for _ in range(20)], [True] * 16 + [False] * 4)
        self.assertTrue(limit.allow('b'))                                 # another key has its own count
        self.assertEqual(limit.skipped(), {'a': 4}); self.assertEqual(limit.skipped(), {})
        now[0] += 9.9; self.assertFalse(limit.allow('a'))
        now[0] += 0.2; self.assertTrue(limit.allow('a'))                  # the next window
        self.assertEqual(limit.skipped(), {'a': 1})
        now[0] += 60; limit.skipped(); self.assertEqual(limit.at, {})     # a key with no event in a window is forgotten

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
