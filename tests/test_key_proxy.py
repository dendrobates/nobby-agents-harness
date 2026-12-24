# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The key proxy (nobby_harness/key_proxy.py). The model service is a mock on this machine
that records what it was sent; nothing here leaves the machine. So these test what the proxy
forwards and what it refuses, not that a real service accepts it."""
import hashlib, http.client, http.server, json, os, shutil, socket, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-key-proxy-test-')
ETC = os.path.join(TOP, 'etc')
os.environ['NOBBY_AGENTS_ETC'] = ETC
os.environ['CREDENTIALS_DIRECTORY'] = os.path.join(TOP, 'granted')
sys.path.insert(0, REPO)
from nobby_harness import harness_spans as hs, key_proxy, peer
import systemd_mock

REAL = 'the-real-key-0123456789'
MESSAGE = json.dumps({'id': 'msg_1', 'type': 'message', 'model': 'model-x-1', 'content': [{'type': 'text', 'text': 'the answer text'}], 'stop_reason': 'end_turn',
                      'usage': {'input_tokens': 12, 'cache_read_input_tokens': 5, 'cache_creation_input_tokens': 0, 'output_tokens': 3}}).encode()
EVENTS = (b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_2","model":"model-x-1","usage":{"input_tokens":12,"cache_read_input_tokens":5,"output_tokens":1}}}\n\n'
          b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"the answer text"}}\n\n'
          b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}\n\nevent: message_stop\ndata: {"type":"message_stop"}\n\n')

class Upstream(http.server.BaseHTTPRequestHandler):
    """The mock model service: records each request, responds in three chunks."""
    protocol_version = 'HTTP/1.1'
    seen = []
    go = threading.Event()            # a request for /slow is answered once this is set
    def log_message(self, *a): pass
    def answer(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if '/slow' in self.path: Upstream.seen.append({'path': self.path, 'waiting': True}); Upstream.go.wait(10)
        Upstream.seen.append({'method': self.command, 'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()}, 'body': body})
        # A response in the anthropic-messages format: one JSON document, an event stream, or a body that is not JSON.
        whole = next((data for word, data in (('/counted/', (b'application/json', MESSAGE)), ('/streamed/', (b'text/event-stream', EVENTS)), ('/garbled/', (b'application/json', b'{"id": "msg_1", <not json>'))) if word in self.path), None)
        if whole:
            self.send_response(200); self.send_header('Content-Type', whole[0].decode()); self.send_header('Content-Length', str(len(whole[1]))); self.end_headers(); self.wfile.write(whole[1]); return
        status = next((s for word, s in (('/nowhere', 404), ('/nomethod', 405), ('/bad', 400)) if word in self.path), 200)   # by the path asked for
        self.send_response(status); self.send_header('Content-Type', 'text/event-stream'); self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
        if '/breaks' in self.path: self.wfile.write(b'zz\r\n'); self.wfile.flush(); self.connection.shutdown(socket.SHUT_RDWR); return      # its response begins, and what follows cannot be parsed
        for piece in (b'one ', b'two ', b'three'):
            self.wfile.write(b'%x\r\n%s\r\n' % (len(piece), piece)); self.wfile.flush()
        self.wfile.write(b'0\r\n\r\n')
    do_GET = do_POST = answer

class Base(unittest.TestCase):
    cap = None
    def setUp(self):
        Upstream.seen = []
        self.up = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        self.addCleanup(self.up.server_close); threading.Thread(target=self.up.serve_forever, daemon=True).start(); self.addCleanup(self.up.shutdown)
        there = f'http://127.0.0.1:{self.up.server_address[1]}'
        for d in (os.path.join(ETC, 'models'), os.environ['CREDENTIALS_DIRECTORY']): os.makedirs(d, exist_ok=True)
        self.write(os.path.join(ETC, 'models', 'anthropic.conf'), f'[service]\nform = anthropic-messages\nurl = {there}\nkey = model-a\n[request]\nmax_tokens = 5\n')
        self.write(os.path.join(ETC, 'models', 'openai.conf'), f'[service]\nform = openai-chat\nurl = {there}/v1\nkey = model-a\n')
        self.write(os.path.join(ETC, 'models', 'older.conf'), f'[service]\nform = anthropic-messages\nurl = {there}\nkey = model-a\n[request]\nmax_tokens = 5\n[headers]\nx-api-key = {{key}}\n')
        self.write(os.path.join(os.environ['CREDENTIALS_DIRECTORY'], 'model-a'), REAL + '\n')
        self.tokens = os.path.join(TOP, f'tokens-{id(self)}')
        self.lines = []
        # The caller's unit is a value the test sets: `who` for a connection, or the agent of the token
        # ask() sends, by the port the connection comes from. None is a caller in no agent's unit.
        self.who, self.callers = 'bot', {}
        self.proxy = key_proxy.Proxy(['anthropic', 'openai', 'older'], self.tokens, cap=self.cap, log=self.lines.append, peer=self.unit_of)
        self.server = key_proxy.server(self.proxy, 0)
        self.addCleanup(self.server.server_close); threading.Thread(target=self.server.serve_forever, daemon=True).start(); self.addCleanup(self.server.shutdown)
        self.token = key_proxy.issue(self.tokens, 'bot', 'sk-test-')

    def write(self, path, text):
        with open(path, 'w') as f: f.write(text)

    def unit_of(self, conn):
        try: agent = self.callers.get(conn.getpeername()[1], self.who)
        except OSError: raise peer.Unknown('the peer has disconnected') from None
        if isinstance(agent, Exception): raise agent
        try: conn.getpeername()
        except OSError: raise peer.Unknown('the peer has disconnected') from None
        if agent is None: return peer.Peer('user@1000.service', None, 1000, '/user.slice/user-1000.slice/user@1000.service', None)
        return peer.Peer(f'agent-{agent}.service', agent, 980, f'/system.slice/agent-{agent}.service', None)

    def ask(self, path, headers=None, body=b'{"q": "secret words"}', method='POST', port=None, of=...):
        """One request. It comes from the unit of the agent its token was issued to, unless `of` names another."""
        headers = headers if headers is not None else {'x-api-key': self.token}
        if of is ...:
            token = headers.get('x-api-key') or headers.get('api-key') or (headers.get('Authorization') or '')[7:]
            of = key_proxy.known(self.tokens).get(key_proxy._hash(token), self.who)
        s = socket.socket(); s.bind(('127.0.0.1', 0)); self.callers[s.getsockname()[1]] = of
        s.settimeout(20); s.connect(('127.0.0.1', port or self.server.server_address[1]))
        c = http.client.HTTPConnection('127.0.0.1', port or self.server.server_address[1], timeout=20); c.sock = s
        c.request(method, path, body, headers)
        r = c.getresponse(); text = r.read(); c.close()
        return r.status, text

class Forwards(Base):
    def test_the_agents_token_is_replaced_by_the_real_key_and_the_response_is_returned_whole(self):
        status, text = self.ask('/anthropic/v1/messages')
        self.assertEqual((status, text), (200, b'one two three'))
        sent = Upstream.seen[0]
        self.assertEqual((sent['method'], sent['path'], sent['body']), ('POST', '/v1/messages', b'{"q": "secret words"}'))
        self.assertEqual(sent['headers']['authorization'], f'Bearer {REAL}')
        self.assertNotIn(self.token, json.dumps(sent['headers']))
        self.assertNotIn('x-api-key', sent['headers'])

    def test_a_token_sent_as_a_bearer_is_taken_too_and_is_not_forwarded(self):
        status, _ = self.ask('/openai/v1/chat/completions', {'Authorization': f'Bearer {self.token}'})
        self.assertEqual(status, 200)
        self.assertEqual(Upstream.seen[0]['headers']['authorization'], f'Bearer {REAL}')
        self.assertEqual(Upstream.seen[0]['path'], '/v1/chat/completions')

    def test_a_service_whose_file_names_another_header_for_the_key_gets_the_key_there_and_nowhere_else(self):
        self.ask('/older/v1/messages')
        h = Upstream.seen[0]['headers']
        self.assertEqual(h['x-api-key'], REAL); self.assertNotIn('authorization', h)

    def test_the_agents_own_headers_are_forwarded_and_the_forms_version_is_added_only_when_the_agent_gave_none(self):
        self.ask('/anthropic/v1/messages', {'x-api-key': self.token, 'anthropic-version': '2023-06-01', 'anthropic-beta': 'x'})
        self.ask('/anthropic/v1/messages')
        self.assertEqual(Upstream.seen[0]['headers']['anthropic-version'], '2023-06-01')
        self.assertEqual(Upstream.seen[0]['headers']['anthropic-beta'], 'x')
        self.assertTrue(Upstream.seen[1]['headers']['anthropic-version'])

    def test_a_query_is_forwarded_with_the_path(self):
        self.ask('/anthropic/v1/models?limit=5', method='GET', body=None)
        self.assertEqual(Upstream.seen[0]['path'], '/v1/models?limit=5')

class Refuses(Base):
    def refused(self, path, headers=None, status=401, of=...):
        got, text = self.ask(path, headers, of=of)
        self.assertEqual(got, status); self.assertEqual(Upstream.seen, [], 'nothing was forwarded')
        self.assertIn('nobby key proxy', json.loads(text)['error']['message'])

    def test_a_request_with_no_key_and_one_with_a_key_the_proxy_did_not_issue(self):
        self.refused('/anthropic/v1/messages', {})
        self.refused('/anthropic/v1/messages', {'x-api-key': 'sk-test-not-given'})
        self.refused('/anthropic/v1/messages', {'x-api-key': REAL})

    def test_a_token_that_was_revoked(self):
        second = key_proxy.issue(self.tokens, 'bot')
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200); Upstream.seen.clear()
        self.assertEqual(key_proxy.revoke(self.tokens, 'bot', only=self.token), 1)
        self.refused('/anthropic/v1/messages', of='bot')                        # the agent has another token: the request is read, and refused for its token
        self.assertEqual(key_proxy.revoke(self.tokens, 'bot'), 1)
        self.refused('/anthropic/v1/messages', {'x-api-key': second}, status=403, of='bot')      # an agent with no token is turned away before a request is read

    def test_a_service_that_is_not_served_and_a_path_outside_the_services_own_url(self):
        self.refused('/other/v1/messages', status=404)
        self.refused('/openai/admin/keys', status=404)
        self.refused('/openai/v1/../admin', status=404)
        self.refused('/', status=404)

    def test_a_dot_piece_is_refused_however_it_is_written_and_an_encoded_slash_without_one_is_forwarded_as_received(self):
        for path in ('/openai/v1/%2e%2e/admin', '/openai/v1/%2E%2E/admin', '/openai/v1/.%2e/admin', '/openai/v1/%2e./admin',
                     '/openai/v1/%2e%2e%2fadmin', '/openai/v1/models%2f..%2f..%2fadmin', '/openai/v1/%252e%252e/admin',
                     '/openai/v1/%25252e%25252e/admin', '/openai/v1/..%5cadmin', '/openai/v1/..\\admin', '/openai/v1/%2e/admin',
                     '/openai/v1/./admin', '/openai/v1/..', '/openai/v1/%2e%2e', '/openai/v1/' + ('%' + '25' * 9 + '2e') * 2 + '/admin'):
            self.refused(path, status=404)
        self.assertEqual(self.ask('/openai/v1/models/meta-llama%2FLlama-3?a=%2e%2e')[0], 200)
        self.assertEqual(Upstream.seen[-1]['path'], '/v1/models/meta-llama%2FLlama-3?a=%2e%2e', 'forwarded as it came')

    def test_a_token_issued_for_one_model_service_is_refused_for_another_and_one_issued_for_none_is_valid_for_each(self):
        one = key_proxy.issue(self.tokens, 'narrow', 'sk-', service='openai')
        self.assertEqual(self.ask('/openai/v1/chat/completions', {'Authorization': f'Bearer {one}'})[0], 200); Upstream.seen.clear()
        got, text = self.ask('/anthropic/v1/messages', {'x-api-key': one})
        self.assertEqual(got, 403); self.assertEqual(Upstream.seen, []); self.assertIn('another model service', json.loads(text)['error']['message'])
        self.assertEqual([self.ask(p)[0] for p in ('/anthropic/v1/messages', '/openai/v1/chat/completions')], [200, 200], 'the token of setUp names no service')

    def test_tokens_of_one_service_are_revoked_and_the_one_to_keep_and_those_of_another_are_not(self):
        a1 = key_proxy.issue(self.tokens, 'two', service='anthropic'); a2 = key_proxy.issue(self.tokens, 'two', service='anthropic')
        o1 = key_proxy.issue(self.tokens, 'two', service='openai')
        self.assertEqual(key_proxy.revoke(self.tokens, 'two', service='anthropic', keep=a2), 1)
        left = key_proxy.made_for(self.tokens)
        self.assertNotIn(key_proxy._hash(a1), left); self.assertEqual(left[key_proxy._hash(a2)], 'anthropic'); self.assertEqual(left[key_proxy._hash(o1)], 'openai')
        self.assertEqual(key_proxy.known(self.tokens)[key_proxy._hash(self.token)], 'bot', 'another agent is not touched')

    def test_a_service_with_no_file_is_refused_when_the_proxy_is_created(self):
        with self.assertRaises(key_proxy.model.Error): key_proxy.Proxy(['absent'], self.tokens)

class Limits(Base):
    cap = 2
    def test_past_its_daily_request_limit_an_agent_is_refused_and_another_agent_is_not(self):
        other = key_proxy.issue(self.tokens, 'other')
        self.assertEqual([self.ask('/anthropic/v1/messages')[0] for _ in range(3)], [200, 200, 429])
        self.assertEqual(len(Upstream.seen), 2)
        self.assertEqual(self.ask('/anthropic/v1/messages', {'x-api-key': other})[0], 200)

    def test_a_request_the_service_has_no_path_or_method_for_does_not_count_and_any_other_does(self):
        self.assertEqual([self.ask('/anthropic/v1/nowhere')[0] for _ in range(4)] + [self.ask('/anthropic/v1/nomethod')[0]], [404] * 4 + [405])
        self.assertEqual(self.proxy._counts.get('bot'), 0, 'each was counted, forwarded, and subtracted')
        self.assertEqual([self.ask('/anthropic/v1/bad')[0], self.ask('/anthropic/v1/messages')[0], self.ask('/anthropic/v1/messages')[0]], [400, 200, 429], 'a request the service refused counts')
        self.assertEqual(self.ask('/anthropic/v1/nowhere')[0], 429, 'past the limit nothing is forwarded, whatever it asks for')
        self.assertEqual(len(Upstream.seen), 7)

    def test_a_request_subtracted_from_the_count_is_subtracted_from_the_day_it_was_counted_in(self):
        self.proxy.count('bot'); day = self.proxy.count('bot')
        self.proxy.uncount('bot', '2000-01-01'); self.assertEqual(self.proxy._counts['bot'], 2, 'another day: nothing is taken off')
        self.proxy.uncount('bot', day); self.proxy.uncount('bot', day); self.proxy.uncount('bot', day)
        self.assertEqual(self.proxy._counts['bot'], 0, 'never below none')

    def test_a_new_day_resets_the_count(self):
        now = [1_800_000_000.0]; self.proxy.clock = lambda: now[0]
        self.assertEqual([self.ask('/anthropic/v1/messages')[0] for _ in range(3)], [200, 200, 429])
        now[0] += 86400
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)

def until(what, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what(): return True
        time.sleep(0.02)
    return False

class Caller(Base):
    """Who the caller is: the unit of the connection's peer (docs/design/agent-identity.md). The unit is a
    value the test sets, so these test what the proxy does with a unit, not that the kernel reports
    the right one (tests/test_peer.py, and the runs in docs/trials/agent-identity.md)."""
    def raw(self, of, send=b''):
        """One connection from the unit of `of` -> what it is answered, to the end of the connection."""
        s = socket.socket(); s.bind(('127.0.0.1', 0)); self.callers[s.getsockname()[1]] = of
        s.settimeout(5); s.connect(('127.0.0.1', self.server.server_address[1])); self.addCleanup(s.close)
        if send: s.sendall(send)
        got = b''
        while True:
            more = s.recv(65536)
            if not more: return got
            got += more

    def turned(self, before, after=''):
        """The sum of the counts in the lines for connections turned away, which are those lines and no others."""
        self.server.tell(now=True)
        for l in self.lines: self.assertTrue(l.startswith(before) and l.endswith(after), l)
        return sum(int(l[len(before):len(l) - len(after)]) for l in self.lines)

    def test_a_connection_from_no_agents_unit_is_answered_403_before_it_sends_anything_and_nothing_is_forwarded(self):
        began = time.monotonic(); got = self.raw(None)
        self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'sudo nobby exec AGENT -- COMMAND', got); self.assertLess(time.monotonic() - began, 3)
        whole = b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + b'\r\nContent-Length: 4000\r\n\r\n' + b'x' * 4000
        got = self.raw(None, whole)                                             # a valid token, a whole request: the answer still arrives
        self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'does not come from the unit of an agent', got)
        self.assertEqual(Upstream.seen, []); self.assertEqual(self.proxy._counts, {})
        self.assertEqual(self.turned('agent=- refused=no-agent-unit - / 403 n=', ' unit=user@1000.service'), 2)

    def test_a_token_of_another_agent_is_refused_and_the_line_names_both_agents(self):
        key_proxy.issue(self.tokens, 'other')
        status, text = self.ask('/anthropic/v1/messages', of='other')           # the token of bot, from the unit of other
        self.assertEqual(status, 403); self.assertIn(b'issued to another agent', text)
        self.assertEqual(Upstream.seen, []); self.assertEqual(self.proxy._counts, {})
        self.assertTrue(until(lambda: self.lines))
        self.assertEqual(self.lines, ['agent=other refused=token-of-another-agent POST /anthropic/v1/messages 403 token-of=bot'])
        self.assertNotIn(self.token, self.lines[0])

    def test_an_agent_with_no_token_is_turned_away_and_told_the_command_that_gives_it_one(self):
        got = self.raw('new')
        self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'sudo nobby keys grant new SERVICE', got)
        self.server.tell(now=True); self.assertEqual(self.lines, ['agent=new refused=no-token - / 403 n=1'])

    def test_a_caller_whose_unit_cannot_be_determined_is_answered_503(self):
        for failure in (peer.Unknown('the peer\'s socket was not found'), RuntimeError('x')):
            got = self.raw(failure); self.assertTrue(got.startswith(b'HTTP/1.1 503 ')); self.assertIn(b'could not determine the systemd unit', got)
        self.assertEqual(self.turned('agent=- refused=unidentified - / 503 n='), 2); self.assertEqual(Upstream.seen, [])

    def test_the_agent_of_a_request_is_its_units_for_the_count_the_limit_and_the_line(self):
        self.proxy.cap = 1
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)
        self.assertEqual(self.proxy._counts, {'bot': 1})
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 429)
        self.assertEqual(self.ask('/anthropic/v1/messages', {}, of='bot')[0], 401)             # no token: refused as before, and the line has its unit's agent
        self.assertTrue(until(lambda: any('missing-token' in l for l in self.lines)))
        self.assertIn('agent=bot refused=missing-token POST /anthropic/v1/messages 401', self.lines)

    def test_an_agent_has_no_more_connections_than_it_may_counted_from_accept_and_another_agent_is_not_refused(self):
        self.proxy.connections = 2; other = key_proxy.issue(self.tokens, 'other')
        held = []
        for _ in range(2):
            s = socket.socket(); s.bind(('127.0.0.1', 0)); self.callers[s.getsockname()[1]] = 'bot'; s.connect(('127.0.0.1', self.server.server_address[1])); held.append(s); self.addCleanup(s.close)
        self.assertTrue(until(lambda: self.proxy._open.get('bot') == 2), 'each is counted when it is accepted, with nothing sent')
        got = self.raw('bot'); self.assertTrue(got.startswith(b'HTTP/1.1 429 ')); self.assertIn(b'limit of connections', got)
        self.assertEqual(self.ask('/anthropic/v1/messages', {'x-api-key': other})[0], 200)
        for s in held: s.close()
        self.assertTrue(until(lambda: 'bot' not in self.proxy._open)); self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)
        self.server.tell(now=True); self.assertIn('agent=bot refused=connection-limit-exceeded - / 429 n=1', self.lines)

    def test_a_connection_is_counted_until_its_response_is_written_not_until_its_client_closes(self):
        s = socket.socket(); s.bind(('127.0.0.1', 0)); self.callers[s.getsockname()[1]] = 'bot'; s.settimeout(5)
        s.connect(('127.0.0.1', self.server.server_address[1])); self.addCleanup(s.close)
        self.assertTrue(until(lambda: self.proxy._open.get('bot') == 1 and len(self.server._held) == 1))
        s.sendall(b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + b'\r\nContent-Length: 2\r\n\r\n{}')
        got = b''
        while b'0\r\n\r\n' not in got: got += s.recv(4096)
        self.assertTrue(until(lambda: not self.proxy._open and not self.server._held), 'the client has its response and has not closed')
        status, _ = self.ask('/anthropic/v1/messages', {}, of='bot'); self.assertEqual(status, 401)
        self.assertTrue(until(lambda: not self.proxy._open and not self.server._held), 'a refusal is a response too')

    def test_connections_turned_away_are_logged_as_counts_and_the_kinds_above_the_limit_as_one(self):
        for i in range(key_proxy.KINDS + 3): self.server.turned('-', 'no-agent-unit', 403, f'u{i:02}.service')
        for _ in range(4): self.server.turned('-', 'no-agent-unit', 403, 'u00.service')
        self.server.tell(); self.assertEqual(len(self.lines), key_proxy.KINDS + 1)
        self.assertEqual(self.lines[0], 'agent=- refused=no-agent-unit - / 403 n=5 unit=u00.service'); self.assertEqual(self.lines[-1], 'agent=- refused=turned-away - / 403 n=3')
        self.server.turned('-', 'no-agent-unit', 403, 'u.service'); self.server.tell()
        self.assertEqual(len(self.lines), key_proxy.KINDS + 1, 'no more lines until the interval has passed')
        self.server.tell(now=True); self.assertEqual(len(self.lines), key_proxy.KINDS + 2)

    def test_the_caller_is_the_kernels_answer_unless_a_test_gives_another_and_connections_wait_in_a_backlog_of_128(self):
        self.assertIs(key_proxy.Proxy(['anthropic'], self.tokens).peer, peer.of)
        self.assertEqual(key_proxy._Server.request_queue_size, 128)
        with open(os.path.join(REPO, 'units', 'nobby-key-proxy.service')) as f: unit = f.read()
        self.assertIn('\nRestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK\n', unit)
        self.assertIn(f'\nRestartPreventExitStatus=2 {key_proxy.UNIDENTIFIED}\n', unit)

class OneAgentAndTheOthers(Base):
    """What one agent can take from the others is bounded."""
    def another(self, **settings):
        """A second server on the same rules, with other settings -> its port."""
        connections = settings.pop('connections', key_proxy.CONNECTIONS)
        for name, value in settings.items(): self.addCleanup(setattr, key_proxy, name, getattr(key_proxy, name)); setattr(key_proxy, name, value)
        s = key_proxy.server(self.proxy, 0, connections)
        self.addCleanup(s.server_close); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.shutdown)
        return s.server_address[1]

    def held(self, port, of='new'):
        """One connection from the unit of an agent with no token, which reads its answer and does not close."""
        s = socket.socket(); s.bind(('127.0.0.1', 0)); self.callers[s.getsockname()[1]] = of
        s.settimeout(5); s.connect(('127.0.0.1', port)); self.addCleanup(s.close)
        return s, s.recv(4096)

    def test_a_connection_that_is_turned_away_holds_none_of_the_connections_all_agents_share(self):
        # Issue 109: it held one for the time it has to read its answer, so an agent with no token that opened connections
        # had every other agent answered too-many-connections.
        port = self.another(connections=1)
        first, answer = self.held(port)
        self.assertTrue(answer.startswith(b'HTTP/1.1 403 '))
        again, answer = self.held(port)                                # at once, while the first still waits: not 503
        self.assertTrue(answer.startswith(b'HTTP/1.1 403 '), answer[:40])

    def test_no_more_than_the_limit_wait_to_be_read_from_and_one_more_is_answered_and_closed_at_once(self):
        port = self.another(CLOSING=1)
        first, answer = self.held(port)
        began = time.monotonic(); second, answer = self.held(port)
        self.assertTrue(answer.startswith(b'HTTP/1.1 403 '))
        took = None
        while time.monotonic() - began < 2 * key_proxy.LINGER:         # a write fails once the proxy has closed the connection
            try: second.sendall(b'x')
            except OSError: took = time.monotonic() - began; break
            time.sleep(0.02)
        self.assertIsNotNone(took); self.assertLess(took, key_proxy.LINGER / 2)                    # closed with no wait

    def test_a_tokens_agent_and_its_service_come_from_one_reading_of_the_file(self):
        # The file as it is when a token made for one service is revoked between two readings:
        # the first reading has the token, any later one has not.
        h, readings = key_proxy._hash(self.token), []
        self.addCleanup(setattr, key_proxy, '_lines', key_proxy._lines)
        key_proxy._lines = lambda path, fails=False: (readings.append(1), [(h, 'bot', 'anthropic')] if len(readings) == 1 else [])[1]
        self.proxy._seen = 'another file'
        status, _ = self.ask('/openai/v1/chat/completions', of='bot')
        self.assertEqual(status, 403, 'read twice, the token was its agent\'s by the first reading and good for every service by the second')
        self.assertEqual(Upstream.seen, []); self.assertEqual(len(readings), 1)

    def test_a_tokens_file_the_proxy_could_not_read_grants_nothing_and_is_read_again_when_only_its_owner_changed(self):
        # Issue 112. The file as the proxy's user finds it before it is given to that user: open() fails with
        # EACCES. A change of owner then changes neither its inode, its size nor its modification time.
        def closed(path, *a, **k):
            if path == self.tokens: raise PermissionError(13, 'Permission denied', path)
            return open(path, *a, **k)
        key_proxy.open = closed; self.addCleanup(lambda: vars(key_proxy).pop('open', None))
        before = os.stat(self.tokens)
        self.assertEqual(self.ask('/anthropic/v1/messages', of='bot')[0], 403, 'no token is accepted from a file that cannot be read')
        self.assertEqual((Upstream.seen, self.proxy._tokens, self.proxy._seen), ([], {}, None))
        del key_proxy.open
        after = os.stat(self.tokens)
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns), (before.st_ino, before.st_size, before.st_mtime_ns))
        self.assertEqual(self.ask('/anthropic/v1/messages', of='bot')[0], 200, 'the same file, readable now, was not read again')

    def test_issue_writes_the_tokens_file_under_another_name_sets_its_owner_and_mode_and_then_renames_it(self):
        # Issue 112. The owner is set on FILE.new before the rename, and the file of the name FILE is a new inode.
        events, me = [], (os.getuid(), os.getgid())
        fchown, replace = os.fchown, os.replace
        self.addCleanup(setattr, os, 'fchown', fchown); self.addCleanup(setattr, os, 'replace', replace)
        os.fchown = lambda fd, uid, gid: (events.append(('fchown', os.fstat(fd).st_ino, os.stat(self.tokens + '.new').st_ino, os.fstat(fd).st_mode & 0o777, (uid, gid))), fchown(fd, uid, gid))[1]
        os.replace = lambda a, b: (events.append(('replace', a, b)), replace(a, b))[1]
        before = os.stat(self.tokens).st_ino
        second = key_proxy.issue(self.tokens, 'other', owner=me)
        new = os.stat(self.tokens)
        self.assertEqual(events, [('fchown', new.st_ino, new.st_ino, 0o600, me), ('replace', self.tokens + '.new', self.tokens)])
        self.assertNotEqual(new.st_ino, before); self.assertEqual(new.st_mode & 0o777, 0o600); self.assertFalse(os.path.exists(self.tokens + '.new'))
        self.assertEqual(key_proxy.known(self.tokens), {key_proxy._hash(self.token): 'bot', key_proxy._hash(second): 'other'}, 'the token there was is kept')
        # Without an owner given, the new file has the owner of the file it replaces.
        del events[:]; key_proxy.issue(self.tokens, 'third')
        self.assertEqual([e[4] for e in events if e[0] == 'fchown'], [(new.st_uid, new.st_gid)])
        # An owner that cannot be set: the token is not issued and the tokens file is unchanged.
        def refused(fd, uid, gid): raise PermissionError(1, 'Operation not permitted')
        os.fchown = refused; text = open(self.tokens).read()
        with self.assertRaises(PermissionError): key_proxy.issue(self.tokens, 'fourth', owner=me)
        self.assertEqual(open(self.tokens).read(), text)
        self.assertEqual(self.ask('/anthropic/v1/messages', of='bot')[0], 200, 'the proxy reads the renamed file')

    def test_an_agent_has_no_more_requests_in_progress_than_it_may_and_another_agent_is_not_delayed(self):
        self.proxy.requests = 1; Upstream.go.clear(); self.addCleanup(Upstream.go.set)
        other = key_proxy.issue(self.tokens, 'other')
        first = []
        t = threading.Thread(target=lambda: first.append(self.ask('/anthropic/v1/slow'))); t.start()
        for _ in range(100):
            if Upstream.seen: break
            time.sleep(0.05)
        status, text = self.ask('/anthropic/v1/messages')
        self.assertEqual(status, 429); self.assertIn(b'requests in progress', text)
        self.assertEqual(self.ask('/anthropic/v1/messages', {'x-api-key': other})[0], 200)
        self.assertEqual(self.proxy._counts.get('bot'), 1, 'the one refused is not counted against its day')
        Upstream.go.set(); t.join(10)
        self.assertEqual(first[0][0], 200); self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)
        self.assertTrue(any(l.startswith('agent=bot refused=concurrency-limit-exceeded ') for l in self.lines))

    def test_the_proxy_holds_no_more_connections_than_it_may_and_says_so_in_a_line(self):
        port = self.another(connections=2)
        held = [socket.create_connection(('127.0.0.1', port), timeout=5) for _ in range(2)]
        time.sleep(0.2)
        one_more = socket.create_connection(('127.0.0.1', port), timeout=5)
        self.assertTrue(one_more.recv(4096).startswith(b'HTTP/1.1 503')); one_more.close()
        for _ in range(40):                    # the line is written after the response is sent
            if self.lines: break
            time.sleep(0.05)
        self.assertIn('agent=- refused=too-many-connections - / 503', self.lines); self.assertEqual(Upstream.seen, [])
        for s in held: s.close()
        for _ in range(40):
            try:
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request('POST', '/anthropic/v1/messages', b'{}', {'x-api-key': self.token})
                status = c.getresponse().status; c.close()
            except OSError: status = 0
            if status == 200: break
            time.sleep(0.05)
        else: self.fail('a connection that ended did not make room for another')

    def test_a_request_that_does_not_arrive_is_dropped(self):
        port = self.another(WAIT=0.3)
        s = socket.create_connection(('127.0.0.1', port), timeout=5); self.addCleanup(s.close)
        s.sendall(b'POST /anthropic/v1/messages HTT')                 # and no more of it
        self.assertEqual(s.recv(4096), b'')

    def test_the_headers_of_a_request_have_their_time_to_arrive_however_slowly_it_is_sent(self):
        port = self.another(WAIT=0.6)
        s = socket.create_connection(('127.0.0.1', port), timeout=5); self.addCleanup(s.close)
        began, sent = time.monotonic(), 0
        try:
            for byte in b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + b'x' * 400:       # a byte at a time, never silent for long
                s.sendall(bytes([byte])); sent += 1; time.sleep(0.02)
        except OSError: pass
        self.assertLess(time.monotonic() - began, 4, 'it was ended while it was still sending'); self.assertLess(sent, 400)
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)

    def test_a_connection_carries_one_request_and_is_closed_after_its_response(self):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=10)
        c.request('POST', '/anthropic/v1/messages', b'{}', {'x-api-key': self.token}); r = c.getresponse()
        self.assertEqual((r.status, r.getheader('Connection'), r.read()), (200, 'close', b'one two three'))
        self.assertIsNone(c.sock, 'the client was told the connection is closed, and closed its end')
        s = socket.create_connection(('127.0.0.1', self.server.server_address[1]), timeout=10); self.addCleanup(s.close)
        one = b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + b'\r\nContent-Length: 2\r\n\r\n{}'
        s.sendall(one + one)                                        # two requests on one connection
        got = b''
        try:
            while True:
                more = s.recv(4096)
                if not more: break
                got += more
        except OSError: pass                                        # closed with the second request unread
        time.sleep(0.3)
        self.assertLessEqual(got.count(b'HTTP/1.1 200'), 1); self.assertEqual(len(Upstream.seen), 2, 'the first of the two was forwarded, and the one before them')

    def test_a_response_that_has_started_is_aborted_and_not_started_a_second_time(self):
        s = socket.create_connection(('127.0.0.1', self.server.server_address[1]), timeout=10); self.addCleanup(s.close)
        s.sendall(b'POST /anthropic/v1/breaks HTTP/1.1\r\nx-api-key: ' + self.token.encode() + b'\r\nContent-Length: 2\r\n\r\n{}')
        got = b''
        while True:
            more = s.recv(4096)
            if not more: break
            got += more
        self.assertTrue(got.startswith(b'HTTP/1.1 200 ')); self.assertEqual(got.count(b'HTTP/1.1 '), 1, 'one answer, broken off'); self.assertNotIn(b'502', got)
        for _ in range(40):
            if self.lines: break
            time.sleep(0.05)
        self.assertTrue(any(' failed:' in l for l in self.lines), self.lines)

    def test_a_request_with_transfer_encoding_or_two_content_lengths_is_refused_and_nothing_is_forwarded(self):
        for head in ('Transfer-Encoding: chunked', 'Content-Length: 2\r\nContent-Length: 20', 'Content-Length: two', 'Content-Length: -2',
                     'Transfer-Encoding:\r\nTransfer-Encoding: chunked\r\nContent-Length: 2'):
            s = socket.create_connection(('127.0.0.1', self.server.server_address[1]), timeout=5)
            s.sendall(b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + f'\r\n{head}\r\n\r\n{{}}'.encode())
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 400 '), head); s.close()
        for _ in range(40):                    # a line is written after its response is sent
            if len(self.lines) >= 5: break
            time.sleep(0.05)
        self.assertEqual(Upstream.seen, []); self.assertEqual(self.proxy._counts, {}, 'none was counted')
        self.assertTrue(all(l.startswith('agent=bot refused=framing ') for l in self.lines) and len(self.lines) == 5, self.lines)
        self.assertEqual(self.ask('/anthropic/v1/messages', body=None, method='GET')[0], 200, 'a request with no body gives no length')

    def test_a_request_with_a_folded_header_line_is_refused_and_nothing_is_forwarded(self):
        """Issue #57: a header line folded over more than one line (obs-fold) is refused with 400."""
        for fold in ('X-B: b\r\n\tAuthorization: Bearer other', 'X-B: b\r\n x-api-key: other'):
            s = socket.create_connection(('127.0.0.1', self.server.server_address[1]), timeout=5)
            s.sendall(b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + f'\r\n{fold}\r\nContent-Length: 2\r\n\r\n{{}}'.encode())
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 400 '), fold); s.close()
        for _ in range(40):
            if len(self.lines) >= 2: break
            time.sleep(0.05)
        self.assertEqual(Upstream.seen, []); self.assertEqual(self.proxy._counts, {}, 'none was counted')
        self.assertTrue(all(l.startswith('agent=bot refused=framing ') for l in self.lines) and len(self.lines) == 2, self.lines)
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200, 'a request with no folded line is forwarded')

    def test_a_connection_no_thread_could_be_started_for_releases_its_slot(self):
        import socketserver
        port = self.another(connections=1)
        real, failed = socketserver.ThreadingMixIn.process_request, []
        def no_thread(server, request, client_address):
            if isinstance(server, key_proxy._Server) and not failed: failed.append(1); raise RuntimeError("can't start new thread")
            return real(server, request, client_address)
        self.addCleanup(setattr, socketserver.ThreadingMixIn, 'process_request', real); socketserver.ThreadingMixIn.process_request = no_thread
        s = socket.create_connection(('127.0.0.1', port), timeout=5); self.assertEqual(s.recv(64), b''); s.close()
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request('POST', '/anthropic/v1/messages', b'{}', {'x-api-key': self.token})
        self.assertEqual((failed, c.getresponse().status), ([1], 200)); c.close()

    def test_a_large_body_arrives_whole_and_is_never_buffered_whole(self):
        body = os.urandom(5 << 20)
        reads = []
        real = key_proxy._Body.read
        self.addCleanup(setattr, key_proxy._Body, 'read', real)
        key_proxy._Body.read = lambda s, n=-1: (lambda d: (reads.append(len(d)), d)[1])(real(s, n))
        self.assertEqual(self.ask('/anthropic/v1/messages', body=body)[0], 200)
        self.assertEqual(hashlib.sha256(Upstream.seen[0]['body']).hexdigest(), hashlib.sha256(body).hexdigest())
        self.assertEqual(Upstream.seen[0]['headers']['content-length'], str(5 << 20))
        self.assertLessEqual(max(reads), 1 << 16, 'it was read in pieces'); self.assertEqual(sum(reads), 5 << 20)
        self.assertTrue(any(f' in={5 << 20} ' in l for l in self.lines))

class KeepsNoSecret(Base):
    def test_the_tokens_file_holds_no_token_only_its_sha256_and_only_its_owner_reads_it(self):
        with open(self.tokens) as f: text = f.read()
        self.assertNotIn(self.token, text); self.assertRegex(text, r'^[0-9a-f]{64} bot\n$')
        self.assertEqual(os.stat(self.tokens).st_mode & 0o777, 0o600)
        self.assertTrue(self.token.startswith('sk-test-')); self.assertGreater(len(self.token), 60)

    def test_a_line_is_written_for_each_request_with_the_agent_and_without_key_token_or_content(self):
        self.ask('/anthropic/v1/messages?x=secret-in-query'); self.ask('/anthropic/v1/messages', {'x-api-key': 'sk-test-not-given'})
        import time
        for _ in range(50):                       # the line of a request is written once its response is sent
            if len(self.lines) == 2: break
            time.sleep(0.1)
        lines = sorted(self.lines)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], 'agent=bot refused=invalid-token POST /anthropic/v1/messages 401')       # the agent is its unit's, whatever it sends as a token
        self.assertRegex(lines[1], r'^agent=bot service=anthropic POST /v1/messages 200 in=21 out=13 ms=\d+$')
        for word in (REAL, self.token, 'secret', 'not-given'): self.assertNotIn(word, '\n'.join(self.lines))

    def test_an_agent_that_disconnects_before_the_response_leaves_one_line_and_no_traceback(self):
        import socket, time
        c = socket.create_connection(('127.0.0.1', self.server.server_address[1]))
        c.sendall(b'POST /anthropic/v1/messages HTTP/1.1\r\nx-api-key: ' + self.token.encode() + b'\r\nContent-Length: 50\r\n\r\nhalf')
        time.sleep(0.3)                             # its unit was read when the connection was accepted
        c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, __import__('struct').pack('ii', 1, 0)); c.close()
        for _ in range(50):
            if self.lines: break
            time.sleep(0.1)
        self.assertEqual(len(self.lines), 1); self.assertRegex(self.lines[0], r'^agent=bot ended=\w+$')
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200, 'the request that broke off is not left under way')

    def test_it_listens_on_127_0_0_1_only(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')

    def test_an_agents_name_that_is_not_a_name_is_given_no_token(self):
        with self.assertRaises(ValueError): key_proxy.issue(self.tokens, 'Bad Name')

class CountsOutlastARestart(Base):
    cap = 2
    def again(self):
        """A second proxy over the same files, as after a restart."""
        return key_proxy.Proxy(['anthropic'], self.tokens, cap=2, log=self.lines.append, counts_file=self.counts, clock=self.proxy.clock, peer=self.unit_of)

    def setUp(self):
        super().setUp()
        self.counts = os.path.join(TOP, f'counts-{id(self)}')
        self.proxy.counts_file = self.counts

    def test_a_proxy_restarted_goes_on_from_the_stored_count(self):
        self.assertEqual([self.ask('/anthropic/v1/messages')[0] for _ in range(2)], [200, 200])
        with open(self.counts) as f: kept = json.load(f)
        self.assertEqual(kept['counts'], {'bot': 2}); self.assertEqual(os.stat(self.counts).st_mode & 0o777, 0o600)
        with self.assertRaises(key_proxy.Refused) as c: self.again().count('bot')
        self.assertEqual(c.exception.status, 429)
        self.again().count('other')                                # another agent is not limited by it

    def test_a_file_left_in_the_form_before_is_read_and_used(self):
        import time as t
        with open(self.counts, 'w') as f: json.dump({'day': t.strftime('%Y-%m-%d', t.gmtime()), 'bot': 2, 'other': 1}, f)
        p = self.again()
        with self.assertRaises(key_proxy.Refused): p.count('bot')
        p.count('other')
        with open(self.counts) as f: self.assertEqual(json.load(f)['counts'], {'bot': 2, 'other': 2})

    def test_an_agent_named_day_is_counted_as_any_other(self):
        token = key_proxy.issue(self.tokens, 'day')
        self.assertEqual([self.ask('/anthropic/v1/messages', {'x-api-key': token})[0] for _ in range(3)], [200, 200, 429])
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200, 'another agent is not held by it')
        with open(self.counts) as f: kept = json.load(f)
        self.assertEqual(kept['counts'], {'day': 2, 'bot': 1}); self.assertRegex(kept['day'], r'^\d{4}-\d\d-\d\d$')
        with self.assertRaises(key_proxy.Refused): self.again().count('day')

    def test_a_count_stored_on_another_day_does_not_apply(self):
        now = [1_800_000_000.0]; self.proxy.clock = lambda: now[0]
        self.assertEqual([self.ask('/anthropic/v1/messages')[0] for _ in range(3)], [200, 200, 429])
        now[0] += 86400
        self.again().count('bot')

    def test_a_file_that_cannot_be_parsed_counts_as_none_and_one_that_cannot_be_written_still_counts_in_memory(self):
        with open(self.counts, 'w') as f: f.write('not json')
        self.again().count('bot')
        for bad in ('{"day": 5}', '{"day": "x", "bot": -3}', '{"day": "x", "bot": "many"}', '[1]'):
            with open(self.counts, 'w') as f: f.write(bad)
            self.assertEqual({k: v for k, v in self.again()._counts.items() if k != 'day'}, {}, bad)
        p = key_proxy.Proxy(['anthropic'], self.tokens, cap=1, log=self.lines.append, counts_file=os.path.join(TOP, 'no-such-directory', 'counts'))
        p.count('bot')
        with self.assertRaises(key_proxy.Refused): p.count('bot')
        self.assertEqual([l for l in self.lines if 'unsaved' in l], ['agent=- unsaved=FileNotFoundError'], 'said once')

RUN = '4bf92f3577b34da6a3ce929d0e0e4736'           # the run ID of the agent unit in Spans

def values(span):
    """The attributes of a span -> {key: value}."""
    def of(v): return v.get('stringValue', v.get('boolValue', int(v['intValue']) if 'intValue' in v else v.get('arrayValue')))
    return {a['key']: of(a['value']) for a in span['attributes']}

class Collected:
    """In place of hs.Sender: keeps each span given to put()."""
    def __init__(self): self.got, self.closed = [], None
    def put(self, one): self.got.append(one)
    def said(self): return {'sent': len(self.got), 'dropped': 0, 'failed': 0, 'why': '', 'waiting': 0}
    def close(self, wait): self.closed = wait; return True

class Spans(Base):
    """The span of each request (docs/design/proxy-spans.md, implementation step 2). The sender is
    Collected, and the unit's ExecStart= and Environment= are values the test sets: these test the
    span the proxy builds, not that the telemetry proxy stores it or what systemctl returns."""
    cap = 3
    def setUp(self):
        super().setUp()
        self.spans, self.unit, self.shown, self.reads = Collected(), None, {'ExecStart': '{ path=/x ; argv[]=/usr/libexec/nobby-agents-harness/sandbox --code /c -- /c/a.py ; ignore_errors=no }', 'TriggeredBy': 'agent-bot.timer', 'Restart': 'no', 'Environment': 'NOBBY_AGENT=bot'}, 0
        def show(unit, *properties): self.reads += 1; return dict(self.shown)
        self.proxy.spans, self.proxy.units = self.spans, hs.Units(show=show, commands=lambda unit: systemd_mock.commands_of(self.shown.get('ExecStart')))

    def unit_of(self, conn):
        who = super().unit_of(conn)
        return who._replace(unit=self.unit or who.unit, invocation_id=RUN) if who.agent else who

    def one(self):
        self.assertTrue(until(lambda: len(self.spans.got) == 1), self.spans.got); return self.spans.got[0]

    def test_a_model_request_of_a_scheduled_agent_unit_has_one_chat_span_in_the_runs_trace_under_the_run_span(self):
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200)
        s = self.one(); a = values(s)
        self.assertEqual((s['name'], s['kind'], s['traceId'], s['parentSpanId'], s['status']), ('chat', 3, RUN, RUN[:16], {}))
        self.assertLess(int(s['startTimeUnixNano']), int(s['endTimeUnixNano']))
        self.assertEqual(a, {'gen_ai.operation.name': 'chat', 'gen_ai.provider.name': 'anthropic', 'nobby.model.service': 'anthropic', 'gen_ai.agent.name': 'bot',
                             'nobby.unit': 'agent-bot.service', 'nobby.run_id': RUN, 'nobby.version': key_proxy.__version__, 'server.address': '127.0.0.1',
                             'server.port': self.up.server_address[1], 'http.request.method': 'POST', 'url.path': '/v1/messages', 'http.response.status_code': 200,
                             'http.request.body.size': 21, 'http.response.body.size': 13, 'nobby.source': 'harness'})
        text = json.dumps(s)
        for secret in (self.token, REAL, 'secret words', 'one two three'): self.assertNotIn(secret, text)

    def test_a_daemon_agent_unit_has_each_span_as_the_root_span_of_a_trace_of_its_own(self):
        self.shown['ExecStart'] = self.shown['ExecStart'].replace('sandbox --code', 'sandbox --daemon --code')
        self.ask('/openai/v1/chat/completions'); self.ask('/openai/v1/chat/completions')
        self.assertTrue(until(lambda: len(self.spans.got) == 2))
        a, b = self.spans.got
        self.assertNotIn('parentSpanId', a); self.assertNotIn('parentSpanId', b)
        self.assertNotEqual(a['traceId'], b['traceId']); self.assertNotIn(RUN, (a['traceId'], b['traceId']))
        self.assertEqual((values(a)['nobby.run_id'], values(a)['gen_ai.provider.name'], values(a)['url.path']), (RUN, 'openai', '/v1/chat/completions'))
        self.assertEqual(self.reads, 1, 'the unit is read once for a run ID')

    def test_a_unit_whose_execstart_cannot_be_read_has_a_root_span_and_is_read_again_at_the_next_request(self):
        self.shown = {}
        self.ask('/anthropic/v1/messages'); s = self.one()
        self.assertNotIn('parentSpanId', s); self.assertNotEqual(s['traceId'], RUN)
        self.ask('/anthropic/v1/messages'); self.assertTrue(until(lambda: len(self.spans.got) == 2)); self.assertEqual(self.reads, 2)

    def test_a_traceparent_header_gives_the_trace_and_the_parent_and_no_trace_context_is_forwarded(self):
        there = '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01'
        self.ask('/anthropic/v1/messages', {'x-api-key': self.token, 'traceparent': there, 'tracestate': 'k=v', 'baggage': 'user=someone'})
        s = self.one()
        self.assertEqual((s['traceId'], s['parentSpanId']), ('0af7651916cd43dd8448eb211c80319c', 'b7ad6b7169203331'))
        self.assertEqual(values(s)['nobby.run_id'], RUN); self.assertEqual(values(s)['gen_ai.agent.name'], 'bot')
        sent = Upstream.seen[0]['headers']
        for name in ('traceparent', 'tracestate', 'baggage'): self.assertNotIn(name, sent)
        self.assertNotIn('someone', json.dumps(s))

    def test_a_traceparent_header_that_is_not_valid_is_ignored(self):
        for bad in ('01-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01', '00-' + '0' * 32 + '-b7ad6b7169203331-01', 'x'):
            self.ask('/anthropic/v1/messages', {'x-api-key': self.token, 'traceparent': bad})
        self.assertTrue(until(lambda: len(self.spans.got) == 3))
        self.assertEqual({(s['traceId'], s['parentSpanId']) for s in self.spans.got}, {(RUN, RUN[:16])})

    def test_the_transient_unit_of_nobby_run_is_under_the_run_span_and_that_of_a_command_has_no_parent(self):
        self.unit = 'agent-bot.run-0123456789abcdef.service'
        self.ask('/anthropic/v1/messages'); s = self.one()
        self.assertEqual((s['traceId'], s['parentSpanId'], values(s)['nobby.unit']), (RUN, RUN[:16], self.unit))
        self.spans.got.clear(); self.unit = 'agent-bot.cmd-0123456789abcdef.service'
        self.ask('/anthropic/v1/messages'); s = self.one()
        self.assertEqual(s['traceId'], RUN); self.assertNotIn('parentSpanId', s)

    def test_a_path_that_is_no_model_call_has_a_span_named_by_its_method_with_no_operation(self):
        self.ask('/anthropic/v1/models?limit=5', method='GET', body=None)
        s = self.one(); a = values(s)
        self.assertEqual((s['name'], a['url.path'], a['http.request.method']), ('GET', '/v1/models', 'GET'))
        self.assertNotIn('gen_ai.operation.name', a); self.assertNotIn('gen_ai.provider.name', a)
        self.assertEqual(a['http.request.body.size'], 0)

    def test_a_status_of_400_or_above_from_the_model_service_is_an_error_that_the_proxy_did_not_refuse(self):
        self.assertEqual(self.ask('/anthropic/v1/bad')[0], 400)
        s = self.one(); a = values(s)
        self.assertEqual((s['status'], a['error.type'], a['http.response.status_code']), ({'code': 2, 'message': 'http_400'}, 'http_400', 400))
        self.assertNotIn('nobby.key_proxy.refused', a)

    def test_a_request_the_proxy_refuses_has_an_error_span_with_the_kind_and_the_refused_attribute(self):
        self.assertEqual(self.ask('/absent/v1/messages')[0], 404)
        s = self.one(); a = values(s)
        self.assertEqual((s['name'], s['status'], a['error.type'], a['http.response.status_code'], a['nobby.key_proxy.refused']), ('POST', {'code': 2, 'message': 'no-service'}, 'no-service', 404, True))
        self.assertNotIn('nobby.model.service', a); self.assertEqual((s['traceId'], s['parentSpanId']), (RUN, RUN[:16]))
        self.spans.got.clear()
        for _ in range(3): self.ask('/anthropic/v1/messages')                  # cap = 3: the fourth is over the daily limit
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 429)
        self.assertTrue(until(lambda: len(self.spans.got) == 4))
        a = values(self.spans.got[-1])
        self.assertEqual((a['error.type'], a['http.response.status_code'], a['nobby.key_proxy.refused'], a['nobby.model.service']), ('daily-limit-exceeded', 429, True, 'anthropic'))

    def test_refusals_over_sixteen_in_ten_seconds_for_one_agent_have_no_span_and_are_counted_in_one_line(self):
        for _ in range(20): self.ask('/absent/x')
        self.assertTrue(until(lambda: len(self.spans.got) == 16)); time.sleep(0.3); self.assertEqual(len(self.spans.got), 16)
        self.proxy.tick()
        self.assertIn('agent=bot spans-not-sent=refusal-limit n=4', self.lines)
        self.assertEqual(len([l for l in self.lines if 'refused=no-service' in l]), 20, 'every refusal still has its line')

    def test_a_model_service_that_does_not_respond_has_an_error_span_that_is_not_a_refusal_whatever_the_limit(self):
        for _ in range(hs.REFUSALS): self.proxy.limit.allow('bot')
        self.up.shutdown(); self.up.server_close()
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 502)
        s = self.one(); a = values(s)
        self.assertEqual((s['name'], a['error.type'], a['http.response.status_code']), ('chat', 'no-response', 502)); self.assertNotIn('nobby.key_proxy.refused', a)

    def test_a_connection_refused_before_a_request_is_read_has_no_span(self):
        self.assertEqual(self.ask('/anthropic/v1/messages', of=None)[0], 403)
        time.sleep(0.3); self.assertEqual(self.spans.got, [])

    def test_a_unit_that_sets_nobby_otel_off_has_no_span(self):
        self.shown['Environment'] = 'NOBBY_AGENT=bot NOBBY_OTEL=off'
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200); self.assertEqual(self.ask('/absent/x')[0], 404)
        time.sleep(0.3); self.assertEqual(self.spans.got, [])

    def test_stop_sends_the_span_of_a_request_in_progress_with_the_end_reason_and_it_has_no_second_span(self):
        Upstream.go.clear()
        got = []
        t = threading.Thread(target=lambda: got.append(self.ask('/anthropic/v1/slow')), daemon=True); t.start()
        self.assertTrue(until(lambda: any(r.get('waiting') for r in Upstream.seen)))
        self.proxy.stop(wait=1)
        s = self.one(); a = values(s)
        self.assertEqual((a['nobby.end'], a['url.path'], a['http.request.body.size']), ('service-stopped', '/v1/slow', 21))
        self.assertNotIn('error.type', a); self.assertNotIn('http.response.status_code', a); self.assertEqual(s['status'], {})
        self.assertEqual(self.spans.closed, 1)
        Upstream.go.set(); t.join(10); self.assertEqual(got[0][0], 200)
        time.sleep(0.3); self.assertEqual(len(self.spans.got), 1)

    USAGE = {'gen_ai.response.model': 'model-x-1', 'gen_ai.response.finish_reasons': {'values': [{'stringValue': 'end_turn'}]}, 'gen_ai.usage.input_tokens': 17,
             'gen_ai.usage.output_tokens': 3, 'gen_ai.usage.cache_read.input_tokens': 5}

    def test_a_json_response_to_a_model_call_puts_the_usage_fields_on_the_span_and_the_model_in_its_name(self):
        status, text = self.ask('/anthropic/v1/counted/messages')
        self.assertEqual((status, text), (200, MESSAGE))
        s = self.one(); a = values(s)
        self.assertEqual(s['name'], 'chat model-x-1')
        self.assertEqual({k: v for k, v in a.items() if k.startswith('gen_ai.response.') or k.startswith('gen_ai.usage.')},
                         {**self.USAGE, 'gen_ai.response.id': 'msg_1', 'gen_ai.usage.cache_creation.input_tokens': 0})
        self.assertNotIn('nobby.usage.unread', a); self.assertNotIn('the answer text', json.dumps(s))

    def test_a_streamed_response_to_a_model_call_puts_the_usage_fields_on_the_span(self):
        status, text = self.ask('/anthropic/v1/streamed/messages')
        self.assertEqual((status, text), (200, EVENTS))
        s = self.one(); a = values(s)
        self.assertEqual(s['name'], 'chat model-x-1')
        self.assertEqual({k: v for k, v in a.items() if k.startswith('gen_ai.response.') or k.startswith('gen_ai.usage.')}, {**self.USAGE, 'gen_ai.response.id': 'msg_2'})
        self.assertNotIn('the answer text', json.dumps(s))

    def test_a_model_service_in_usage_off_has_a_span_with_none_of_the_response_body_fields(self):
        self.proxy.usage_off = frozenset({'anthropic'})
        self.assertEqual(self.ask('/anthropic/v1/counted/messages'), (200, MESSAGE))
        s = self.one(); a = values(s)
        self.assertEqual(s['name'], 'chat'); self.assertEqual(a['http.response.body.size'], len(MESSAGE))
        self.assertEqual([k for k in a if k.startswith('gen_ai.response.') or k.startswith('gen_ai.usage.') or k == 'nobby.usage.unread'], [])
        self.spans.got.clear()
        self.assertEqual(self.ask('/older/v1/counted/messages')[0], 200)             # another model service is still read
        self.assertEqual(values(self.one())['gen_ai.usage.output_tokens'], 3)

    def test_a_response_body_that_is_not_json_is_relayed_whole_and_the_span_has_the_unread_attribute(self):
        status, text = self.ask('/anthropic/v1/garbled/messages')
        self.assertEqual((status, text), (200, b'{"id": "msg_1", <not json>'))
        s = self.one(); a = values(s)
        self.assertEqual((s['name'], a['nobby.usage.unread'], a['gen_ai.response.id'], s['status']), ('chat', True, 'msg_1', {}))
        self.assertNotIn('gen_ai.usage.input_tokens', a)

    def test_the_response_to_a_path_that_is_no_model_call_and_a_response_of_400_or_above_are_not_read(self):
        self.assertEqual(self.ask('/anthropic/v1/counted/other')[0], 200)
        a = values(self.one()); self.assertNotIn('gen_ai.usage.input_tokens', a); self.assertNotIn('gen_ai.response.id', a)
        self.assertIsNone(self.proxy.reader(self.proxy.services['anthropic'], '/v1/messages', 400, 'application/json'))
        self.assertIsNone(self.proxy.reader(self.proxy.services['anthropic'], '/v1/messages', 200, 'text/html'))
        self.assertIsNotNone(self.proxy.reader(self.proxy.services['anthropic'], '/v1/messages?beta=true', 200, 'application/json'))

    def test_with_no_sender_a_request_is_served_and_the_unit_is_not_read(self):
        self.proxy.spans = None
        self.assertEqual(self.ask('/anthropic/v1/messages')[0], 200); self.assertEqual(self.reads, 0)


class UsageOffSetting(unittest.TestCase):
    def conf(self, more):
        os.makedirs(ETC, exist_ok=True)
        with open(os.path.join(ETC, 'key-proxy.conf'), 'w') as f: f.write('[key-proxy]\nport = 9400\nservices = anthropic openai\n' + more)
        self.addCleanup(lambda: os.path.exists(os.path.join(ETC, 'key-proxy.conf')) and os.remove(os.path.join(ETC, 'key-proxy.conf')))
        return key_proxy.settings()

    def test_usage_off_names_model_services_of_services_and_is_kept_for_nobby_keys_add(self):
        self.assertEqual(self.conf('')['usage_off'], [])
        s = self.conf('usage_off = openai anthropic\nrequests = 4\n')
        self.assertEqual((s['usage_off'], s['given']), (['openai', 'anthropic'], {'requests': '4', 'usage_off': 'openai anthropic'}))

    def test_usage_off_with_a_name_that_is_not_in_services_is_refused(self):
        with self.assertRaises(key_proxy.config.ConfigError) as e: self.conf('usage_off = openai deepseek\n')
        self.assertIn('"deepseek" is not one of them', str(e.exception))

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
