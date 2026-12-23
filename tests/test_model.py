#!/usr/bin/env python3
"""Tests of model access (docs/model-access.md): the service files, the two request apis,
model.ask, the commands nobby model and nobby-agent ask, and what `sandbox --model` gives an agent's command.

The model services are mocks started here on 127.0.0.1, and the configuration root is a
directory made here. Nothing leaves this machine, and nothing here shows that a real service takes
these requests. The last group runs the real sandbox, with bwrap; where bwrap cannot run it is
skipped and nothing about the sandbox is proven. Run: python3 tests/test_model.py
"""
import http.server, io, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
ETC = tempfile.mkdtemp(prefix='nobby-model-test-')
os.environ['NOBBY_AGENTS_ETC'] = ETC
os.environ['NOBBY_HARNESS_MODELS'] = os.path.join(REPO, 'examples', 'models')
for v in ('NOBBY_MODEL', 'NOBBY_AGENT', 'CREDENTIALS_DIRECTORY'): os.environ.pop(v, None)
sys.path.insert(0, REPO)
from nobby_harness import apis, model, model_cli, otel

COMMAND = os.path.join(REPO, 'bin', 'nobby-agent')
SANDBOX = os.path.join(REPO, 'libexec', 'sandbox')

def bwrap_runs():
    try: return subprocess.run(['/usr/bin/bwrap', '--ro-bind', '/', '/', 'true'], capture_output=True, timeout=30).returncode == 0
    except OSError: return False
KEY = 'sk-test-0123456789'
OPENAI = {'id': 'chatcmpl-9', 'model': 'served-name', 'choices': [{'message': {'role': 'assistant', 'content': 'four'}, 'finish_reason': 'stop'}],
          'usage': {'prompt_tokens': 11, 'completion_tokens': 2}}
ANTHROPIC = {'id': 'msg_019', 'model': 'served-name', 'content': [{'type': 'text', 'text': 'four'}], 'stop_reason': 'end_turn',
             'usage': {'input_tokens': 9, 'output_tokens': 3}}

class StandIn:
    """A model service on 127.0.0.1 that records what it is sent and responds as configured."""
    def __init__(self, reply=None, status=200, raw=None, wait=0, location=None, offers=None, accepts=None):
        # offers: the models a GET lists. accepts: the only key that is not answered 401.
        seen = self.seen = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self):
                n = int(self.headers.get('Content-Length') or 0)
                seen.append({'method': self.command, 'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()},
                             'body': json.loads(self.rfile.read(n)) if n else None})
                time.sleep(wait)
                body, code = raw if raw is not None else json.dumps(reply if reply is not None else {}).encode(), status
                if offers is not None and self.command == 'GET': body = json.dumps({'data': [{'id': i} for i in offers]}).encode()
                if accepts is not None and self.headers.get('Authorization') != f'Bearer {accepts}': body, code = b'{}', 401
                try:
                    self.send_response(code)
                    if location: self.send_header('Location', location)
                    self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
                except OSError: pass            # the caller gave up waiting
            do_GET = do_POST = answer
            def log_message(self, *a): pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
    def close(self): self.server.shutdown(); self.server.server_close()

def attrs(span):
    out = {}
    for a in span['attributes']:
        (kind, v), = a['value'].items()
        out[a['key']] = int(v) if kind == 'intValue' else v
    return out

class Base(unittest.TestCase):
    def setUp(self):
        for d in ('models', 'private'):
            shutil.rmtree(os.path.join(ETC, d), ignore_errors=True); os.makedirs(os.path.join(ETC, d))
        self.env = {v: os.environ.pop(v, None) for v in ('NOBBY_MODEL', 'CREDENTIALS_DIRECTORY')}
        self.stand_ins, self.spans = [], []
        self.send, otel._send = otel._send, lambda spans: self.spans.extend(spans) or True
        self.write_item('model-hosted', KEY)

    def tearDown(self):
        otel._send = self.send
        for s in self.stand_ins: s.close()
        for v, value in self.env.items():
            os.environ.pop(v, None)
            if value is not None: os.environ[v] = value

    def stand_in(self, *a, **k):
        self.stand_ins.append(StandIn(*a, **k)); return self.stand_ins[-1]

    def write_item(self, name, text):
        with open(os.path.join(ETC, 'private', name), 'w') as f: f.write(text + '\n')

    def write(self, name, text):
        with open(os.path.join(ETC, 'models', name + '.conf'), 'w') as f: f.write(text)

    def openai(self, name='hosted', key='model-hosted', model='some-model', more='', **k):
        s = self.stand_in(OPENAI if 'reply' not in k and 'raw' not in k else k.pop('reply', None), **k)
        self.write(name, f'[service]\napi = openai-chat\nurl = {s.url}/v1\n' + (f'key = {key}\n' if key else '')
                   + (f'model = {model}\n' if model else '') + more)
        return s

    def anthropic(self, name='hosted', more='[request]\nmax_tokens = 4096\n'):
        s = self.stand_in(ANTHROPIC)
        self.write(name, f'[service]\napi = anthropic-messages\nurl = {s.url}\nkey = model-hosted\nmodel = some-model\n' + more)
        return s

    def fails(self, type, *a, **k):
        with self.assertRaises(model.Error) as c: model.ask(*a, **k)
        self.assertEqual(c.exception.type, type)
        self.assertNotIn(KEY, str(c.exception))
        return str(c.exception)

class Ask(Base):
    def test_openai_chat_sends_instructions_and_text_with_the_key_as_a_bearer_token_and_returns_the_text(self):
        s = self.openai()
        self.assertEqual(model.ask('Add these.', input='2 and 2'), 'four')
        r, = s.seen
        self.assertEqual((r['method'], r['path'], r['headers']['authorization']), ('POST', '/v1/chat/completions', f'Bearer {KEY}'))
        self.assertEqual(r['body'], {'model': 'some-model', 'messages': [{'role': 'system', 'content': 'Add these.'},
                                                                           {'role': 'user', 'content': '2 and 2'}]})

    def test_anthropic_messages_sends_the_key_its_version_and_max_tokens_from_the_file_and_returns_the_text(self):
        s = self.anthropic()
        self.assertEqual(model.ask('Add these.', input=b'2 and 2'), 'four')
        r, = s.seen
        self.assertEqual((r['path'], r['headers']['authorization'], r['headers']['anthropic-version']), ('/v1/messages', f'Bearer {KEY}', '2026-10-21'))
        self.assertNotIn('x-api-key', r['headers'])
        self.assertEqual(r['body'], {'model': 'some-model', 'max_tokens': 4096, 'system': 'Add these.',
                                     'messages': [{'role': 'user', 'content': '2 and 2'}]})

    def test_without_input_the_first_argument_is_the_whole_question(self):
        a, b = self.openai('one'), self.anthropic('two')
        model.ask('hello', service='one'); model.ask('hello', service='two')
        self.assertEqual(a.seen[0]['body']['messages'], [{'role': 'user', 'content': 'hello'}])
        self.assertEqual(b.seen[0]['body']['messages'], [{'role': 'user', 'content': 'hello'}])
        self.assertNotIn('system', b.seen[0]['body'])

    def test_what_the_file_has_under_request_goes_in_every_request_as_written(self):
        s = self.openai(more='[request]\ntemperature = 0.2\nmax_completion_tokens = 900\nstream = false\nreasoning_effort = low\n')
        model.ask('hello')
        body = s.seen[0]['body']
        self.assertEqual((body['temperature'], body['max_completion_tokens'], body['stream'], body['reasoning_effort']), (0.2, 900, False, 'low'))

    def test_what_the_file_has_under_headers_replaces_the_apis_own_and_may_carry_the_key(self):
        s = self.anthropic(more='[request]\nmax_tokens = 9\n[headers]\nAnthropic-Version = 2023-06-01\nx-api-key = {key}\n'.lower())
        model.ask('hello')
        h = s.seen[0]['headers']
        self.assertEqual((h['anthropic-version'], h['x-api-key'], h['content-type']), ('2023-06-01', KEY, 'application/json'))

    def test_a_call_that_names_a_model_asks_that_one_and_no_file_has_to_know_it(self):
        s = self.openai()
        model.ask('hello', model='released-today')
        self.assertEqual(s.seen[0]['body']['model'], 'released-today')

    def test_with_no_model_named_anywhere_nothing_is_sent(self):
        s = self.openai(model=None)
        self.assertIn('has no "model" line', self.fails('no_model', 'hello'))
        self.assertEqual(s.seen, [])

    def test_a_service_without_a_key_is_sent_no_key(self):
        s = self.openai(key=None)
        model.ask('hello')
        self.assertNotIn('authorization', s.seen[0]['headers'])

class WhichService(Base):
    def test_the_only_service_there_is_needs_no_naming(self):
        self.openai('local', key=None)
        self.assertEqual(model.ask('hello'), 'four')

    def test_with_several_the_call_names_one_or_the_unit_does(self):
        a, b = self.openai('local', key=None), self.openai('hosted')
        self.assertIn('there are 2: hosted, local', self.fails('no_service', 'hello'))
        model.ask('hello', service='local')
        os.environ['NOBBY_MODEL'] = 'hosted'
        model.ask('hello')
        self.assertEqual((len(a.seen), len(b.seen)), (1, 1))

    def test_a_name_that_is_not_a_service_is_answered_with_the_ones_there_are(self):
        self.openai('local', key=None); self.openai('hosted')
        self.assertIn('There are: hosted, local.', self.fails('no_service', 'hello', service='hostd'))
        self.fails('no_service', 'hello', service='../private/model-hosted')

    def test_with_no_service_at_all_the_message_says_where_one_goes(self):
        self.assertIn(os.path.join(ETC, 'models'), self.fails('no_service', 'hello'))

class TheKey(Base):
    def test_a_key_that_cannot_be_read_stops_the_call_and_says_which_line_the_unit_needs(self):
        s = self.openai(key='model-other')
        m = self.fails('no_key', 'hello')
        self.assertIn(f'LoadCredential=model-other:{ETC}/private/model-other', m)
        self.assertEqual(s.seen, [])

    def test_in_a_units_run_the_key_is_the_one_the_unit_granted(self):
        s = self.openai()
        d = tempfile.mkdtemp(dir=ETC)
        with open(os.path.join(d, 'model-hosted'), 'w') as f: f.write('granted-key\n')
        os.environ['CREDENTIALS_DIRECTORY'] = d
        model.ask('hello')
        self.assertEqual(s.seen[0]['headers']['authorization'], 'Bearer granted-key')

    def test_in_a_units_run_a_key_the_unit_did_not_grant_is_not_taken_from_the_store(self):
        s = self.openai()
        os.environ['CREDENTIALS_DIRECTORY'] = tempfile.mkdtemp(dir=ETC)
        self.assertIn('LoadCredential=model-hosted:', self.fails('no_key', 'hello'))
        self.assertEqual(s.seen, [])

    def test_an_empty_key_is_reported_to_be_empty(self):
        self.openai(); self.write_item('model-hosted', '')
        self.assertIn('is empty', self.fails('no_key', 'hello'))

class Failures(Base):
    def test_a_refused_key_names_the_secret_and_never_shows_the_key(self):
        self.openai(reply={'error': {'message': f'Incorrect API key provided: {KEY}'}}, status=401)
        self.assertIn('Check the secret "model-hosted"', self.fails('refused', 'hello'))

    def test_a_refusal_from_a_service_with_no_key_says_the_file_names_none(self):
        self.openai(key=None, reply={}, status=401)
        self.assertIn('names none', self.fails('refused', 'hello'))

    def test_another_error_carries_the_services_own_words_cut_and_without_the_key(self):
        self.openai(reply={'error': {'message': f'max_tokens is too large for {KEY} ' + 'x' * 900}}, status=400)
        m = self.fails('http_400', 'hello')
        self.assertIn('The service returned: max_tokens is too large for ***', m)
        self.assertLess(len(m), 500)

    def test_a_key_at_the_length_limit_of_the_services_error_message_is_removed_whole_and_no_part_of_it_is_shown(self):
        for before in range(model.DETAIL - len(KEY), model.DETAIL + 1):      # every position at which the truncation divides the key
            self.openai(reply={'error': {'message': 'x' * before + KEY + ' is not valid'}}, status=400)
            m = self.fails('http_400', 'hello')
            self.assertNotIn(KEY[:4], m, before)
            self.assertLessEqual(len(m.split('The service returned: ')[1]), model.DETAIL)

    def test_an_address_nothing_listens_on_is_no_answer(self):
        s = self.openai(); s.close(); self.stand_ins.remove(s)
        self.assertIn('Is it running', self.fails('no_answer', 'hello'))

    def test_a_service_that_takes_too_long_is_a_timeout(self):
        self.openai(wait=1.5)
        self.assertIn('within 0.3 seconds', self.fails('timeout', 'hello', timeout=0.3))

    def test_a_redirect_is_not_followed_so_the_key_goes_nowhere_the_file_does_not_name(self):
        other = self.stand_in(OPENAI)
        self.openai(reply={}, status=302, location=other.url + '/v1/chat/completions')
        self.fails('redirect', 'hello')
        self.assertEqual(other.seen, [])

    def test_a_reply_that_is_not_json_or_not_the_apis_shape_is_a_bad_reply(self):
        self.openai(raw=b'<html>welcome</html>')
        self.assertIn('not JSON', self.fails('bad_reply', 'hello'))
        self.openai(reply={'content': [{'type': 'text', 'text': 'four'}]})
        self.assertIn('cannot parse', self.fails('bad_reply', 'hello'))
        self.openai(reply={'choices': [{'message': {'content': None, 'tool_calls': []}}]})
        self.fails('bad_reply', 'hello')

    def test_a_response_longer_than_the_limit_is_a_bad_reply_and_is_not_read_to_its_end(self):
        import socket
        old, model.LIMIT = model.LIMIT, 1 << 20; self.addCleanup(setattr, model, 'LIMIT', old)
        listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(1); self.addCleanup(listener.close)
        sent = []
        def respond():                          # a response with no Content-Length, 64 MiB unless the caller closes the connection first
            c, _ = listener.accept(); c.settimeout(10); n = 0
            try:
                c.recv(65536); c.sendall(b'HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"')
                while n < 64 << 20: c.sendall(b'x' * 65536); n += 65536
            except OSError: pass
            c.close(); sent.append(n)
        t = threading.Thread(target=respond, daemon=True); t.start()
        self.write('hosted', f'[service]\napi = openai-chat\nurl = http://127.0.0.1:{listener.getsockname()[1]}/v1\nkey = model-hosted\nmodel = some-model\n')
        self.assertIn('longer than 1 MiB', self.fails('bad_reply', 'hello'))
        t.join(20)
        self.assertLess(sent[0], 32 << 20)      # the rest was not read: the connection was closed before the 64 MiB were sent

    def test_a_response_of_exactly_the_limit_is_read_and_one_byte_more_is_a_bad_reply(self):
        old = model.LIMIT; self.addCleanup(setattr, model, 'LIMIT', old)
        self.openai()
        model.LIMIT = len(json.dumps(OPENAI).encode()); self.assertEqual(model.ask('hello'), 'four')
        model.LIMIT -= 1; self.fails('bad_reply', 'hello')

class Settings(Base):
    def wrong(self, text, *words):
        self.write('hosted', text)
        m = self.fails('bad_settings', 'hello')
        for w in words: self.assertIn(w, m)

    def test_a_file_is_held_to_what_a_service_file_may_say(self):
        ok = '[service]\napi = openai-chat\nurl = http://127.0.0.1:9/v1\n'
        self.wrong(ok + '[models]\na = b\n', '[models] is not a section here')
        self.wrong(ok + 'models = a b\n', '"models" is not a setting here')
        self.wrong('[service]\napi = openai-chat\n', '"url" is required')
        self.wrong('[service]\napi = openai-chat\nurl = file:///etc/passwd\n', 'must begin with http:// or https://')
        self.wrong(ok + f'key = {KEY}/x\n', 'the name of a secret, not the key itself')

    def test_an_api_there_is_no_file_for_is_answered_with_the_apis_there_are(self):
        self.wrong('[service]\napi = other-api\nurl = http://127.0.0.1:9\n', 'no API "other-api"', 'anthropic-messages, openai-chat')
        self.wrong('[service]\napi = ../config\nurl = http://127.0.0.1:9\n', 'no API')

    def test_anthropic_messages_without_max_tokens_is_refused_before_anything_is_sent(self):
        s = self.anthropic(more='')
        self.assertIn('Add it under [request]', self.fails('bad_settings', 'hello'))
        self.assertEqual(s.seen, [])

    def test_form_the_name_of_the_setting_before_0_8_3_is_still_accepted(self):
        self.write('hosted', '[service]\nform = openai-chat\nurl = http://127.0.0.1:9/v1\n')
        self.assertEqual(model.service('hosted')['api'], 'openai-chat')

    def test_a_new_api_is_a_new_file_and_no_other_change(self):
        d = tempfile.mkdtemp(dir=ETC)
        with open(os.path.join(d, 'echo_back.py'), 'w') as f:
            f.write("ENV = {}\nREQUIRED = ()\ndef headers(key): return {'X-Key': key}\n"
                    "def ask(url, model, instructions, text, request): return url + '/echo', {'say': instructions}\n"
                    "def answer(reply): return reply['said'], {}\ndef check(url): return url\n")
        apis.__path__.append(d)
        try:
            s = self.stand_in({'said': 'hello back'})
            self.write('hosted', f'[service]\napi = echo-back\nurl = {s.url}\nkey = model-hosted\nmodel = m\n')
            self.assertIn('echo-back', model.api_names())
            self.assertEqual(model.ask('hello'), 'hello back')
            self.assertEqual((s.seen[0]['path'], s.seen[0]['headers']['x-key']), ('/echo', KEY))
        finally: apis.__path__.remove(d)

class Telemetry(Base):
    def test_each_call_is_one_record_with_the_service_the_api_the_model_and_the_tokens(self):
        self.openai()
        with otel.step('triage') as step: model.ask('hello')
        span = self.spans[0]; a = attrs(span)
        self.assertEqual(span['name'], 'chat some-model'); self.assertEqual(span['parentSpanId'], step.id)
        self.assertEqual((a['service'], a['api'], a['model'], a['gen_ai.response.model'], a['input_tokens'], a['output_tokens'], a['ok']),
                         ('hosted', 'openai-chat', 'some-model', 'served-name', 11, 2, True))
        self.assertEqual(a['gen_ai.response.id'], 'chatcmpl-9')

    def test_the_span_has_the_id_the_model_service_gave_its_response_and_none_when_it_is_no_such_text(self):
        self.anthropic(); model.ask('hello')
        self.assertEqual(attrs(self.spans[0])['gen_ai.response.id'], 'msg_019')
        for bad in (None, 7, '', 'a\nb', 'x' * 257, ['msg']):
            self.assertIsNone(otel._response_id(bad), bad)
        self.spans.clear(); self.openai(reply={**OPENAI, 'id': 12}); model.ask('hello')
        self.assertNotIn('gen_ai.response.id', attrs(self.spans[0]))

    def test_a_failed_call_is_recorded_with_its_type_and_never_its_message_or_the_key(self):
        self.openai(reply={'error': {'message': f'bad key {KEY} secret words'}}, status=400)
        self.fails('http_400', 'hello')
        a = attrs(self.spans[0])
        self.assertEqual((a['ok'], a['error.type'], a['service']), (False, 'http_400', 'hosted'))
        self.assertNotIn(KEY, json.dumps(self.spans)); self.assertNotIn('secret words', json.dumps(self.spans))

    def test_a_call_that_never_reached_a_service_is_recorded_too(self):
        self.fails('no_service', 'hello', service='nowhere')
        self.assertEqual(attrs(self.spans[0])['error.type'], 'no_service')

class TheCommand(Base):
    def run_main(self, *argv, stdin=''):
        out, err = io.StringIO(), io.StringIO()
        return model_cli.main(list(argv), out=out, err=err, stdin=io.StringIO(stdin)), out.getvalue(), err.getvalue()

    def test_list_shows_each_service_and_whether_it_answers_without_asking_a_model(self):
        a = self.openai('local', key=None, model='local-model')
        self.openai('refuses', reply={}, status=401)
        gone = self.openai('gone'); gone.close(); self.stand_ins.remove(gone)
        self.write('broken', '[service]\napi = openai-chat\n')
        self.openai('nokey', key='model-none')
        status, out, err = self.run_main('list')
        lines = {l.split()[0]: l for l in out.splitlines()}
        self.assertEqual(status, 1)
        self.assertRegex(lines['local'], rf'^local +{a.url}/v1 +openai-chat +responds +local-model$')
        self.assertIn('refused the key', lines['refuses']); self.assertIn('no response', lines['gone'])
        self.assertIn('key not readable', lines['nokey']); self.assertIn('wrong settings', lines['broken'])
        self.assertEqual([(r['method'], r['path']) for r in a.seen], [('GET', '/v1/models')])
        self.assertNotIn(KEY, out + err)

    def test_list_is_0_when_every_service_answers_and_no_check_sends_nothing(self):
        a = self.openai('local', key=None)
        self.assertEqual(self.run_main('list')[0], 0)
        status, out, _ = self.run_main('list', '--no-check')
        self.assertEqual((status, len(a.seen)), (0, 1)); self.assertIn('not checked', out)

    def test_list_with_no_services_says_where_one_goes(self):
        status, out, _ = self.run_main('list')
        self.assertEqual(status, 0); self.assertIn(os.path.join(ETC, 'models'), out)

    def test_ask_prints_the_answer_and_takes_standard_input_as_the_text(self):
        s = self.openai()
        self.assertEqual(self.run_main('ask', 'hosted', 'hello'), (0, 'four\n', ''))
        self.assertEqual(self.run_main('ask', '--model', 'other', '--input', '-', 'Sum.', stdin='2 and 2')[:2], (0, 'four\n'))
        self.assertEqual(s.seen[1]['body'], {'model': 'other', 'messages': [{'role': 'system', 'content': 'Sum.'},
                                                                              {'role': 'user', 'content': '2 and 2'}]})

    def test_a_failure_is_one_line_on_standard_error_and_status_1_and_a_wrong_command_line_is_2(self):
        status, out, err = self.run_main('ask', 'nowhere', 'hello')
        self.assertEqual((status, out), (1, '')); self.assertIn('nobby model: No model service named "nowhere"', err)
        for argv in ([], ['ask'], ['ask', 'a', 'b', 'c'], ['ask', '--stream', 'x'], ['list', 'x'], ['add', 'x'], ['remove'],
                     ['ask', '--input'], ['ask', '--model=', 'x'], ['ask', '--input', 'a', '--input', 'b', 'x']):
            self.assertEqual(self.run_main(*argv)[0], 2, argv)

    def test_ask_takes_its_text_from_a_file_and_says_so_when_the_file_cannot_be_read(self):
        s = self.openai()
        path = os.path.join(ETC, 'mail.txt')
        with open(path, 'w') as f: f.write('2 and 2')
        self.assertEqual(self.run_main('ask', f'--input={path}', 'Sum.')[:2], (0, 'four\n'))
        self.assertEqual(s.seen[0]['body']['messages'][1], {'role': 'user', 'content': '2 and 2'})
        status, out, err = self.run_main('ask', '--input', path + '.none', 'Sum.')
        self.assertEqual((status, out, len(s.seen)), (1, '', 1)); self.assertIn('cannot be read', err)

    def test_standard_input_is_read_only_when_asked_for_so_a_caller_that_leaves_it_open_does_not_hang_it(self):
        s = self.openai()
        class Open:
            def read(self): raise AssertionError('standard input was read')
            def isatty(self): return False
        out = io.StringIO()
        self.assertEqual(model_cli.main(['ask', 'hello'], out=out, err=io.StringIO(), stdin=Open()), 0)
        self.assertEqual(s.seen[0]['body']['messages'], [{'role': 'user', 'content': 'hello'}])

    @unittest.skipUnless(os.path.exists('/usr/bin/python3'), 'the command runs /usr/bin/python3')
    def test_the_command_itself_as_a_shell_script_runs_it(self):
        s = self.openai()
        env = dict(os.environ, PYTHONPATH=REPO, NOBBY_AGENTS_ETC=ETC, NOBBY_OTEL='off')
        r = subprocess.run([COMMAND, 'ask', '--input', '-', 'Sum.'], input='2 and 2', env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'four\n', ''))
        self.assertEqual(s.seen[0]['body']['messages'][1], {'role': 'user', 'content': '2 and 2'})

class Setup(Base):
    """nobby model add, with the answers a person would type and a mock for the service."""
    def setUp(self):
        super().setUp()
        self.ports, model_cli.LOCAL_PORTS = model_cli.LOCAL_PORTS, ()       # no test looks at this machine's own ports
        self.addCleanup(setattr, model_cli, 'LOCAL_PORTS', self.ports)

    def setup(self, *answers):
        out, err = io.StringIO(), io.StringIO()
        status = model_cli.main(['add'], out=out, err=err, stdin=io.StringIO(''.join(a + '\n' for a in answers)))
        return status, out.getvalue(), err.getvalue()

    def choice(self, word):
        """The number setup assigns to the choice whose line contains `word`."""
        _, out, _ = self.setup()
        return next(l.split()[0] for l in out.splitlines() if word in l)

    def read(self, *p):
        with open(os.path.join(ETC, *p)) as f: return f.read()

    def test_a_server_found_on_this_machine_is_offered_first_and_pressing_enter_sets_it_up(self):
        s = self.stand_in(OPENAI, offers=['small', 'large'])
        model_cli.LOCAL_PORTS = (s.server.server_address[1],)
        status, out, err = self.setup('', '', '', '2', '')
        self.assertEqual((status, err), (0, ''))
        self.assertIn(f'  1  the model server found on this machine at {s.url}/v1', out)
        self.assertNotIn('Key', out)
        text = self.read('models', 'local.conf')
        self.assertIn(f'api = openai-chat\nurl = {s.url}/v1\nmodel = large\n', text); self.assertNotIn('key =', text)
        self.assertIn('It answered: four', out)
        self.assertIn('sandbox --model local ... -- COMMAND', out); self.assertNotIn('LoadCredential', out)
        self.assertEqual(s.seen[-1]['body']['model'], 'large')
        self.assertEqual(model_cli.main(['list'], out=io.StringIO(), err=io.StringIO()), 0)

    def test_a_model_id_with_a_newline_or_another_character_that_is_not_printable_is_not_offered_and_never_written(self):
        # The server found on this machine may be an agent's: agents share the machine's network. Its id was written as
        # `model = ID`, so a newline in it added lines to the service's file, a section [env] among them, whose variables
        # libexec/sandbox exports before bubblewrap (an outside review of f2be888).
        bad = 'large\n[env]\nld_preload = /var/lib/nobby-agents/x/lib.so'
        s = self.stand_in(OPENAI, offers=[bad, 'small', 'esc\x1b[2Aape', 'right\u202eleft'])
        model_cli.LOCAL_PORTS = (s.server.server_address[1],)
        status, out, err = self.setup('', '', '', '1', '')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('The service offers 1 models:', out); self.assertNotIn('ld_preload', out); self.assertNotIn('\x1b', out)
        text = self.read('models', 'local.conf')
        self.assertIn('model = small\n', text); self.assertNotIn('[env]', text)
        os.unlink(os.path.join(ETC, 'models', 'local.conf'))
        status, out, err = self.setup('', '', '', 'typed\x1b[2Kid', '')           # an id typed by hand with such a character
        self.assertEqual(status, 1); self.assertIn('a character that is not printable', out + err)
        self.assertFalse(os.path.exists(os.path.join(ETC, 'models', 'local.conf')))

    def test_a_template_with_a_key_stores_the_key_as_a_secret_only_root_reads_and_never_shows_it(self):
        s = self.stand_in(OPENAI, offers=['a', 'b'], accepts='typed-key')
        status, out, err = self.setup(self.choice('openai:'), 'hosted', s.url + '/v1', 'typed-key', 'b', 'y')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.read('private', 'model-hosted'), 'typed-key\n')
        self.assertEqual(os.stat(os.path.join(ETC, 'private', 'model-hosted')).st_mode & 0o777, 0o600)
        text = self.read('models', 'hosted.conf')
        self.assertIn('key = model-hosted\nmodel = b\n', text); self.assertNotIn('typed-key', text + out)
        self.assertIn(f'LoadCredential=model-hosted:{ETC}/private/model-hosted', out)
        self.assertEqual(s.seen[-1]['headers']['authorization'], 'Bearer typed-key')

    def test_a_key_the_service_refuses_is_asked_for_again_before_anything_is_written(self):
        s = self.stand_in(OPENAI, offers=['a'], accepts='right-key')
        status, out, _ = self.setup(self.choice('openai:'), 'hosted', s.url + '/v1', 'wrong-key', 'right-key', '1', 'n')
        self.assertEqual(status, 0); self.assertIn('The service refused that key.', out)
        self.assertEqual(self.read('private', 'model-hosted'), 'right-key\n')

    def test_the_anthropic_template_asks_for_what_its_api_cannot_do_without(self):
        s = self.stand_in(ANTHROPIC, offers=['m'])
        status, out, _ = self.setup(self.choice('anthropic:'), '', s.url, 'k', '1', '4096', '')
        self.assertEqual(status, 0, out)
        self.assertIn('[request]\nmax_tokens = 4096\n', self.read('models', 'anthropic.conf'))
        self.assertEqual((s.seen[-1]['path'], s.seen[-1]['body']['max_tokens']), ('/v1/messages', 4096))

    def test_another_address_asks_its_api_and_takes_no_key_for_a_service_that_has_none(self):
        s = self.stand_in(OPENAI, offers=[])
        status, out, _ = self.setup(self.choice('another address'), 'mine', '', s.url + '/v1', '', 'typed-id', 'n')
        self.assertEqual(status, 0, out)
        self.assertIn(f'api = openai-chat\nurl = {s.url}/v1\nmodel = typed-id\n', self.read('models', 'mine.conf'))
        self.assertFalse(os.path.exists(os.path.join(ETC, 'private', 'model-mine')))

    def test_a_request_that_is_declined_is_not_sent(self):
        s = self.stand_in(OPENAI, offers=['a'])
        self.setup(self.choice('another address'), 'mine', '', s.url + '/v1', '', '1', 'n')
        self.assertEqual([r['method'] for r in s.seen], ['GET'])

    def test_a_service_there_is_already_is_replaced_only_on_a_yes(self):
        s = self.stand_in(OPENAI, offers=['a'])
        self.write('mine', '[service]\napi = openai-chat\nurl = http://127.0.0.1:9/v1\n')
        status, out, _ = self.setup(self.choice('another address'), 'mine', '', 'other', '', s.url + '/v1', '', '1', 'n')
        self.assertEqual(status, 0, out)
        self.assertIn('127.0.0.1:9', self.read('models', 'mine.conf')); self.assertIn(s.url, self.read('models', 'other.conf'))

    def test_ending_it_before_the_questions_are_answered_writes_nothing(self):
        s = self.stand_in(OPENAI, offers=['a'], accepts='k')
        status, out, err = self.setup(self.choice('openai:'), 'hosted', s.url + '/v1')
        self.assertEqual(status, 1); self.assertIn('stopped', err)
        self.assertEqual((os.listdir(os.path.join(ETC, 'models')), os.listdir(os.path.join(ETC, 'private'))), ([], ['model-hosted']))
        self.assertEqual(self.read('private', 'model-hosted'), KEY + '\n')     # the one the test created, untouched

    def test_a_service_that_gives_no_answer_is_set_up_only_on_a_yes(self):
        gone = self.stand_in(); gone.close(); self.stand_ins.remove(gone)
        status, out, err = self.setup(self.choice('another address'), 'mine', '', gone.url + '/v1', '', '')
        self.assertEqual(status, 1); self.assertIn('gave no response', out); self.assertEqual(os.listdir(os.path.join(ETC, 'models')), [])

    def test_a_request_that_fails_leaves_the_service_set_up_and_says_how_to_try_again(self):
        s = self.stand_in({'error': {'message': 'no such model'}}, status=404, offers=['a'])
        status, out, _ = self.setup(self.choice('another address'), 'mine', '', s.url + '/v1', '', '1', 'y')
        self.assertEqual(status, 1); self.assertIn('The request failed', out); self.assertIn('nobby model ask mine "hello"', out)
        self.assertTrue(os.path.exists(os.path.join(ETC, 'models', 'mine.conf')))

    @unittest.skipIf(os.getuid() == 0, 'root can write anywhere, so being refused cannot be shown')
    def test_without_leave_to_write_it_says_to_run_as_root_and_asks_nothing(self):
        os.chmod(os.path.join(ETC, 'private'), 0o500)
        try: status, out, err = self.setup()
        finally: os.chmod(os.path.join(ETC, 'private'), 0o700)
        self.assertEqual((status, out), (1, '')); self.assertIn('Run it as root', err)

class WhatTheSandboxGives(Base):
    """model.environment: the variables `sandbox --model` sets, computed here with no sandbox."""
    def files(self):
        d = tempfile.mkdtemp(dir=ETC)
        with open(os.path.join(d, 'model-hosted'), 'w') as f: f.write(KEY + '\n')
        os.environ['CREDENTIALS_DIRECTORY'] = d
        self.write('local', '[service]\napi = openai-chat\nurl = http://127.0.0.1:8080/v1\nmodel = small\n')
        self.write('hosted', '[service]\napi = openai-chat\nurl = https://api.example.com/v1\nkey = model-hosted\nmodel = large\n')
        self.write('other.one', '[service]\napi = anthropic-messages\nurl = https://other.example.com\nkey = model-hosted\n[request]\nmax_tokens = 9\n')

    def test_every_service_gets_variables_under_its_own_name_and_a_key_only_when_it_has_one(self):
        self.files()
        e, files = model.environment(['local', 'hosted', 'other.one'], {})
        self.assertEqual((e['NOBBY_MODEL_LOCAL_URL'], e['NOBBY_MODEL_LOCAL_API'], e['NOBBY_MODEL_LOCAL_MODEL']),
                         ('http://127.0.0.1:8080/v1', 'openai-chat', 'small'))
        self.assertNotIn('NOBBY_MODEL_LOCAL_KEY', e)
        self.assertEqual((e['NOBBY_MODEL_HOSTED_KEY'], e['NOBBY_MODEL_OTHER_ONE_URL']), (KEY, 'https://other.example.com'))
        self.assertNotIn('NOBBY_MODEL_OTHER_ONE_MODEL', e)
        self.assertEqual(files, [os.path.join(ETC, 'models', n + '.conf') for n in ('local', 'hosted', 'other.one')])

    def test_the_first_service_of_each_api_gets_the_variables_that_apis_clients_read(self):
        self.files()
        e, _ = model.environment(['hosted', 'local', 'other.one'], {})
        self.assertEqual((e['OPENAI_BASE_URL'], e['OPENAI_API_KEY']), ('https://api.example.com/v1', KEY))
        self.assertEqual((e['ANTHROPIC_BASE_URL'], e['ANTHROPIC_API_KEY'], e['NOBBY_MODEL']), ('https://other.example.com', KEY, 'hosted'))

    def test_a_service_without_a_key_gives_the_word_none_because_a_client_will_not_start_without_one(self):
        self.files()
        e, _ = model.environment(['local'], {})
        self.assertEqual((e['OPENAI_BASE_URL'], e['OPENAI_API_KEY']), ('http://127.0.0.1:8080/v1', 'none'))

    def test_a_variable_the_unit_already_set_is_left_as_the_unit_set_it(self):
        self.files()
        e, _ = model.environment(['hosted'], {'OPENAI_BASE_URL': 'http://set-by-the-unit', 'NOBBY_MODEL': 'local'})
        self.assertNotIn('OPENAI_BASE_URL', e); self.assertNotIn('NOBBY_MODEL', e)
        self.assertEqual(e['OPENAI_API_KEY'], KEY)

    def test_what_the_file_has_under_env_is_set_in_upper_case_with_the_services_own_values_filled_in(self):
        self.files()
        self.write('hosted', '[service]\napi = anthropic-messages\nurl = https://api.example.com\nkey = model-hosted\nmodel = large\n'
                             '[request]\nmax_tokens = 9\n[env]\nanthropic_base_url = {url}/v1\nanthropic_auth_token = {key}\nmy-model = {model}\n')
        e, _ = model.environment(['hosted'], {})
        self.assertEqual((e['ANTHROPIC_BASE_URL'], e['ANTHROPIC_AUTH_TOKEN'], e['MY_MODEL']), ('https://api.example.com/v1', KEY, 'large'))

    def test_a_key_is_only_ever_the_one_the_unit_granted_never_one_the_sandbox_could_read_from_the_store(self):
        self.files(); os.environ.pop('CREDENTIALS_DIRECTORY')
        with self.assertRaises(model.Error) as c: model.environment(['hosted'], {})
        self.assertEqual(c.exception.type, 'no_key')

    def test_a_wrong_file_a_missing_key_or_a_name_no_variable_can_have_gives_nothing(self):
        self.files()
        self.write('nokey', '[service]\napi = openai-chat\nurl = http://127.0.0.1:9\nkey = model-none\n')
        self.write('badenv', '[service]\napi = openai-chat\nurl = http://127.0.0.1:9\n[env]\n9lives = x\n')
        for names, type in ((['local', 'nowhere'], 'no_service'), (['nokey'], 'no_key'), (['badenv'], 'bad_settings'), (['local', 'local'], 'bad_settings')):
            with self.assertRaises(model.Error) as c: model.environment(names, {})
            self.assertEqual(c.exception.type, type, names)

    def test_for_the_sandbox_they_go_out_ended_by_zero_bytes_and_a_failure_is_a_line_and_status_3(self):
        self.files()
        out, err = io.BytesIO(), io.StringIO()
        self.assertEqual(model.for_sandbox(['local'], out, err), 0)
        pieces = out.getvalue().split(b'\0')
        self.assertIn(b'ENOBBY_MODEL_LOCAL_URL=http://127.0.0.1:8080/v1', pieces)
        self.assertIn(('F' + os.path.join(ETC, 'models', 'local.conf')).encode(), pieces)
        out = io.BytesIO()
        self.assertEqual(model.for_sandbox(['nowhere'], out, err), 3)
        self.assertEqual(out.getvalue(), b''); self.assertIn('sandbox: --model: No model service named "nowhere"', err.getvalue())

class BeforeTheSandbox(Base):
    """What libexec/sandbox runs outside the sandbox. It needs no bwrap."""
    def test_python_started_before_the_sandbox_does_not_read_the_user_site_directory_of_the_agents_home(self):
        # An agent's HOME is its state directory, which it may write. Python reads every .pth file of
        # HOME/.local/lib/pythonX.Y/site-packages when it starts, and runs a line of one that begins with
        # "import". --model starts Python outside the sandbox, so a file the agent left there in one run
        # was run outside the sandbox in the next (the security review of 0.8.6).
        home = tempfile.mkdtemp(prefix='nobby-model-home-'); self.addCleanup(shutil.rmtree, home, True)
        site = os.path.join(home, '.local', 'lib', f'python{sys.version_info[0]}.{sys.version_info[1]}', 'site-packages'); os.makedirs(site)
        mark = os.path.join(home, 'ran')
        with open(os.path.join(site, 'left.pth'), 'w') as f: f.write(f'import os; open({mark!r}, "a").close()\n')
        was = os.environ.get('HOME'); os.environ['HOME'] = home
        self.addCleanup(lambda: os.environ.pop('HOME', None) if was is None else os.environ.__setitem__('HOME', was))
        probe = subprocess.run(['/usr/bin/python3', '-P', '-c', 'pass'], env=dict(os.environ)); self.assertEqual(probe.returncode, 0)
        self.assertTrue(os.path.exists(mark), 'this Python does not read the user site directory: the test proves nothing here'); os.unlink(mark)
        env = dict(os.environ, PYTHONPATH=REPO, NOBBY_AGENTS_ETC=ETC, NOBBY_OTEL='off')
        r = subprocess.run([SANDBOX, '--model', 'nowhere', '--', '/bin/true'], env=env, capture_output=True, text=True, timeout=60)   # Python is started, and the command is refused before bwrap
        self.assertIn('No model service named "nowhere"', r.stderr); self.assertFalse(os.path.exists(mark))

    def test_every_program_of_the_harness_starts_python_without_the_user_site_directory(self):
        found = 0
        for d in ('libexec', 'bin'):
            for name in sorted(os.listdir(os.path.join(REPO, d))):
                with open(os.path.join(REPO, d, name)) as f: lines = f.read().splitlines()
                for n, line in enumerate(lines, 1):
                    if line.lstrip().startswith('#') or 'python3 -' not in line: continue
                    found += 1
                    self.assertRegex(line, r'python3 (-P -s|-I) ', f'{d}/{name}:{n}')
        self.assertGreaterEqual(found, 12)


@unittest.skipUnless(bwrap_runs() and os.path.exists('/usr/bin/python3'), 'bwrap cannot run here: nothing about sandbox --model is proven')
class InTheSandbox(Base):
    """The real sandbox, as a unit would run it: the configuration root named and so hidden, the
    key granted as a secret of the run, and --model naming the service."""
    INSIDE = ("import json, os, sys\n"
              "from nobby_harness import model\n"
              "etc = os.environ['NOBBY_AGENTS_ETC']\n"
              "seen = {d: sorted(os.listdir(os.path.join(etc, d))) if os.path.isdir(os.path.join(etc, d)) else None for d in ('models', 'private')}\n"
              "try: answer = model.ask('hello')\n"
              "except model.Error as e: answer = 'ERROR ' + e.type\n"
              "print(json.dumps({'env': {k: v for k, v in os.environ.items() if k.startswith(('NOBBY_MODEL', 'OPENAI', 'ANTHROPIC'))}, 'seen': seen, 'answer': answer}))\n")

    def sandbox(self, *options, grant=True):
        # Beside the configuration root, not in it: the sandbox hides that root and all it holds.
        granted, runtime = tempfile.mkdtemp(prefix='nobby-model-granted-'), tempfile.mkdtemp(prefix='nobby-model-runtime-')
        self.addCleanup(shutil.rmtree, granted, True); self.addCleanup(shutil.rmtree, runtime, True)
        if grant:
            with open(os.path.join(granted, 'model-hosted'), 'w') as f: f.write(KEY + '\n')
        env = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI', 'ANTHROPIC', 'NOBBY_MODEL'))}
        env.update(PYTHONPATH=REPO, NOBBY_AGENTS_ETC=ETC, CREDENTIALS_DIRECTORY=granted, NOBBY_OTEL='off',
                   XDG_RUNTIME_DIR=runtime)
        return subprocess.run([SANDBOX, '--ro', REPO, *options, '--', '/usr/bin/python3', '-P', '-c', self.INSIDE],
                              env=env, capture_output=True, text=True, timeout=120)

    def test_model_gives_the_command_the_variables_and_that_services_file_and_nothing_else_of_the_root(self):
        s = self.openai(); self.openai('another', key=None)
        r = self.sandbox('--model', 'hosted')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        got = json.loads(r.stdout)
        self.assertEqual(got['seen'], {'models': ['hosted.conf'], 'private': None})
        self.assertEqual(got['env'], {'NOBBY_MODEL': 'hosted', 'NOBBY_MODEL_HOSTED_URL': s.url + '/v1', 'NOBBY_MODEL_HOSTED_API': 'openai-chat',
                                      'NOBBY_MODEL_HOSTED_MODEL': 'some-model', 'NOBBY_MODEL_HOSTED_KEY': KEY,
                                      'OPENAI_BASE_URL': s.url + '/v1', 'OPENAI_API_KEY': KEY})

    def test_model_ask_works_inside_with_nothing_else_added_back(self):
        s = self.openai()
        r = self.sandbox('--model', 'hosted')
        self.assertEqual(json.loads(r.stdout)['answer'], 'four', r.stderr)
        self.assertEqual(s.seen[0]['headers']['authorization'], f'Bearer {KEY}')

    def test_without_model_the_agent_has_no_service_and_no_variables(self):
        self.openai()
        got = json.loads(self.sandbox().stdout)
        self.assertEqual((got['env'], got['seen']['models'], got['answer']), ({}, None, 'ERROR no_service'))

    def test_the_agent_does_not_start_when_the_service_is_not_there_or_its_key_was_not_granted(self):
        self.openai()
        r = self.sandbox('--model', 'nowhere')
        self.assertEqual((r.returncode, r.stdout), (1, '')); self.assertIn('sandbox: --model: No model service named "nowhere"', r.stderr)
        self.assertEqual(r.stderr.count('\n'), 1, r.stderr)        # the reason, and nothing from the shell
        r = self.sandbox('--model', 'hosted', grant=False)
        self.assertEqual((r.returncode, r.stdout), (1, '')); self.assertIn('LoadCredential=model-hosted:', r.stderr)
        self.assertEqual(r.stderr.count('\n'), 1, r.stderr); self.assertNotIn(KEY, r.stderr)

    def test_without_the_library_the_agent_does_not_start_and_is_told_what_is_missing(self):
        self.openai()
        env = {'PATH': os.environ['PATH'], 'NOBBY_AGENTS_ETC': ETC, 'PYTHONNOUSERSITE': '1'}
        found = subprocess.run(['/usr/bin/python3', '-P', '-c', 'import nobby_harness'], env=env, capture_output=True)
        if found.returncode == 0: self.skipTest('the library is installed on this machine, so its absence cannot be shown')
        r = subprocess.run([SANDBOX, '--model', 'hosted', '--', '/bin/echo', 'started'], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (1, '')); self.assertIn('needs /usr/bin/python3 and the nobby_harness library', r.stderr)

    def test_the_key_is_on_no_command_line(self):
        self.openai()
        # A process of another test file may end between listdir() and open(): it has no command line to read.
        inside = ("import os\nfor p in os.listdir('/proc'):\n    if not p.isdigit(): continue\n"
                  "    try: print(open(f'/proc/{p}/cmdline').read().replace(chr(0), ' '))\n    except OSError: pass\n")
        self.INSIDE = inside
        r = self.sandbox('--host-pids', '--model', 'hosted')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('bwrap', r.stdout); self.assertNotIn(KEY, r.stdout)

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(ETC, ignore_errors=True)
