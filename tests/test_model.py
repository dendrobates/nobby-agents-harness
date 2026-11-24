#!/usr/bin/env python3
"""Tests of model access (docs/model-access.md): the service files, the two request forms,
model.ask and the command nobby-model.

The model services are stand-ins started here on 127.0.0.1, and the configuration root is a
folder made here. Nothing leaves this machine, and nothing here shows that a real service takes
these requests. Run: python3 tests/test_model.py
"""
import http.server, io, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
ETC = tempfile.mkdtemp(prefix='nobby-model-test-')
os.environ['NOBBY_AGENTS_ETC'] = ETC
for v in ('NOBBY_MODEL', 'NOBBY_AGENT', 'CREDENTIALS_DIRECTORY'): os.environ.pop(v, None)
sys.path.insert(0, REPO)
from nobby_harness import forms, model, model_cli, otel

COMMAND = os.path.join(REPO, 'bin', 'nobby-model')
KEY = 'sk-test-0123456789'
OPENAI = {'model': 'served-name', 'choices': [{'message': {'role': 'assistant', 'content': 'four'}, 'finish_reason': 'stop'}],
          'usage': {'prompt_tokens': 11, 'completion_tokens': 2}}
ANTHROPIC = {'model': 'served-name', 'content': [{'type': 'text', 'text': 'four'}], 'stop_reason': 'end_turn',
             'usage': {'input_tokens': 9, 'output_tokens': 3}}

class StandIn:
    """A model service on 127.0.0.1 that keeps what it is sent and answers as it is told to."""
    def __init__(self, reply=None, status=200, raw=None, wait=0, location=None):
        seen = self.seen = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self):
                n = int(self.headers.get('Content-Length') or 0)
                seen.append({'method': self.command, 'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()},
                             'body': json.loads(self.rfile.read(n)) if n else None})
                time.sleep(wait)
                body = raw if raw is not None else json.dumps(reply if reply is not None else {}).encode()
                try:
                    self.send_response(status)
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
        self.write(name, f'[service]\nform = openai-chat\nurl = {s.url}/v1\n' + (f'key = {key}\n' if key else '')
                   + (f'model = {model}\n' if model else '') + more)
        return s

    def anthropic(self, name='hosted', more='[request]\nmax_tokens = 4096\n'):
        s = self.stand_in(ANTHROPIC)
        self.write(name, f'[service]\nform = anthropic-messages\nurl = {s.url}\nkey = model-hosted\nmodel = some-model\n' + more)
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
        self.assertEqual((r['path'], r['headers']['x-api-key'], r['headers']['anthropic-version']), ('/v1/messages', KEY, '2023-06-01'))
        self.assertNotIn('authorization', r['headers'])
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

    def test_the_key_granted_to_this_run_is_used_before_the_store(self):
        s = self.openai()
        d = tempfile.mkdtemp(dir=ETC)
        with open(os.path.join(d, 'model-hosted'), 'w') as f: f.write('granted-key\n')
        os.environ['CREDENTIALS_DIRECTORY'] = d
        model.ask('hello')
        self.assertEqual(s.seen[0]['headers']['authorization'], 'Bearer granted-key')

    def test_an_empty_key_is_said_to_be_empty(self):
        self.openai(); self.write_item('model-hosted', '')
        self.assertIn('is empty', self.fails('no_key', 'hello'))

class Failures(Base):
    def test_a_refused_key_names_the_private_item_and_never_shows_the_key(self):
        self.openai(reply={'error': {'message': f'Incorrect API key provided: {KEY}'}}, status=401)
        self.assertIn('Check the private item "model-hosted"', self.fails('refused', 'hello'))

    def test_a_refusal_from_a_service_with_no_key_says_the_file_names_none(self):
        self.openai(key=None, reply={}, status=401)
        self.assertIn('names none', self.fails('refused', 'hello'))

    def test_another_error_carries_the_services_own_words_cut_and_without_the_key(self):
        self.openai(reply={'error': {'message': f'max_tokens is too large for {KEY} ' + 'x' * 900}}, status=400)
        m = self.fails('http_400', 'hello')
        self.assertIn('The service said: max_tokens is too large for ***', m)
        self.assertLess(len(m), 500)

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

    def test_a_reply_that_is_not_json_or_not_the_forms_shape_is_a_bad_reply(self):
        self.openai(raw=b'<html>welcome</html>')
        self.assertIn('not JSON', self.fails('bad_reply', 'hello'))
        self.openai(reply={'content': [{'type': 'text', 'text': 'four'}]})
        self.assertIn('cannot read', self.fails('bad_reply', 'hello'))
        self.openai(reply={'choices': [{'message': {'content': None, 'tool_calls': []}}]})
        self.fails('bad_reply', 'hello')

class Settings(Base):
    def wrong(self, text, *words):
        self.write('hosted', text)
        m = self.fails('bad_settings', 'hello')
        for w in words: self.assertIn(w, m)

    def test_a_file_is_held_to_what_a_service_file_may_say(self):
        ok = '[service]\nform = openai-chat\nurl = http://127.0.0.1:9/v1\n'
        self.wrong(ok + '[models]\na = b\n', '[models] is not a section here')
        self.wrong(ok + 'models = a b\n', '"models" is not a setting here')
        self.wrong('[service]\nform = openai-chat\n', '"url" is required')
        self.wrong('[service]\nform = openai-chat\nurl = file:///etc/passwd\n', 'must begin with http:// or https://')
        self.wrong(ok + f'key = {KEY}/x\n', 'the name of a private item, not the key itself')

    def test_a_form_there_is_no_file_for_is_answered_with_the_forms_there_are(self):
        self.wrong('[service]\nform = other-form\nurl = http://127.0.0.1:9\n', 'no form "other-form"', 'anthropic-messages, openai-chat')
        self.wrong('[service]\nform = ../config\nurl = http://127.0.0.1:9\n', 'no form')

    def test_anthropic_messages_without_max_tokens_is_refused_before_anything_is_sent(self):
        s = self.anthropic(more='')
        self.assertIn('Add it under [request]', self.fails('bad_settings', 'hello'))
        self.assertEqual(s.seen, [])

    def test_a_new_form_is_a_new_file_and_no_other_change(self):
        d = tempfile.mkdtemp(dir=ETC)
        with open(os.path.join(d, 'echo_back.py'), 'w') as f:
            f.write("ENV = {}\nREQUIRED = ()\ndef headers(key): return {'X-Key': key}\n"
                    "def ask(url, model, instructions, text, request): return url + '/echo', {'say': instructions}\n"
                    "def answer(reply): return reply['said'], {}\ndef check(url): return url\n")
        forms.__path__.append(d)
        try:
            s = self.stand_in({'said': 'hello back'})
            self.write('hosted', f'[service]\nform = echo-back\nurl = {s.url}\nkey = model-hosted\nmodel = m\n')
            self.assertIn('echo-back', model.form_names())
            self.assertEqual(model.ask('hello'), 'hello back')
            self.assertEqual((s.seen[0]['path'], s.seen[0]['headers']['x-key']), ('/echo', KEY))
        finally: forms.__path__.remove(d)

class Telemetry(Base):
    def test_each_call_is_one_record_with_the_service_the_form_the_model_and_the_tokens(self):
        self.openai()
        with otel.step('triage') as step: model.ask('hello')
        span = self.spans[0]; a = attrs(span)
        self.assertEqual(span['name'], 'chat some-model'); self.assertEqual(span['parentSpanId'], step.id)
        self.assertEqual((a['service'], a['form'], a['model'], a['gen_ai.response.model'], a['input_tokens'], a['output_tokens'], a['ok']),
                         ('hosted', 'openai-chat', 'some-model', 'served-name', 11, 2, True))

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
        self.write('broken', '[service]\nform = openai-chat\n')
        self.openai('nokey', key='model-none')
        status, out, err = self.run_main('list')
        lines = {l.split()[0]: l for l in out.splitlines()}
        self.assertEqual(status, 1)
        self.assertRegex(lines['local'], rf'^local +{a.url}/v1 +openai-chat +answers +local-model$')
        self.assertIn('refused the key', lines['refuses']); self.assertIn('no answer', lines['gone'])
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
        self.assertEqual((status, out), (1, '')); self.assertIn('nobby-model: No model service named "nowhere"', err)
        for argv in ([], ['ask'], ['ask', 'a', 'b', 'c'], ['ask', '--stream', 'x'], ['list', 'x'], ['setup'],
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

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(ETC, ignore_errors=True)
