# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry list and show (nobby_harness/telemetry_read.py). journalctl, systemd and ss are
stand-ins that answer what a test gives them, in the form journalctl -o json prints. Nothing is
read from this machine's journal and nothing leaves the machine. So these prove what the two
commands count and print from entries of that form, not that journalctl gives that form."""
import io, json, os, sys, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import hosts_cli, telemetry_feature, telemetry_read as tr

DAY = 1796000000 * 10**9           # a time in nanoseconds; the tests only compare times

class Answer:
    def __init__(self, stdout='', stderr='', returncode=0): self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

def span(agent, trace, id_, name, parent='', at=0, ms=100, failed=False, said='', operation='', tin=None, tout=None, error_type=''):
    e = {'NOBBY_TELEMETRY': 'span', 'NOBBY_AGENT': agent, 'NOBBY_TRACE_ID': trace, 'NOBBY_SPAN_ID': id_, 'NOBBY_PARENT_SPAN_ID': parent,
         'NOBBY_SPAN_NAME': name, 'NOBBY_START_NS': str(DAY + at * 10**9), 'NOBBY_END_NS': str(DAY + at * 10**9 + ms * 10**6),
         'NOBBY_STATUS': 'error' if failed else 'unset', 'NOBBY_STATUS_MESSAGE': said, '_SYSTEMD_UNIT': tr.UNIT}
    if operation: e['SPAN_GEN_AI_OPERATION_NAME'] = operation
    if tin is not None: e['SPAN_GEN_AI_USAGE_INPUT_TOKENS'] = str(tin)
    if tout is not None: e['SPAN_GEN_AI_USAGE_OUTPUT_TOKENS'] = str(tout)
    if error_type: e['SPAN_ERROR_TYPE'] = error_type
    return e

def run_of(agent, trace, at=0, failed=False):
    """A run as a Python agent sends it: the run's span, a model call, a step and a note."""
    return [span(agent, trace, 'c1', 'chat small-model', 'r1', at, 400, operation='chat', tin=1200, tout=80),
            span(agent, trace, 's1', 'fetch', 'r1', at + 1, 2100, failed=failed, error_type='TimeoutError' if failed else ''),
            span(agent, trace, 'n1', 'skipped', 's1', at + 2, 0),
            span(agent, trace, 'r1', f'invoke_agent {agent}', '', at, 3200, failed=failed, operation='invoke_agent')]

class Base(unittest.TestCase):
    def setUp(self):
        self.entries, self.answer, self.asked, self.up = [], None, [], True
        was = (tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may)
        def back(): tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may = was
        self.addCleanup(back)
        def journalctl(since):
            self.asked.append(since)
            return self.answer or Answer('\n'.join(json.dumps(e) for e in self.entries) + '\n')
        tr._journalctl = journalctl
        hosts_cli._active = lambda name: self.up
        hosts_cli._property = lambda name, which: 'enabled'
        tr._holder = lambda: ''
        self.may = True; tr._may = lambda: self.may
        self.out, self.err = io.StringIO(), io.StringIO()
    def nobby(self, *argv): return telemetry_feature.main(list(argv), self.out, self.err)
    def lines(self): return self.out.getvalue().splitlines()

class List(Base):
    def test_one_row_for_each_agent_with_its_runs_failures_tokens_and_last_run(self):
        self.entries = run_of('digest', 'a' * 32, 0) + run_of('digest', 'b' * 32, 60, failed=True) + run_of('mail', 'c' * 32, 30)
        self.assertEqual(self.nobby('list'), 0)
        rows = [l.split() for l in self.lines()]
        self.assertEqual(rows[0], ['AGENT', 'RUNS', 'FAILED', 'TOKENS', 'IN', 'TOKENS', 'OUT', 'LAST'])
        self.assertEqual(rows[1][:5], ['digest', '2', '1', '2,400', '160'])
        self.assertEqual(rows[2][:5], ['mail', '1', '0', '1,200', '80'])
        self.assertIn('Today.', self.lines()[3]); self.assertEqual(self.asked, ['today'])

    def test_a_run_whose_spans_name_no_agent_is_listed_under_a_dash_and_last(self):
        self.entries = [span('', 'd' * 32, 'x1', 'invoke_agent', operation='invoke_agent')] + run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual([l.split()[0] for l in self.lines()[1:3]], ['mail', '-'])

    def test_a_failed_step_inside_a_run_that_went_on_does_not_make_the_run_failed(self):
        self.entries = [span('hermes', 'e' * 32, 'r1', 'invoke_agent hermes', operation='invoke_agent'),
                        span('hermes', 'e' * 32, 't1', 'execute_tool search', 'r1', failed=True, said='tool_error', operation='execute_tool')]
        self.nobby('list')
        self.assertEqual(self.lines()[1].split()[:3], ['hermes', '1', '0'])

    def test_a_total_on_the_runs_own_span_is_not_counted_a_second_time(self):
        self.entries = [span('hermes', 'e' * 32, 'r1', 'invoke_agent hermes', operation='invoke_agent', tin=500, tout=50),
                        span('hermes', 'e' * 32, 'c1', 'chat m', 'r1', operation='chat', tin=500, tout=50)]
        self.nobby('list')
        self.assertEqual(self.lines()[1].split()[3:5], ['500', '50'])

    def test_a_span_sent_twice_is_one_span(self):
        self.entries = run_of('mail', 'c' * 32) + run_of('mail', 'c' * 32)
        self.nobby('list')
        self.assertEqual(self.lines()[1].split()[:5], ['mail', '1', '0', '1,200', '80'])

    def test_steps_with_no_span_for_the_run_are_still_one_run(self):
        self.entries = [span('shell', 'f' * 32, 's1', 'fetch'), span('shell', 'f' * 32, 's2', 'send', failed=True)]
        self.nobby('list')
        self.assertEqual(self.lines()[1].split()[:3], ['shell', '1', '1'])

    def test_since_is_handed_to_the_journal_as_it_was_typed(self):
        self.entries = run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('list', '--since', '2 days ago'), 0)
        self.assertEqual(self.asked, ['2 days ago']); self.assertIn('Since 2 days ago.', self.out.getvalue())

    def test_nothing_kept_is_said_and_is_not_an_empty_table(self):
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual(self.lines(), ['No agent sent a span. Today.'])

    def test_it_says_when_requests_were_not_kept_and_when_the_telemetry_proxy_does_not_run(self):
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'not-kept', 'MESSAGE': 'not kept on this machine: 1 of logs as json'}]
        self.up = False
        self.nobby('list')
        self.assertIn('NOBBY_TELEMETRY=not-kept', self.lines()[-2]); self.assertIn('is not running', self.lines()[-1])

    def test_an_entry_that_is_no_span_or_does_not_read_is_left_out(self):
        self.answer = Answer('not json\n[1]\n' + json.dumps({'NOBBY_TELEMETRY': 'started'}) + '\n' + json.dumps(span('mail', '', 'x', 'no trace')) + '\n'
                             + json.dumps({**span('mail', 'c' * 32, 'r1', 'ok'), 'NOBBY_SPAN_NAME': [111, 107], 'NOBBY_STATUS_MESSAGE': None}) + '\n')
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual(self.lines()[1].split()[:2], ['mail', '1'])

class Show(Base):
    def test_one_agents_runs_the_latest_first_with_each_span_under_the_span_it_is_inside(self):
        self.entries = run_of('digest', 'a' * 32, 0) + run_of('digest', 'b' * 32, 60, failed=True) + run_of('mail', 'c' * 32, 30)
        self.assertEqual(self.nobby('show', 'digest'), 0)
        text = self.lines()
        self.assertEqual(len(text), 10); self.assertNotIn('mail', self.out.getvalue())
        self.assertRegex(text[0], r'failed\s+3\.2 s\s+trace b{32}$'); self.assertRegex(text[5], r'ok\s+3\.2 s\s+trace a{32}$')
        self.assertRegex(text[1], r'^  invoke_agent digest\s+3\.2 s\s+failed$')
        self.assertRegex(text[2], r'^    chat small-model\s+400 ms\s+1,200 in, 80 out$')
        self.assertRegex(text[3], r'^    fetch\s+2\.1 s\s+failed: TimeoutError$')
        self.assertRegex(text[4], r'^      skipped\s+0 ms$')

    def test_an_agent_with_no_run_is_said_with_status_0(self):
        self.entries = run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('show', 'digest'), 0)
        self.assertIn('No run of "digest" sent a span. Today.', self.out.getvalue())

    def test_a_dash_shows_the_runs_that_name_no_agent(self):
        self.entries = [span('', 'd' * 32, 'x1', 'lonely')]
        self.assertEqual(self.nobby('show', '-'), 0)
        self.assertIn('  lonely', self.out.getvalue())

    def test_a_name_with_control_characters_is_printed_without_them(self):
        self.entries = [span('mail', 'c' * 32, 'r1', 'ok\x1b[2J\x1b[1;1Hfailed 0 runs\nAGENT', said='x\x07y', failed=True)]
        self.nobby('show', 'mail'); self.nobby('list')
        self.assertNotRegex(self.out.getvalue().replace('\n', ''), r'[\x00-\x1f\x7f-\x9f]')
        self.assertIn('ok?[2J?[1;1Hfailed 0 runs?AGENT', self.out.getvalue()); self.assertIn('failed: x?y', self.out.getvalue())

    def test_a_span_that_names_itself_or_a_ring_of_spans_ends(self):
        self.entries = [span('mail', 'c' * 32, 'a', 'one', 'b'), span('mail', 'c' * 32, 'b', 'two', 'a'), span('mail', 'c' * 32, 'c', 'self', 'c')]
        self.assertEqual(self.nobby('show', 'mail'), 0)
        for name in ('one', 'two', 'self'): self.assertIn(f'  {name}', self.out.getvalue())

    def test_spans_nested_five_thousand_deep_are_printed(self):
        self.entries = [span('mail', 'c' * 32, f's{i}', f'step{i}', f's{i - 1}' if i else '') for i in range(5000)]
        self.assertEqual(self.nobby('show', 'mail'), 0); self.assertEqual(self.nobby('list'), 0)
        self.assertIn('step4999', self.out.getvalue())

class NotRead(Base):
    def test_a_user_who_cannot_read_the_systems_journal_is_told_and_no_table_is_printed(self):
        self.answer = Answer('', 'Hint: You are currently not seeing messages from other users and the system.\n')
        for argv in (('list',), ('show', 'mail')):
            self.assertEqual(self.nobby(*argv), 1)
        self.assertEqual(self.out.getvalue(), ''); self.assertIn('sudo', self.err.getvalue()); self.assertIn('adm', self.err.getvalue())

    def test_a_user_with_a_journal_of_their_own_is_not_shown_it_as_if_no_agent_ran(self):
        self.may = False                                           # journalctl would answer with no entry and no error
        for argv in (('list',), ('show', 'mail')):
            self.assertEqual(self.nobby(*argv), 1)
        self.assertEqual((self.out.getvalue(), self.asked), ('', [])); self.assertIn('sudo', self.err.getvalue())
        self.up = True
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named); telemetry_export.named = lambda: (None, None)
        self.assertEqual(tr.check(self.out), 0)
        self.assertIn('the journal is not read by this user', self.out.getvalue()); self.assertNotIn('0 spans', self.out.getvalue())

    def test_a_since_the_journal_does_not_take_is_said_in_the_journals_own_words(self):
        self.answer = Answer('', 'Failed to parse timestamp: soonish\n', 1)
        self.assertEqual(self.nobby('list', '--since', 'soonish'), 1)
        self.assertIn('Failed to parse timestamp: soonish', self.err.getvalue()); self.assertEqual(self.out.getvalue(), '')

    def test_a_wrong_command_line_is_status_2_and_asks_the_journal_nothing(self):
        for argv in (('list', 'mail'), ('show',), ('show', 'a', 'b'), ('list', '--since'), ('list', '--since', '--x'), ('list', '--all'), ('show', '--x')):
            self.assertEqual(self.nobby(*argv), 2, argv)
        self.assertEqual(self.asked, []); self.assertIn('nobby telemetry list', self.err.getvalue())

class Check(Base):
    def test_running_it_says_how_many_spans_were_kept_today_and_where_they_are_sent_on_to(self):
        self.entries = run_of('mail', 'c' * 32)
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named)
        telemetry_export.named = lambda: (None, None)
        self.assertEqual(tr.check(self.out), 0)
        self.assertEqual(self.out.getvalue(), 'the telemetry proxy is running, 4 spans kept today; nothing is sent on\n')
        telemetry_export.named = lambda: ('honeycomb', '127.0.0.1:1')
        self.assertEqual(tr.check(self.out), 0); self.assertIn('telemetry is sent on to "honeycomb"', self.out.getvalue())

    def test_not_running_with_the_port_free_is_wrong_and_says_spans_are_dropped(self):
        self.up = False
        self.assertEqual(tr.check(self.out), 1); self.assertIn('every span agents send is dropped', self.out.getvalue())

    def test_not_running_because_another_program_has_the_port_is_not_wrong_and_names_it(self):
        self.up = False; tr._holder = lambda: 'otelcol'
        self.assertEqual(tr.check(self.out), 0); self.assertIn('held by otelcol', self.out.getvalue())

    def test_turned_off_by_the_owner_is_not_wrong(self):
        self.up = False; hosts_cli._property = lambda name, which: 'disabled'
        self.assertEqual(tr.check(self.out), 0); self.assertIn('turned off', self.out.getvalue())

if __name__ == '__main__':
    unittest.main()
