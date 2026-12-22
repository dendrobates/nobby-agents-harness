#!/usr/bin/env python3
"""Tests of what an agent records about its own work: otel.step and otel.note, and the command
nobby-agent (nobby_harness/agent_command.py).

The first two groups run in this process and collect the spans in place of sending them. The
third runs bin/nobby-agent itself, the way an agent does, against a collector started here
on 127.0.0.1. Nothing leaves this machine. Run: python3 tests/test_telemetry.py
"""
import atexit, http.server, importlib, io, json, os, signal, subprocess, sys, tempfile, threading, time, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)
from nobby_harness import agent_command, otel

COMMAND = os.path.join(REPO, 'bin', 'nobby-agent')
VARS = ('AGENT_TRACE_ID', 'AGENT_PARENT_SPAN', 'INVOCATION_ID', 'NOBBY_RUN_SPAN', 'NOBBY_AGENT', 'NOBBY_OTEL', 'NOBBY_OTEL_ENDPOINT',
        'OTEL_EXPORTER_OTLP_ENDPOINT', 'OTEL_EXPORTER_OTLP_TRACES_ENDPOINT', 'OTEL_EXPORTER_OTLP_PROTOCOL', 'OTEL_EXPORTER_OTLP_TRACES_PROTOCOL')
RUN = '0123456789abcdef0123456789abcdef'      # a systemd invocation ID: 32 hex digits

def attrs(span):
    """A span's attributes as a plain dict."""
    out = {}
    for a in span['attributes']:
        (kind, v), = a['value'].items()
        out[a['key']] = int(v) if kind == 'intValue' else v
    return out

class Base(unittest.TestCase):
    def setUp(self):
        self.saved = {v: os.environ.get(v) for v in VARS}
        self.sent = self.load()

    def tearDown(self):
        atexit.unregister(otel._root_span)
        for v, value in self.saved.items():
            os.environ.pop(v, None)
            if value is not None: os.environ[v] = value

    def load(self, **env):
        """The module as a new process with this environment would have it. Returns the list the
        spans are collected in."""
        atexit.unregister(otel._root_span)
        for v in VARS: os.environ.pop(v, None)
        os.environ.update(env)
        importlib.reload(otel)
        self.sent = []
        otel._send = lambda spans: self.sent.extend(spans) or True
        return self.sent

class Step(Base):
    def test_a_step_is_one_span_with_its_name_its_values_and_how_long_it_took(self):
        self.load(NOBBY_AGENT='mail')
        with otel.step('triage', messages=14) as s:
            time.sleep(0.01); s.set(kept=3)
        span, = self.sent
        a = attrs(span)
        self.assertEqual(span['name'], 'triage')
        self.assertEqual((a['messages'], a['kept'], a['agent'], a['gen_ai.agent.name'], a['step'], a['call']), (14, 3, 'mail', 'mail', 'triage', 'step'))
        self.assertEqual((a['ok'], a['outcome']), (True, 'ok')); self.assertNotIn('error.type', a)
        self.assertGreaterEqual(int(span['endTimeUnixNano']) - int(span['startTimeUnixNano']), 10_000_000)
        self.assertEqual(span['status'], {})

    def test_a_step_is_a_plain_span_until_its_author_says_what_kind_of_work_it_is(self):
        with otel.step('triage'): pass
        self.assertNotIn('gen_ai.operation.name', attrs(self.sent[-1]))
        with otel.step('mailbox', operation='retrieval', messages=14): pass
        span = self.sent[-1]; a = attrs(span)
        self.assertEqual((span['name'], a['gen_ai.operation.name'], a['step'], a['operation'], a['messages']),
                         ('retrieval mailbox', 'retrieval', 'mailbox', 'retrieval', 14))
        with otel.step('later') as s: s.set(operation='invoke_workflow')
        self.assertEqual((self.sent[-1]['name'], attrs(self.sent[-1])['gen_ai.operation.name']), ('invoke_workflow later', 'invoke_workflow'))

    def test_an_operation_that_is_not_a_name_leaves_the_step_a_plain_span(self):
        for not_a_name in ('Retrieval', 'two words', 'x' * 65, '', 7, True, None, 'tool-call', 'a/b', 'café'):
            with otel.step('work', operation=not_a_name): pass
            span = self.sent[-1]
            self.assertEqual(span['name'], 'work', not_a_name); self.assertNotIn('gen_ai.operation.name', attrs(span), not_a_name)

    def test_a_note_is_never_given_an_operation(self):
        otel.note('skipped', operation='retrieval')
        span, = self.sent; a = attrs(span)
        self.assertEqual((span['name'], a['operation']), ('skipped', 'retrieval')); self.assertNotIn('gen_ai.operation.name', a)

    def test_a_step_belongs_to_the_runs_root_span_which_is_sent_when_the_process_ends(self):
        self.load(NOBBY_AGENT='mail')
        with otel.step('one'): pass
        otel._root_span()
        step, root = self.sent
        self.assertEqual(step['parentSpanId'], root['spanId']); self.assertEqual(step['traceId'], root['traceId'])
        self.assertNotIn('parentSpanId', root)
        a = attrs(root)
        self.assertEqual((root['name'], a['steps'], a['calls'], a['errors'], a['ok']), ('invoke_agent mail', 1, 0, 0, True))

    def test_a_step_that_raises_says_which_exception_never_its_message_and_the_agent_still_gets_it(self):
        with self.assertRaises(ValueError):
            with otel.step('parse'): raise ValueError('hunter2 is the password')
        span, = self.sent
        a = attrs(span)
        self.assertEqual((a['ok'], a['outcome'], a['error.type']), (False, 'error', 'ValueError'))
        self.assertEqual(span['status'], {'code': otel.STATUS_ERROR, 'message': 'ValueError'})
        self.assertNotIn('hunter2', json.dumps(self.sent))
        otel._root_span()
        self.assertEqual((attrs(self.sent[-1])['errors'], attrs(self.sent[-1])['ok']), (1, False))

    def test_leaving_a_step_through_exit_is_a_failure_only_with_a_status(self):
        for status, ok in ((None, True), (0, True), (3, False)):
            self.load()
            with self.assertRaises(SystemExit):
                with otel.step('leave'): sys.exit(status)
            self.assertEqual(attrs(self.sent[0])['ok'], ok, status)

    def test_a_step_inside_a_step_belongs_to_it_and_so_does_a_note(self):
        with otel.step('outer') as outer:
            with otel.step('inner'): otel.note('seen', n=1)
            otel.note('after')
        seen, inner, after, out = self.sent
        self.assertEqual((seen['name'], inner['name'], after['name'], out['name']), ('seen', 'inner', 'after', 'outer'))
        self.assertEqual(inner['parentSpanId'], out['spanId']); self.assertEqual(seen['parentSpanId'], inner['spanId'])
        self.assertEqual(after['parentSpanId'], out['spanId']); self.assertEqual(out['parentSpanId'], otel._root_id)

    def test_a_step_left_open_by_an_exception_does_not_adopt_what_comes_later(self):
        outer = otel.step('outer').__enter__()
        otel.step('never-ended').__enter__()
        outer.__exit__(None, None, None)
        otel.note('later')
        self.assertEqual(self.sent[-1]['parentSpanId'], otel._root_id)

    def test_a_model_call_inside_a_step_belongs_to_the_step(self):
        with otel.step('draft') as s:
            otel.span('local_call.chat', 1, 2, {'agent': 'mail', 'model': 'm', 'ok': True}, 'local')
        call, step = self.sent
        self.assertEqual(call['parentSpanId'], step['spanId'])
        otel.span('local_call.chat', 1, 2, {'agent': 'mail', 'model': 'm', 'ok': True}, 'local')
        self.assertEqual(self.sent[-1]['parentSpanId'], otel._root_id)

    def test_the_model_a_service_says_answered_is_sent_only_when_it_reads_as_a_name(self):
        def sent_for(value):
            otel.span('model.ask', 1, 2, {'agent': 'mail', 'model': 'm', 'ok': True, 'response_model': value}, 'hosted')
            return attrs(self.sent[-1]).get('gen_ai.response.model')
        for name in ('served-name', 'vendor/some-model', 'accounts/example/models/some-model', 'some-model:8b', 'm'):
            self.assertEqual(sent_for(name), name)
        for not_a_name in ('/home/someone/models/Some-Model/some-model.gguf', '~/models/some-model.gguf', './some-model.gguf',
                           '../some-model.gguf', 'C:/models/some-model.gguf', 'C:\\models\\some-model.gguf', 'some model',
                           'some-model\n', 'x' * (otel.MODEL_NAME + 1), '', None, 7, ['some-model']):
            self.assertIsNone(sent_for(not_a_name), not_a_name)
        a = attrs(self.sent[-1])        # the call is still recorded, with the model that was asked
        self.assertEqual((self.sent[-1]['name'], a['gen_ai.request.model'], a['ok']), ('chat m', 'm', True))

    def test_a_note_is_one_moment(self):
        otel.note('skipped', reason='nothing-new')
        span, = self.sent
        a = attrs(span)
        self.assertEqual(span['startTimeUnixNano'], span['endTimeUnixNano'])
        self.assertEqual((span['name'], a['reason'], a['note'], a['call'], a['ok']), ('skipped', 'nothing-new', 'skipped', 'note', True))

    def test_long_text_is_cut_and_the_harness_names_win_over_a_value_of_the_same_name(self):
        self.load(NOBBY_AGENT='mail')
        otel.note('n' * 1000, text='x' * 1000, agent='someone-else', ok='no', nothing=None)
        a = attrs(self.sent[0])
        self.assertEqual((len(self.sent[0]['name']), len(a['text'])), (otel.TEXT, otel.TEXT))
        self.assertEqual((a['agent'], a['ok']), ('mail', True)); self.assertNotIn('nothing', a)

    def test_telemetry_that_fails_never_reaches_the_agent(self):
        def broken(spans): raise RuntimeError('the collector fell over')
        otel._send = broken
        with otel.step('work') as s: s.set(n=1)
        otel.note('still here')

    def test_switched_off_nothing_is_sent(self):
        self.load(NOBBY_OTEL='off')
        importlib.reload(otel)                  # with the real sender, which must not try
        self.assertIs(otel._send([{}]), False)
        with otel.step('work'): pass

    def test_nobby_otel_harness_sends_nothing_from_the_agents_process_and_another_value_sends(self):
        self.load(NOBBY_OTEL='harness')
        importlib.reload(otel)
        self.assertIs(otel._off, True); self.assertIs(otel._send([{}]), False)
        self.assertEqual(otel.child_env('mail', 'a' * 16), {})
        for other in ('', 'on', 'Harness', 'OFF', 'offline'):
            self.load(NOBBY_OTEL=other); importlib.reload(otel)
            self.assertIs(otel._off, False, other)

class Run(Base):
    def test_the_trace_is_the_id_systemd_gave_this_run_of_the_unit(self):
        self.load(INVOCATION_ID=RUN)
        otel.note('x')
        self.assertEqual((self.sent[0]['traceId'], otel.trace_id()), (RUN, RUN))

    def test_a_trace_the_caller_names_wins_over_systemds(self):
        self.load(INVOCATION_ID=RUN, AGENT_TRACE_ID='f' * 32)
        self.assertEqual(otel.trace_id(), 'f' * 32)

    def test_an_id_that_is_not_32_hex_digits_is_not_used(self):
        for bad in ('', 'abc', '0' * 32, 'g' * 32, RUN + '0'):
            self.load(INVOCATION_ID=bad)
            self.assertNotEqual(otel.trace_id(), bad); self.assertEqual(len(otel.trace_id()), 32)

    def test_outside_systemd_each_process_starts_a_trace_of_its_own(self):
        first = (self.load(), otel.trace_id())[1]
        self.assertNotEqual((self.load(), otel.trace_id())[1], first)

    def test_a_process_told_which_span_it_belongs_under_puts_its_root_there(self):
        self.load(AGENT_PARENT_SPAN='ab' * 8)
        otel.note('x'); otel._root_span()
        self.assertEqual(self.sent[-1]['parentSpanId'], 'ab' * 8)
        self.load(AGENT_PARENT_SPAN='not-a-span')
        otel.note('x'); otel._root_span()
        self.assertNotIn('parentSpanId', self.sent[-1])

    def test_where_the_harness_sends_the_run_span_a_step_a_note_and_a_model_call_name_it_as_parent(self):
        self.load(INVOCATION_ID=RUN, NOBBY_RUN_SPAN='1', NOBBY_AGENT='mail')
        with otel.step('one'): otel.note('inside')
        otel.note('outside')
        otel.span('model.ask', 1, 2, {'ok': True, 'agent': 'mail', 'model': 'm'}, 'local')
        otel._root_span()
        s = {x['name']: x for x in self.sent}
        self.assertEqual(sorted(s), ['chat m', 'inside', 'one', 'outside'])             # no root span from this process
        self.assertEqual({x['traceId'] for x in self.sent}, {RUN})
        self.assertEqual([s[n]['parentSpanId'] for n in ('one', 'outside', 'chat m')], [RUN[:16]] * 3)
        self.assertEqual(s['inside']['parentSpanId'], s['one']['spanId'])

    def test_under_systemd_without_nobby_run_span_the_process_sends_its_own_root_span(self):
        for more in ({}, {'NOBBY_RUN_SPAN': '0'}, {'NOBBY_RUN_SPAN': 'yes'}):
            self.load(INVOCATION_ID=RUN, NOBBY_AGENT='mail', **more)
            with otel.step('one'): pass
            otel._root_span()
            step, root = self.sent
            self.assertEqual((root['name'], step['parentSpanId']), ('invoke_agent mail', root['spanId']), more)
            self.assertNotEqual(root['spanId'], RUN[:16]); self.assertNotIn('parentSpanId', root)

    def test_nobby_run_span_without_an_invocation_id_or_in_a_trace_the_caller_names_changes_nothing(self):
        for env in ({'NOBBY_RUN_SPAN': '1'}, {'NOBBY_RUN_SPAN': '1', 'INVOCATION_ID': RUN, 'AGENT_TRACE_ID': 'f' * 32}):
            self.load(**env)
            otel.note('x'); otel._root_span()
            note, root = self.sent
            self.assertEqual((root['name'], note['parentSpanId']), ('invoke_agent', root['spanId']), env)

    def test_a_process_under_a_step_of_the_run_puts_its_spans_under_that_step_and_sends_no_root(self):
        self.load(INVOCATION_ID=RUN, NOBBY_RUN_SPAN='1', AGENT_TRACE_ID=RUN, AGENT_PARENT_SPAN='ab' * 8)
        otel.note('x'); otel._root_span()
        note, = self.sent
        self.assertEqual((note['traceId'], note['parentSpanId']), (RUN, 'ab' * 8))

    def test_with_no_name_set_the_agent_is_left_out_not_guessed(self):
        otel.note('x')
        self.assertNotIn('agent', attrs(self.sent[0]))

class Child(Base):
    def test_a_claude_child_is_told_to_send_otlp_as_json_to_the_address_this_process_sends_to(self):
        self.load(INVOCATION_ID=RUN)
        env = otel.child_env('mail', 'a' * 16)
        self.assertEqual((env['OTEL_EXPORTER_OTLP_PROTOCOL'], env['OTEL_EXPORTER_OTLP_ENDPOINT']), ('http/json', 'http://127.0.0.1:4318'))

    def test_a_claude_child_is_given_the_agents_name_as_the_resource_attribute_gen_ai_agent_name(self):
        self.load(INVOCATION_ID=RUN)
        self.assertEqual(otel.child_env('mail', 'a' * 16)['OTEL_RESOURCE_ATTRIBUTES'], f'nobby.run_id={RUN},nobby.agent=mail,gen_ai.agent.name=mail')
        os.environ['OTEL_RESOURCE_ATTRIBUTES'] = 'team=ops'; self.addCleanup(os.environ.pop, 'OTEL_RESOURCE_ATTRIBUTES', None)
        self.assertEqual(otel.child_env('mail', 'a' * 16)['OTEL_RESOURCE_ATTRIBUTES'], f'team=ops,nobby.run_id={RUN},nobby.agent=mail,gen_ai.agent.name=mail')
        os.environ.pop('OTEL_RESOURCE_ATTRIBUTES')
        self.load(INVOCATION_ID=RUN, AGENT_TRACE_ID='c' * 32)                  # another trace: nobby.run_id stays the invocation ID, which the telemetry proxy checks
        env = otel.child_env('mail', 'a' * 16)
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'], f'nobby.run_id={RUN},nobby.agent=mail,gen_ai.agent.name=mail'); self.assertTrue(env['TRACEPARENT'].startswith('00-' + 'c' * 32))

    def test_an_otlp_exporter_setting_already_in_the_environment_leaves_the_protocol_and_the_address_to_the_owner(self):
        self.load(INVOCATION_ID=RUN, OTEL_EXPORTER_OTLP_PROTOCOL='http/protobuf')
        env = otel.child_env('mail', 'a' * 16)
        self.assertNotIn('OTEL_EXPORTER_OTLP_PROTOCOL', env); self.assertNotIn('OTEL_EXPORTER_OTLP_ENDPOINT', env)

    def test_nobby_otel_off_gives_the_child_nothing(self):
        self.load(INVOCATION_ID=RUN, NOBBY_OTEL='off')
        self.assertEqual(otel.child_env('mail', 'a' * 16), {})

class Cli(Base):
    def cli(self, *argv):
        self.err = io.StringIO()
        return agent_command.record(list(argv), err=self.err)

    def test_values_read_as_numbers_and_true_or_false_and_otherwise_as_text(self):
        self.assertEqual(agent_command.values(['n=14', 'f=0.5', 'neg=-2', 'yes=true', 'no=false', 't=nothing new', 'e=', 'v=1.2.3', 'a.b=x=y']),
                         {'n': 14, 'f': 0.5, 'neg': -2, 'yes': True, 'no': False, 't': 'nothing new', 'e': '', 'v': '1.2.3', 'a.b': 'x=y'})
        for bad in ('novalue', '=x', '1n=2', 'a b=c'): self.assertIsNone(agent_command.values([bad]), bad)

    def test_note_records_one_moment_and_is_always_exit_0(self):
        self.load(NOBBY_AGENT='watcher')
        self.assertEqual(self.cli('note', 'skipped', 'reason=nothing-new', 'n=2'), 0)
        span, = self.sent
        a = attrs(span)
        self.assertEqual((span['name'], a['reason'], a['n'], a['agent'], a['call']), ('skipped', 'nothing-new', 2, 'watcher', 'note'))
        self.assertNotIn('parentSpanId', span)
        self.assertFalse(otel._root['registered'])      # the command is not the run: it sends no root

    def test_where_the_harness_sends_the_run_span_note_and_step_name_it_as_parent(self):
        self.load(INVOCATION_ID=RUN, NOBBY_RUN_SPAN='1')
        self.assertEqual(self.cli('note', 'skipped'), 0)
        self.assertEqual(self.cli('step', 'fetch', '--', '/bin/true'), 0)
        self.assertEqual([(s['traceId'], s['parentSpanId']) for s in self.sent], [(RUN, RUN[:16])] * 2)
        self.load(INVOCATION_ID=RUN)                                                   # no run span is sent for this run
        self.assertEqual(self.cli('note', 'skipped'), 0)
        self.assertNotIn('parentSpanId', self.sent[0])

    def test_step_runs_the_command_and_exits_as_it_did(self):
        self.assertEqual(self.cli('step', 'fetch', 'size=3', '--', '/bin/sh', '-c', 'exit 3'), 3)
        self.assertEqual(self.cli('step', 'fetch', '--', '/bin/true'), 0)
        bad, good = self.sent
        a = attrs(bad)
        self.assertEqual((bad['name'], a['size'], a['exit_status'], a['ok'], a['error.type'], a['step']), ('fetch', 3, 3, False, 'exit_3', 'fetch'))
        self.assertEqual((attrs(good)['exit_status'], attrs(good)['ok']), (0, True))
        self.assertFalse(otel._root['registered'])

    def test_step_takes_the_kind_of_work_as_a_value_named_operation(self):
        self.assertEqual(self.cli('step', 'mailbox', 'operation=retrieval', '--', '/bin/true'), 0)
        span, = self.sent; a = attrs(span)
        self.assertEqual((span['name'], a['gen_ai.operation.name'], a['step']), ('retrieval mailbox', 'retrieval', 'mailbox'))

    def test_step_gives_the_command_the_trace_and_itself_as_the_span_to_belong_under(self):
        self.load(INVOCATION_ID=RUN)
        with tempfile.TemporaryDirectory() as t:
            out = os.path.join(t, 'env')
            self.assertEqual(self.cli('step', 'outer', '--', '/bin/sh', '-c', f'echo "$AGENT_TRACE_ID $AGENT_PARENT_SPAN" > {out}'), 0)
            with open(out) as f: trace, parent = f.read().split()
        self.assertEqual((trace, parent), (RUN, self.sent[0]['spanId']))

    def test_a_command_that_is_not_there_is_127_and_recorded(self):
        self.assertEqual(self.cli('step', 'fetch', '--', '/nonexistent/program'), 127)
        self.assertEqual((attrs(self.sent[0])['error.type'], attrs(self.sent[0])['exit_status']), ('not_found', 127))

    def test_a_command_that_cannot_be_run_is_126(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertEqual(self.cli('step', 'fetch', '--', f.name), 126)
        self.assertEqual(attrs(self.sent[0])['error.type'], 'cannot_run')

    def test_a_command_line_that_is_wrong_is_exit_2_and_nothing_is_run_or_recorded(self):
        for argv in ((), ('note',), ('note', ''), ('step', 'x'), ('step', 'x', '--'), ('step', 'x', 'k', '--', '/bin/true'),
                     ('note', 'x', 'novalue'), ('other', 'x'), ('step', 'x', '/bin/true')):
            self.assertEqual(self.cli(*argv), 2, argv)
            self.assertIn('nobby-agent step NAME', self.err.getvalue())
        self.assertEqual(self.sent, [])

class Collector:
    """An OTLP/HTTP collector on 127.0.0.1 that keeps the spans it is sent."""
    def __init__(self):
        spans = self.spans = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                for r in body['resourceSpans']:
                    for s in r['scopeSpans']: spans.extend(s['spans'])
                self.send_response(200); self.end_headers(); self.wfile.write(b'{}')
            def log_message(self, *a): pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/v1/traces'
    def close(self): self.server.shutdown(); self.server.server_close()

@unittest.skipUnless(os.path.exists('/usr/bin/python3'), 'the command runs /usr/bin/python3')
class AsAnAgentRunsIt(unittest.TestCase):
    def setUp(self):
        self.collector = Collector()
        self.env = {k: v for k, v in os.environ.items() if k not in VARS}
        self.env.update(PYTHONPATH=REPO, NOBBY_OTEL_ENDPOINT=self.collector.url, INVOCATION_ID=RUN, NOBBY_AGENT='watcher')
    def tearDown(self): self.collector.close()
    def run_it(self, *argv, **more): return subprocess.run([COMMAND, *argv], env=self.env, capture_output=True, text=True, timeout=60, **more)
    def by_name(self): return {s['name']: s for s in self.collector.spans}

    def test_a_note_from_a_shell_reaches_the_collector_in_the_runs_trace(self):
        r = self.run_it('note', 'skipped', 'reason=nothing-new')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
        span, = self.collector.spans
        self.assertEqual((span['traceId'], attrs(span)['agent'], attrs(span)['reason']), (RUN, 'watcher', 'nothing-new'))

    def test_step_passes_output_and_exit_status_through_and_records_them(self):
        r = self.run_it('step', 'fetch', '--', '/bin/sh', '-c', 'echo out; echo err >&2; exit 3')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, 'out\n', 'err\n'))
        self.assertEqual(attrs(self.collector.spans[0])['error.type'], 'exit_3')

    def test_what_the_command_records_itself_goes_under_the_step_in_one_trace(self):
        agent = ('import sys; sys.path.insert(0, sys.argv[1])\nfrom nobby_harness import otel\n'
                 'with otel.step("inside", n=1): otel.note("moment")\n')
        r = self.run_it('step', 'outer', '--', '/bin/sh', '-c', f'"{COMMAND}" note from-shell && /usr/bin/python3 -P -c \'{agent}\' "{REPO}"')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        s = self.by_name()
        self.assertEqual(sorted(s), ['from-shell', 'inside', 'invoke_agent watcher', 'moment', 'outer'])
        self.assertEqual({x['traceId'] for x in s.values()}, {RUN})
        self.assertNotIn('parentSpanId', s['outer'])
        self.assertEqual(s['from-shell']['parentSpanId'], s['outer']['spanId'])
        self.assertEqual(s['invoke_agent watcher']['parentSpanId'], s['outer']['spanId'])
        self.assertEqual(s['inside']['parentSpanId'], s['invoke_agent watcher']['spanId'])
        self.assertEqual(s['moment']['parentSpanId'], s['inside']['spanId'])

    def test_where_the_harness_sends_the_run_span_a_shell_step_and_a_python_process_under_it_send_no_root(self):
        self.env['NOBBY_RUN_SPAN'] = '1'
        agent = ('import sys; sys.path.insert(0, sys.argv[1])\nfrom nobby_harness import otel\n'
                 'with otel.step("inside", n=1): otel.note("moment")\n')
        r = self.run_it('step', 'outer', '--', '/bin/sh', '-c', f'"{COMMAND}" note from-shell && /usr/bin/python3 -P -c \'{agent}\' "{REPO}"')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        s = self.by_name()
        self.assertEqual(sorted(s), ['from-shell', 'inside', 'moment', 'outer'])
        self.assertEqual({x['traceId'] for x in s.values()}, {RUN})
        self.assertEqual(s['outer']['parentSpanId'], RUN[:16])
        self.assertEqual((s['from-shell']['parentSpanId'], s['inside']['parentSpanId']), (s['outer']['spanId'],) * 2)
        self.assertEqual(s['moment']['parentSpanId'], s['inside']['spanId'])

    def test_a_signal_sent_to_the_command_reaches_what_it_runs_and_the_step_is_still_recorded(self):
        p = subprocess.Popen([COMMAND, 'step', 'wait', '--', '/bin/sleep', '60'], env=self.env)
        for _ in range(100):                    # until the sleep is there to be signalled
            if subprocess.run(['pgrep', '-P', str(p.pid)], capture_output=True).stdout.strip(): break
            time.sleep(0.05)
        time.sleep(0.2); p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=30), 128 + signal.SIGTERM)
        a = attrs(self.collector.spans[0])
        self.assertEqual((a['error.type'], a['exit_status'], a['ok']), ('signal_15', 143, False))

    def test_with_no_collector_the_command_still_runs_and_exits_as_it_did(self):
        self.collector.close()
        self.collector = Collector(); self.env['NOBBY_OTEL_ENDPOINT'] = 'http://127.0.0.1:9/v1/traces'
        r = self.run_it('step', 'fetch', '--', '/bin/sh', '-c', 'echo out; exit 4')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (4, 'out\n', ''))
        self.assertEqual(self.run_it('note', 'x').returncode, 0)

    def test_switched_off_nothing_is_sent_and_the_command_still_runs(self):
        self.env['NOBBY_OTEL'] = 'off'
        self.assertEqual(self.run_it('step', 'fetch', '--', '/bin/sh', '-c', 'exit 5').returncode, 5)
        self.assertEqual(self.collector.spans, [])

if __name__ == '__main__':
    unittest.main()
