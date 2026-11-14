#!/usr/bin/env python3
"""Tests of nobby_harness/slack_api.py: Web API calls and the Socket Mode client.

Slack is a stand-in throughout. The HTTP layer is replaced by a function that records the call;
the WebSocket is replaced by a scripted wire. One test class talks to a real WebSocket server
that the test starts on this machine, to prove the one piece of code that touches the websocket
library; it is skipped where python3-websocket is not installed.
Nothing leaves the machine. Run: python3 tests/test_slack_api.py
"""
import base64, hashlib, json, os, socket, struct, sys, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from nobby_harness import slack_api, post
from nobby_harness.notify import Failed

class Calls(unittest.TestCase):
    def setUp(self):
        self.old, self.seen, self.answer = post.read, [], b'{"ok": true, "ts": "1.2"}'
        def read(url, body, headers=None, timeout=20, limit=0):
            self.seen.append((url, json.loads(body) if body else None, headers))
            if isinstance(self.answer, Exception): raise self.answer
            return self.answer
        post.read = read
    def tearDown(self): post.read = self.old

    def test_a_call_posts_json_with_the_token_in_the_header_only(self):
        out = slack_api.call('chat.postMessage', 'xoxb-secret', channel='C1', text='hi')
        url, body, headers = self.seen[0]
        self.assertEqual((out['ts'], url, body), ('1.2', 'https://slack.com/api/chat.postMessage', {'channel': 'C1', 'text': 'hi'}))
        self.assertEqual(headers['Authorization'], 'Bearer xoxb-secret'); self.assertNotIn('xoxb-secret', url + json.dumps(body))

    def test_slack_saying_no_is_an_error_with_its_code_and_without_the_token(self):
        self.answer = b'{"ok": false, "error": "channel_not_found"}'
        with self.assertRaises(slack_api.SlackError) as c: slack_api.call('chat.postMessage', 'xoxb-secret', channel='C1')
        self.assertEqual(str(c.exception), 'chat.postMessage: channel_not_found')

    def test_no_connection_bad_json_and_no_token_are_errors_without_the_token(self):
        for answer, says in ((Failed('no answer in 20 seconds'), 'no answer in 20 seconds'), (b'<html>', 'the answer was not JSON'), (b'[1]', 'refused')):
            self.answer = answer
            with self.assertRaises(slack_api.SlackError) as c: slack_api.call('chat.update', 'xoxb-secret')
            self.assertIn(says, str(c.exception)); self.assertNotIn('xoxb', str(c.exception))
        with self.assertRaises(slack_api.SlackError): slack_api.call('chat.update', '')

    def test_respond_posts_only_to_slacks_own_host(self):
        old, sent = post.post, []
        post.post = lambda url, body, headers=None, timeout=20: sent.append((url, json.loads(body)))
        try:
            slack_api.respond('https://hooks.slack.com/actions/T1/2/abc', text='no', response_type='ephemeral')
            for bad in ('https://example.com/actions/T1', 'http://hooks.slack.com/actions/T1', 'https://hooks.slack.com.example.com/x', '', None):
                with self.assertRaises(slack_api.SlackError): slack_api.respond(bad, text='x')
        finally: post.post = old
        self.assertEqual(sent, [('https://hooks.slack.com/actions/T1/2/abc', {'text': 'no', 'response_type': 'ephemeral'})])

class Line:
    """A scripted wire: each connection is a list of things read() gives in turn. None is 'nothing
    came', an exception is raised, a dict is sent as JSON, a str as it is."""
    def __init__(self, test, script): self.test, self.script, self.wrote, self.closed = test, list(script), [], False
    def read(self, wait):
        if not self.script: raise Stop()
        x = self.script.pop(0)
        if isinstance(x, Exception): raise x
        return json.dumps(x) if isinstance(x, dict) else x
    def write(self, text): self.wrote.append(json.loads(text))
    def close(self): self.closed = True
class Stop(Exception): pass

HELLO = {'type': 'hello', 'num_connections': 1}
def envelope(n, kind='interactive', payload=None): return {'envelope_id': f'e{n}', 'type': kind, 'payload': payload or {'n': n}, 'accepts_response_payload': False}

class Sockets(unittest.TestCase):
    def setUp(self): self.lines, self.opened, self.slept, self.logged = [], [], [], []
    def socket(self, *scripts, opens=None):
        scripts, opens = list(scripts), list(opens or [])
        def call(method, token, **args):
            self.opened.append((method, token))
            if opens:
                x = opens.pop(0)
                if isinstance(x, Exception): raise x
            return {'ok': True, 'url': 'wss://example.invalid/link?ticket=1'}
        def wire(url):
            if not scripts: raise Stop()
            x = scripts.pop(0)
            if isinstance(x, Exception): raise x
            self.lines.append(Line(self, x)); return self.lines[-1]
        return slack_api.Socket('xapp-secret', wire=wire, call=call, log=self.logged.append, sleep=self.slept.append)
    def run_until_stop(self, sock, idle=5):
        got = []
        try:
            for item in sock.events(idle): got.append(item)
        except Stop: pass
        return got

    def test_it_opens_with_the_app_token_and_reports_the_hello(self):
        s = self.socket([HELLO])
        self.assertEqual(self.run_until_stop(s), [('connected', None)])
        self.assertEqual(self.opened[0], ('apps.connections.open', 'xapp-secret'))

    def test_every_envelope_is_acknowledged_before_it_is_handed_over(self):
        s = self.socket([HELLO, envelope(1), envelope(2, 'events_api')])
        seen = []
        try:
            for kind, payload in s.events():
                seen.append((kind, payload, list(self.lines[0].wrote)))
        except Stop: pass
        self.assertEqual(seen[1], ('interactive', {'n': 1}, [{'envelope_id': 'e1'}]))
        self.assertEqual(seen[2], ('events_api', {'n': 2}, [{'envelope_id': 'e1'}, {'envelope_id': 'e2'}]))

    def test_nothing_arriving_is_reported_as_idle_so_the_caller_can_do_its_own_work(self):
        s = self.socket([HELLO, None, None, envelope(1)])
        self.assertEqual([k for k, _ in self.run_until_stop(s)], ['connected', 'idle', 'idle', 'interactive'])

    def test_a_refresh_request_reconnects_at_once_and_closes_the_old_line(self):
        s = self.socket([HELLO, {'type': 'disconnect', 'reason': 'refresh_requested'}], [HELLO, envelope(1)])
        self.assertEqual([k for k, _ in self.run_until_stop(s)], ['connected', 'connected', 'interactive'])
        self.assertTrue(self.lines[0].closed); self.assertEqual((self.slept, s.connections), ([], 2))

    def test_a_warning_keeps_the_line_until_the_real_disconnect(self):
        s = self.socket([HELLO, {'type': 'disconnect', 'reason': 'warning'}, envelope(1), {'type': 'disconnect', 'reason': 'refresh_requested'}], [HELLO])
        self.assertEqual([k for k, _ in self.run_until_stop(s)], ['connected', 'interactive', 'connected'])

    def test_a_dropped_line_reconnects(self):
        s = self.socket([HELLO, slack_api.Closed('reset')], [HELLO, envelope(1)])
        self.assertEqual([k for k, _ in self.run_until_stop(s)], ['connected', 'connected', 'interactive'])
        self.assertIn('slack: connection ended (reset)', self.logged)

    def test_failing_to_connect_waits_longer_each_time_and_stays_idle_meanwhile(self):
        s = self.socket([HELLO], opens=[slack_api.SlackError('apps.connections.open: could not connect (gaierror)')] * 3)
        got = self.run_until_stop(s)
        self.assertEqual(([k for k, _ in got], self.slept), (['idle', 'idle', 'idle', 'connected'], [1, 2, 5]))
        self.assertFalse(any('xapp' in str(l) for l in self.logged))

    def test_a_line_that_ends_before_hello_counts_as_a_failure(self):
        s = self.socket([slack_api.Closed('eof')], [slack_api.Closed('eof')], [HELLO])
        self.run_until_stop(s); self.assertEqual(self.slept, [1, 2])

    def test_the_wait_starts_again_after_a_good_connection(self):
        s = self.socket([HELLO, slack_api.Closed('x')], [HELLO], opens=[slack_api.SlackError('a: could not connect'), None, slack_api.SlackError('a: could not connect'), None])
        self.run_until_stop(s); self.assertEqual(self.slept, [1, 1])

    def test_a_refused_token_stops_it_and_is_not_retried(self):
        s = self.socket(opens=[slack_api.SlackError('apps.connections.open: invalid_auth')])
        with self.assertRaises(slack_api.SlackError): self.run_until_stop(s)
        self.assertEqual(self.slept, [])

    def test_socket_mode_turned_off_stops_it(self):
        s = self.socket([HELLO, {'type': 'disconnect', 'reason': 'link_disabled'}])
        with self.assertRaises(slack_api.SlackError) as c: self.run_until_stop(s)
        self.assertIn('Socket Mode is turned off', str(c.exception)); self.assertTrue(self.lines[0].closed)

    def test_rubbish_on_the_line_is_ignored(self):
        s = self.socket([HELLO, 'not json', '[1, 2]', {'type': 'something_new'}, envelope(1)])
        self.assertEqual([k for k, _ in self.run_until_stop(s)], ['connected', 'interactive'])

    def test_an_answer_without_a_wss_address_is_a_failure_not_a_crash(self):
        def call(method, token, **a): return {'ok': True, 'url': 'http://example.invalid'}
        s = slack_api.Socket('xapp-secret', wire=lambda url: self.fail('must not connect'), call=call, log=self.logged.append, sleep=lambda n: (_ for _ in ()).throw(Stop()))
        self.run_until_stop(s); self.assertIn('no wss address', str(self.logged))

try: import websocket; HAVE = True
except ImportError: HAVE = False

class Server:
    """A WebSocket server for one client on this machine: enough of RFC 6455 to shake hands, send
    text, ping and close frames, and read the client's masked frames."""
    def __init__(self):
        self.listen = socket.socket(); self.listen.bind(('127.0.0.1', 0)); self.listen.listen(1)
        self.url, self.got, self.conn = f'ws://127.0.0.1:{self.listen.getsockname()[1]}/link', [], None
        self.ready = threading.Event(); threading.Thread(target=self._accept, daemon=True).start()
    def _accept(self):
        self.conn, _ = self.listen.accept()
        head = b''
        while b'\r\n\r\n' not in head: head += self.conn.recv(4096)
        key = [l.split(b': ')[1] for l in head.split(b'\r\n') if l.lower().startswith(b'sec-websocket-key')][0]
        accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
        self.conn.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
        self.ready.set()
    def send(self, opcode, data=b''):
        self.ready.wait(5)
        size = bytes([len(data)]) if len(data) < 126 else bytes([126]) + struct.pack('>H', len(data))
        self.conn.sendall(bytes([0x80 | opcode]) + size + data)
    def read(self):
        """One frame from the client -> (opcode, payload)."""
        b = self._n(2); n = b[1] & 0x7f
        if n == 126: n = struct.unpack('>H', self._n(2))[0]
        mask = self._n(4); data = self._n(n)
        return b[0] & 0x0f, bytes(c ^ mask[i % 4] for i, c in enumerate(data))
    def _n(self, n):
        out = b''
        while len(out) < n: out += self.conn.recv(n - len(out))
        return out
    def close(self):
        for s in (self.conn, self.listen):
            try: s and s.close()
            except OSError: pass

@unittest.skipUnless(HAVE, 'python3-websocket is not installed here')
class RealWire(unittest.TestCase):
    def setUp(self): self.server = Server(); self.wire = slack_api.Wire(self.server.url, timeout=5)
    def tearDown(self): self.wire.close(); self.server.close()

    def test_text_arrives_as_text(self):
        self.server.send(1, b'{"type": "hello"}'); self.assertEqual(self.wire.read(2), '{"type": "hello"}')

    def test_nothing_within_the_wait_is_none_and_returns_on_time(self):
        import time; t = time.time(); self.assertIsNone(self.wire.read(0.2)); self.assertLess(time.time() - t, 2)

    def test_a_ping_is_answered_and_is_not_a_message(self):
        self.server.send(9, b'p1'); self.assertIsNone(self.wire.read(2))
        self.assertEqual(self.server.read(), (10, b'p1'))
        self.server.send(1, b'after'); self.assertEqual(self.wire.read(2), 'after')

    def test_what_is_written_reaches_the_server(self):
        self.wire.write('{"envelope_id": "e1"}'); self.assertEqual(self.server.read(), (1, b'{"envelope_id": "e1"}'))

    def test_a_close_from_the_server_is_closed(self):
        self.server.send(8)
        with self.assertRaises(slack_api.Closed): self.wire.read(2)

    def test_a_dead_connection_is_closed_not_a_crash(self):
        self.server.ready.wait(5); self.server.conn.close()
        with self.assertRaises(slack_api.Closed): self.wire.read(2); self.wire.read(2)

    def test_no_server_is_closed(self):
        free = socket.socket(); free.bind(('127.0.0.1', 0)); port = free.getsockname()[1]; free.close()    # a port nobody listens on
        with self.assertRaises(slack_api.Closed): slack_api.Wire(f'ws://127.0.0.1:{port}/none', timeout=2)

    def test_the_whole_client_against_the_real_wire(self):
        self.wire.close()
        server = Server()
        def call(method, token, **a): return {'ok': True, 'url': 'wss://placeholder'}
        s = slack_api.Socket('xapp-x', wire=lambda url: slack_api.Wire(server.url, timeout=5), call=call)
        def slack():                                   # sends once the client has connected
            server.send(1, json.dumps(HELLO).encode()); server.send(1, json.dumps(envelope(7, payload={'type': 'block_actions'})).encode())
        threading.Thread(target=slack, daemon=True).start()
        events = s.events(idle=2)
        self.assertEqual(next(events), ('connected', None)); self.assertEqual(next(events), ('interactive', {'type': 'block_actions'}))
        self.assertEqual(server.read(), (1, b'{"envelope_id": "e7"}'))
        events.close(); server.close()

if __name__ == '__main__':
    unittest.main()
