#!/usr/bin/env python3
"""Tests of the Hermes Agent plugin's telemetry (plugins/hermes, docs/design/hermes-plugin.md),
and of otel.record and otel.trace_for, which it sends through.

Hermes Agent is a mock here: the hooks are called with the fields Hermes Agent 0.23.5 gave
them in the trial machine, and the spans are collected in place of being sent. Nothing leaves
this machine. Run: python3 tests/test_hermes_plugin.py
"""
import importlib, importlib.util, os, subprocess, sys, threading, time, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)
from nobby_harness import otel

PLUGIN = os.path.join(REPO, 'plugins', 'hermes')
RUN = '0123456789abcdef0123456789abcdef'      # a systemd invocation ID: 32 hex digits
VARS = ('AGENT_TRACE_ID', 'AGENT_PARENT_SPAN', 'INVOCATION_ID', 'NOBBY_AGENT', 'NOBBY_OTEL')
SECRET = 'the-users-own-words'                # represents content: it must be in no span

def attrs(span):
    out = {}
    for a in span['attributes']:
        (kind, v), = a['value'].items()
        out[a['key']] = int(v) if kind == 'intValue' else v
    return out

class Hermes:
    """What a plugin is given at register(): it keeps the hooks so a test can fire them."""
    def __init__(self): self.hooks = {}
    def register_hook(self, name, function): self.hooks[name] = function
    def fire(self, name, **fields): return self.hooks[name](**fields)

class Base(unittest.TestCase):
    def setUp(self):
        self.saved = {v: os.environ.get(v) for v in VARS}
        for v in VARS: os.environ.pop(v, None)
        os.environ.update(NOBBY_AGENT='hermes', INVOCATION_ID=RUN)
        importlib.reload(otel)
        self.sent = []
        otel._send = lambda spans: self.sent.extend(spans) or True
        spec = importlib.util.spec_from_file_location('nobby_hermes_plugin', os.path.join(PLUGIN, '__init__.py'))
        self.plugin = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.plugin)
        self.hermes = Hermes(); self.plugin.register(self.hermes)

    def tearDown(self):
        self.plugin.drain()
        # A sender thread that outlives its test sends what it has left through the next test's otel._send.
        left = [t for t in threading.enumerate() if t.name == 'nobby-telemetry' and t.is_alive()]
        self.assertEqual(left, [], 'the sender thread of the plugin still runs after drain(): this test left spans unsent')
        for v, value in self.saved.items():
            os.environ.pop(v, None)
            if value is not None: os.environ[v] = value

    def spans(self):
        self.plugin.drain()
        return self.sent

    def turn(self, session='s1', turn='t1', conversation='s1', **end):
        """One turn as Hermes Agent runs it: a model call, a tool call, a model call."""
        h = self.hermes
        h.fire('pre_llm_call', session_id=session, turn_id=turn, user_message=SECRET, conversation_history=[SECRET],
               model='deepseek-flash', platform='api_server', parent_session_id='', is_first_turn=True)
        h.fire('post_api_request', session_id=session, turn_id=turn, api_request_id='r1', model='deepseek-flash',
               provider='deepseek', response_model='deepseek-flash', finish_reason='tool_calls', api_duration=1.5,
               usage={'input_tokens': 100, 'prompt_tokens': 400, 'cache_read_tokens': 300, 'cache_write_tokens': 0,
                      'output_tokens': 20, 'reasoning_tokens': 5, 'total_tokens': 420},
               assistant_message={'content': SECRET}, response={'x': SECRET})
        h.fire('post_tool_call', tool_name='terminal', args={'command': SECRET}, result=SECRET, session_id=session,
               conversation_id=conversation, turn_id=turn, tool_call_id='call_1', duration_ms=97, status='ok',
               error_type=None, error_message=None)
        h.fire('post_api_request', session_id=session, turn_id=turn, api_request_id='r2', model='deepseek-flash',
               provider='deepseek', response_model='deepseek-flash', finish_reason='stop', api_duration=0.5,
               usage={'input_tokens': 120, 'output_tokens': 8})
        h.fire('on_session_end', session_id=session, turn_id=turn, model='deepseek-flash', platform='api_server',
               **{'completed': True, 'failed': False, 'interrupted': False, 'turn_exit_reason': 'text_response', **end})

class Plugin(Base):
    def test_a_turn_is_one_invoke_agent_span_with_its_model_calls_and_tool_calls_under_it(self):
        self.turn()
        spans = self.spans()
        self.assertEqual([s['name'] for s in spans],
                         ['chat deepseek-flash', 'execute_tool terminal', 'chat deepseek-flash', 'invoke_agent hermes'])
        root = spans[-1]
        self.assertNotIn('parentSpanId', root)
        self.assertEqual({s['parentSpanId'] for s in spans[:-1]}, {root['spanId']})
        self.assertEqual({s['traceId'] for s in spans}, {otel.trace_for('s1')})
        self.assertEqual([attrs(s)['gen_ai.operation.name'] for s in spans], ['chat', 'execute_tool', 'chat', 'invoke_agent'])

    def test_every_span_carries_the_agent_the_conversation_the_session_the_turn_and_the_run_of_the_unit(self):
        self.turn()
        for s in self.spans():
            a = attrs(s)
            self.assertEqual((a['gen_ai.agent.name'], a['gen_ai.conversation.id'], a['hermes.session_id'], a['hermes.turn_id'], a['nobby.run_id']),
                             ('hermes', 's1', 's1', 't1', RUN), s['name'])

    def test_a_model_call_carries_its_model_provider_tokens_and_how_long_it_took(self):
        self.turn()
        first, _tool, second, _root = self.spans()
        a = attrs(first)
        self.assertEqual((a['gen_ai.request.model'], a['gen_ai.response.model'], a['gen_ai.provider.name']),
                         ('deepseek-flash', 'deepseek-flash', 'deepseek'))
        # The whole prompt as Hermes Agent counted it, cached tokens included.
        self.assertEqual((a['gen_ai.usage.input_tokens'], a['gen_ai.usage.output_tokens'], a['gen_ai.usage.cache_read.input_tokens'],
                          a['hermes.reasoning_tokens']), (400, 20, 300, 5))
        self.assertEqual(int(first['endTimeUnixNano']) - int(first['startTimeUnixNano']), 1_500_000_000)
        self.assertEqual(first['kind'], otel.KIND_CLIENT)
        self.assertEqual(attrs(second)['gen_ai.usage.input_tokens'], 120)

    def test_a_model_call_carries_the_id_of_the_response_when_hermes_agent_passes_one(self):
        class Response: id = 'chatcmpl-77'
        class Raises:
            @property
            def id(self): raise RuntimeError(SECRET)
        for n, response in enumerate(({'id': 'msg_01A'}, Response(), {'x': SECRET}, {'id': SECRET + '\n'}, Raises(), None)):
            self.hermes.fire('post_api_request', session_id='s1', turn_id=f't{n}', api_request_id=f'r{n}', model='m', provider='p',
                             api_duration=0.1, usage={'input_tokens': 1, 'output_tokens': 1}, response=response)
        got = [attrs(s).get('gen_ai.response.id') for s in self.spans()]
        self.assertEqual(got, ['msg_01A', 'chatcmpl-77', None, None, None, None])

    def test_a_model_call_that_failed_is_an_error_span_for_each_try_with_a_fixed_word_and_no_error_text(self):
        h = self.hermes
        h.fire('pre_llm_call', session_id='s1', turn_id='t1')
        for n, (status, reason, word) in enumerate(((429, 'rate_limit', 'rate_limit'), (503, None, 'http_503'), (None, 'two words', 'error'))):
            h.fire('api_request_error', session_id='s1', turn_id='t1', api_request_id=f'r{n}', model='deepseek-flash', provider='deepseek',
                   api_duration=0.25, status_code=status, reason=reason, retry_count=n, max_retries=3, retryable=True,
                   error='the provider said: ' + SECRET, request={'x': SECRET})
        h.fire('on_session_end', session_id='s1', turn_id='t1', completed=False, failed=True)
        *tries, turn = self.spans()
        self.assertEqual([s['name'] for s in tries], ['chat deepseek-flash'] * 3)
        self.assertEqual([(attrs(s)['ok'], attrs(s)['error.type'], attrs(s).get('http.response.status_code'), attrs(s)['hermes.retry_count']) for s in tries],
                         [(False, 'rate_limit', 429, 0), (False, 'http_503', 503, 1), (False, 'error', None, 2)])
        self.assertEqual({s['parentSpanId'] for s in tries}, {turn['spanId']})
        self.assertEqual({s['status']['code'] for s in tries}, {otel.STATUS_ERROR})
        self.assertEqual(int(tries[0]['endTimeUnixNano']) - int(tries[0]['startTimeUnixNano']), 250_000_000)
        # Hermes Agent counts each attempt's time from the first attempt: a later attempt begins where the one before ended.
        self.assertEqual(tries[1]['startTimeUnixNano'], tries[0]['endTimeUnixNano'])
        self.assertEqual(tries[2]['startTimeUnixNano'], tries[1]['endTimeUnixNano'])
        self.assertNotIn(SECRET, repr(tries)); self.assertNotIn('the provider said', repr(tries))

    def test_a_tool_call_carries_the_tools_name_its_id_and_how_long_it_took(self):
        self.turn()
        tool = self.spans()[1]
        a = attrs(tool)
        self.assertEqual((a['gen_ai.tool.name'], a['gen_ai.tool.call.id'], a['hermes.status'], a['ok']), ('terminal', 'call_1', 'ok', True))
        self.assertEqual(int(tool['endTimeUnixNano']) - int(tool['startTimeUnixNano']), 97_000_000)

    def test_no_message_no_argument_no_result_and_no_error_text_is_in_any_span(self):
        self.turn()
        self.hermes.fire('post_tool_call', tool_name='terminal', args={'command': SECRET}, result=SECRET, session_id='s1',
                         conversation_id='s1', turn_id='t2', tool_call_id='call_2', duration_ms=3, status='error',
                         error_type='the command said: ' + SECRET, error_message=SECRET)
        text = repr(self.spans())
        self.assertNotIn(SECRET, text)
        self.assertNotIn('the command said', text)

    def test_a_tool_call_that_was_refused_or_failed_is_an_error_with_a_fixed_word(self):
        for status, kind, word in (('blocked', None, 'blocked'), ('error', 'TimeoutError', 'TimeoutError'), ('error', 'two words', 'error')):
            self.sent.clear()
            self.hermes.fire('post_tool_call', tool_name='terminal', session_id='s1', conversation_id='s1', turn_id='t1',
                             tool_call_id='c', duration_ms=0, status=status, error_type=kind)
            span, = self.spans()
            self.assertEqual((attrs(span)['ok'], attrs(span)['error.type'], span['status'].get('code')), (False, word, otel.STATUS_ERROR), status)

    def test_a_turn_that_failed_is_an_error_and_one_that_was_interrupted_says_so(self):
        self.turn(failed=True, completed=False, turn_exit_reason='provider_error')
        a = attrs(self.spans()[-1])
        self.assertEqual((a['ok'], a['error.type'], a['hermes.turn_exit_reason']), (False, 'failed', 'provider_error'))
        self.sent.clear()
        self.turn(turn='t2', interrupted=True, completed=False)
        a = attrs(self.spans()[-1])
        self.assertEqual((a['ok'], a['hermes.interrupted']), (True, True))

    def test_every_turn_of_a_conversation_is_in_one_trace_and_another_conversation_is_in_another(self):
        self.turn(session='s1', turn='t1'); self.turn(session='s1', turn='t2'); self.turn(session='s9', turn='t1', conversation='s9')
        traces = {}
        for s in self.spans(): traces.setdefault(s['traceId'], set()).add((attrs(s)['hermes.session_id'], attrs(s)['hermes.turn_id']))
        self.assertEqual(sorted(traces.values(), key=len), [{('s9', 't1')}, {('s1', 't1'), ('s1', 't2')}])

    def test_a_session_that_replaces_another_stays_in_the_first_ones_conversation(self):
        # After a compression Hermes Agent gives the turn a new session id; the tool calls still
        # carry the conversation's id, and the next turn names the session it came from.
        self.turn(session='s1', turn='t1')
        self.turn(session='s2', turn='t2', conversation='s1')
        self.hermes.fire('pre_llm_call', session_id='s3', turn_id='t3', parent_session_id='s2')
        self.hermes.fire('on_session_end', session_id='s3', turn_id='t3', completed=True)
        spans = self.spans()
        # Not the new session's model calls before its first tool call: nothing has yet said which
        # conversation it is in, and they are in a trace of the session's own.
        late = [s for s in spans if attrs(s)['hermes.session_id'] in ('s2', 's3') and s['name'] != 'chat deepseek-flash']
        self.assertTrue(late)
        self.assertEqual({s['traceId'] for s in late}, {otel.trace_for('s1')})
        self.assertEqual({attrs(s)['gen_ai.conversation.id'] for s in late}, {'s1'})

    def test_a_hook_never_raises_and_returns_nothing_whatever_it_is_given(self):
        for name in self.hermes.hooks:
            self.assertIsNone(self.hermes.fire(name))
            self.assertIsNone(self.hermes.fire(name, session_id=None, turn_id=7, usage='text', duration_ms='x', api_duration=[],
                                               tool_name={'a': 1}, model=3, status=object(), unknown_field_of_a_later_version=1))

    def test_a_hook_does_not_wait_for_a_collector_that_is_slow(self):
        # The collector does not answer until the test lets it. Through commit cfa14c6 each send slept 1 s: the four
        # spans of a turn took 4 s, drain() in tearDown waits 3 s, and the sender thread was left with the last span.
        # It sent that span through whatever otel._send was by then, which is the next test's: in about 3 of 100 runs
        # the next test found one span more than it sent (issue 161).
        answers = threading.Event(); self.addCleanup(answers.set)
        otel._send = lambda spans: answers.wait(30) or True
        start = time.monotonic()
        self.turn()
        self.assertLess(time.monotonic() - start, 0.5)
        answers.set()

    def test_it_registers_no_hook_that_decides_about_a_tool_call(self):
        self.assertEqual(sorted(self.hermes.hooks), ['api_request_error', 'on_session_end', 'post_api_request', 'post_tool_call', 'pre_llm_call'])
        with open(os.path.join(PLUGIN, 'plugin.yaml')) as f:
            listed = [l.split('-', 1)[1].strip() for l in f if l.startswith('  - ')]
        self.assertEqual(sorted(listed), sorted(self.hermes.hooks))

    def test_without_the_harnesss_library_it_registers_nothing(self):
        self.plugin._library = lambda: None
        hermes = Hermes(); self.plugin.register(hermes)
        self.assertEqual(hermes.hooks, {})

    def test_it_finds_the_library_from_a_python_that_does_not_have_it_on_its_path(self):
        # Hermes Agent runs its own Python, isolated (-I). The plugin loads the one package by its
        # file, and nothing else in that directory becomes importable.
        code = ('import importlib.util, sys\n'
                'spec = importlib.util.spec_from_file_location("p", sys.argv[1]); p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)\n'
                'p.LIBRARY = (sys.argv[2],)\n'
                'o = p._library(); print(o.__name__, sys.argv[2] in sys.path)')
        out = subprocess.run([sys.executable, '-I', '-c', code, os.path.join(PLUGIN, '__init__.py'), os.path.abspath(REPO)],
                             capture_output=True, text=True, cwd='/')
        self.assertEqual(out.stdout.strip(), 'nobby_harness.otel False', out.stderr)

class Record(Base):
    def test_trace_for_gives_the_same_32_hex_digits_for_the_same_name_and_keeps_an_id_that_is_one(self):
        self.assertEqual(otel.trace_for('20261206_101500_ab12'), otel.trace_for('20261206_101500_ab12'))
        self.assertNotEqual(otel.trace_for('a'), otel.trace_for('b'))
        self.assertRegex(otel.trace_for('a'), '^[0-9a-f]{32}$')
        self.assertEqual(otel.trace_for('01234567-89ab-cdef-0123-456789abcdef'), RUN)

    def test_record_sends_one_span_in_the_trace_named_and_no_root_span_for_the_process(self):
        trace = otel.trace_for('c1')
        parent = otel.record(trace, 'invoke_agent hermes', 1, 2, {'gen_ai.conversation.id': 'c1'})
        otel.record(trace, 'chat m', 1, 2, {'x': 'y' * 999}, parent=parent, client=True, ok=False, error='timeout')
        first, second = self.sent
        self.assertEqual((first['traceId'], first['spanId'], second['parentSpanId']), (trace, parent, parent))
        self.assertNotEqual(trace, otel.trace_id())
        a = attrs(second)
        self.assertEqual((a['agent'], a['nobby.run_id'], a['ok'], a['error.type'], len(a['x'])), ('hermes', RUN, False, 'timeout', otel.TEXT))
        self.assertFalse(otel._root['registered'])
        self.assertEqual((otel._root['steps'], otel._root['calls']), (0, 0))

if __name__ == '__main__':
    unittest.main()
