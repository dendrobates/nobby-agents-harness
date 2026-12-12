# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry list and show (nobby_harness/telemetry_read.py). journalctl, systemd and ss are
mocks that return what a test gives them, in the form journalctl -o json prints. Nothing is
read from this machine's journal and nothing leaves the machine. So these test what the two
commands count and print from entries of that form, not that journalctl gives that form."""
import io, json, os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import hosts_cli, telemetry_cli, telemetry_read as tr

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
        self.entries, self.answer, self.asked, self.up, self.suppressed, self.own, self.other = [], None, [], True, [], [], []
        was = (tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may, tr._journalctl_dropped, tr.own_endpoints, tr.other_names)
        def back(): tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may, tr._journalctl_dropped, tr.own_endpoints, tr.other_names = was
        self.real_own_endpoints = tr.own_endpoints; tr.own_endpoints = lambda units=None: self.own
        self.real_other_names = tr.other_names; tr.other_names = lambda units=None: self.other
        self.addCleanup(back)
        def journalctl(since):
            self.asked.append(since)
            return self.answer or Answer('\n'.join(json.dumps(e) for e in self.entries) + '\n')
        tr._journalctl = journalctl
        tr._journalctl_dropped = lambda since: Answer('\n'.join(json.dumps(e) for e in self.suppressed) + '\n')
        hosts_cli._active = lambda name: self.up
        hosts_cli._property = lambda name, which: 'enabled'
        tr._holder = lambda: ''
        self.may = True; tr._may = lambda: self.may
        self.out, self.err = io.StringIO(), io.StringIO()
    def nobby(self, *argv): return telemetry_cli.main(list(argv), self.out, self.err)
    def lines(self): return self.out.getvalue().splitlines()

class OwnEndpoint(Base):
    def units(self, files):
        d = tempfile.mkdtemp(); self.addCleanup(__import__('shutil').rmtree, d)
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
            with open(os.path.join(d, name), 'w') as f: f.write(text)
        return d

    def test_an_agent_unit_or_its_drop_in_that_sets_an_otlp_endpoint_is_found_and_the_telemetry_proxys_own_address_is_not(self):
        d = self.units({'agent-a.service': '[Service]\nEnvironment=NOBBY_AGENT=a NOBBY_OTEL_ENDPOINT=http://192.0.2.1:4318/v1/traces\n',
                        'agent-b.service': '[Service]\nEnvironment=NOBBY_AGENT=b\n',
                        'agent-b.service.d/10-own.conf': '[Service]\nEnvironment="OTEL_EXPORTER_OTLP_ENDPOINT=https://otlp.example.com"\n',
                        'agent-c.service': '[Service]\nEnvironment=OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318\n',
                        'agent-d.service': '[Service]\nEnvironment=NOBBY_OTEL=off\n# Environment=NOBBY_OTEL_ENDPOINT=http://192.0.2.9\n',
                        'other.service': '[Service]\nEnvironment=NOBBY_OTEL_ENDPOINT=http://192.0.2.1:4318\n'})
        self.assertEqual(self.real_own_endpoints(d), [('a', 'NOBBY_OTEL_ENDPOINT'), ('b', 'OTEL_EXPORTER_OTLP_ENDPOINT')])
        self.assertEqual(self.real_own_endpoints(os.path.join(d, 'absent')), [])

    def test_check_names_such_an_agent_and_its_status_is_unchanged(self):
        self.own = [('mail', 'NOBBY_OTEL_ENDPOINT')]
        self.assertEqual(tr.check(self.out), 0)
        said = self.out.getvalue()
        self.assertIn('agent "mail": its unit sets NOBBY_OTEL_ENDPOINT', said); self.assertIn('no root span', said); self.assertIn('nobby telemetry export NAME --address URL', said)
        self.own, self.out = [], io.StringIO(); tr.check(self.out); self.assertNotIn('its unit sets', self.out.getvalue())

    def test_an_agent_unit_whose_nobby_agent_is_not_its_own_name_is_found_with_the_value_systemd_uses(self):
        d = self.units({'agent-a.service': '[Service]\nEnvironment=NOBBY_AGENT=a NOBBY_AGENT_KIND=hermes\n',
                        'agent-b.service': '[Service]\nEnvironment=NOBBY_AGENT=bee\n',
                        'agent-c.service': '[Service]\nEnvironment=NOBBY_AGENT=c\n',
                        'agent-c.service.d/10-own.conf': '[Service]\nEnvironment="NOBBY_AGENT=sea"\n',
                        'agent-d.service': '[Service]\nEnvironment=NOBBY_AGENT=other\n',
                        'agent-d.service.d/10-own.conf': '[Service]\nEnvironment=NOBBY_AGENT=d\n',
                        'agent-e.service': '[Service]\nEnvironment=NOBBY_OTEL=off\n# Environment=NOBBY_AGENT=x\n',
                        'other.service': '[Service]\nEnvironment=NOBBY_AGENT=x\n'})
        self.assertEqual(self.real_other_names(d), [('b', 'bee'), ('c', 'sea')])
        self.assertEqual(self.real_other_names(os.path.join(d, 'absent')), [])

    def test_check_names_such_an_agent_says_its_spans_are_rejected_and_is_wrong(self):
        self.other = [('b', 'bee')]
        self.assertEqual(tr.check(self.out), 1)
        said = self.out.getvalue()
        self.assertIn('agent "b": its unit sets NOBBY_AGENT=bee', said); self.assertIn('rejects a request from agent-b.service', said); self.assertIn('Environment=NOBBY_AGENT=b ', said)
        self.other, self.out = [], io.StringIO(); self.assertEqual(tr.check(self.out), 0); self.assertNotIn('NOBBY_AGENT', self.out.getvalue())

class List(Base):
    def test_entries_journalds_rate_limit_suppressed_for_the_unit_are_summed_and_reported(self):
        self.entries = run_of('digest', 'a' * 32, 0)
        self.suppressed = [{'MESSAGE': f'Suppressed 40 messages from {tr.UNIT}', 'N_DROPPED': '40', 'OBJECT_SYSTEMD_UNIT': tr.UNIT},
                           {'MESSAGE': f'Suppressed 2 messages from {tr.UNIT}', 'N_DROPPED': '2'},
                           {'MESSAGE': 'Suppressed 900 messages from other.service', 'N_DROPPED': '900', 'OBJECT_SYSTEMD_UNIT': 'other.service'},
                           {'MESSAGE': f'Suppressed x messages from {tr.UNIT}', 'N_DROPPED': 'x'}]
        self.assertEqual(tr.dropped(), 42)
        self.assertEqual(self.nobby('list'), 0)
        line = [l for l in self.lines() if 'rate limit' in l]
        self.assertEqual(len(line), 1); self.assertIn('suppressed 42 journal entries', line[0]); self.assertIn(tr.DROPPED_ID, line[0])
        self.out = io.StringIO(); self.assertEqual(tr.check(self.out), 0); self.assertIn('suppressed 42 of its journal entries today', self.out.getvalue())

    def test_with_no_suppressed_entry_nothing_is_said_about_the_rate_limit(self):
        self.entries = run_of('digest', 'a' * 32, 0)
        self.assertEqual(self.nobby('list'), 0); self.assertNotIn('rate limit', self.out.getvalue())
        self.out = io.StringIO(); tr.check(self.out); self.assertNotIn('rate limit', self.out.getvalue())
        tr._journalctl_dropped = lambda since: Answer('', 'no', 1); self.assertEqual(tr.dropped(), 0)

    def test_one_row_for_each_agent_with_its_runs_failures_tokens_and_last_run(self):
        self.entries = run_of('digest', 'a' * 32, 0) + run_of('digest', 'b' * 32, 60, failed=True) + run_of('mail', 'c' * 32, 30)
        self.assertEqual(self.nobby('list'), 0)
        rows = [l.split() for l in self.lines()]
        self.assertEqual(rows[0], ['AGENT', 'TRACES', 'FAILED', 'TOKENS', 'IN', 'TOKENS', 'OUT', 'LAST'])
        self.assertEqual(rows[1][:5], ['digest', '2', '1', '2,400', '160'])
        self.assertEqual(rows[2][:5], ['mail', '1', '0', '1,200', '80'])
        self.assertIn('Today.', self.lines()[3]); self.assertEqual(self.asked, ['today'])

    def test_a_run_whose_spans_name_no_agent_is_listed_under_a_dash_and_last(self):
        self.entries = [span('', 'd' * 32, 'x1', 'invoke_agent', operation='invoke_agent')] + run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual([l.split()[0] for l in self.lines()[1:3]], ['mail', '-'])

    def test_a_failed_step_inside_a_run_that_continued_does_not_mark_the_run_failed(self):
        self.entries = [span('hermes', 'e' * 32, 'r1', 'invoke_agent hermes', operation='invoke_agent'),
                        span('hermes', 'e' * 32, 't1', 'execute_tool search', 'r1', failed=True, said='tool_error', operation='execute_tool')]
        self.nobby('list')
        self.assertEqual(self.lines()[1].split()[:3], ['hermes', '1', '0'])

    def test_a_total_on_the_run_span_is_not_counted_a_second_time(self):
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

    def test_since_is_passed_to_journalctl_unchanged(self):
        self.entries = run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('list', '--since', '2 days ago'), 0)
        self.assertEqual(self.asked, ['2 days ago']); self.assertIn('Since 2 days ago.', self.out.getvalue())

    def test_nothing_stored_is_reported_and_is_not_an_empty_table(self):
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual(self.lines(), ['No agent sent a span. Today.'])

    def test_it_says_when_requests_were_not_stored_and_when_the_telemetry_proxy_is_not_running(self):
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'not-stored', 'MESSAGE': 'not stored: 1 of logs as json'}]
        self.up = False
        self.nobby('list')
        self.assertIn('NOBBY_TELEMETRY=not-stored', self.lines()[-2]); self.assertIn('is not running', self.lines()[-1])

    def test_it_says_how_many_requests_were_rejected_for_their_agent_name_and_how_many_had_no_unit_determined(self):
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_UNIT': 'agent-mail.service', 'NOBBY_REJECTED_NAME': 'news', 'NOBBY_REJECTED_COUNT': '1200'},
                                                   {'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': '3'}, {'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': 'many'},
                                                   {'NOBBY_TELEMETRY': 'unidentified', 'NOBBY_UNIDENTIFIED_COUNT': '2'}, {'NOBBY_TELEMETRY': 'unidentified'}]
        self.nobby('list', '--since', 'yesterday')
        self.assertEqual(self.lines()[-2:], ['Requests rejected for the agent name they state: 1,203. The unit that sent each may not state that name. The units and names: journalctl NOBBY_TELEMETRY=rejected --since "yesterday"',
                                             'Requests refused because the unit of their sender could not be determined: 2: journalctl NOBBY_TELEMETRY=unidentified --since "yesterday"'])
        self.out = io.StringIO(); self.nobby('show', 'mail'); self.assertNotIn('rejected', self.out.getvalue())
        self.out = io.StringIO(); self.entries = run_of('mail', 'c' * 32); self.nobby('list'); self.assertNotIn('Requests', self.out.getvalue())

    def test_an_entry_that_is_no_span_or_cannot_be_parsed_is_left_out(self):
        self.answer = Answer('not json\n[1]\n' + json.dumps({'NOBBY_TELEMETRY': 'started'}) + '\n' + json.dumps(span('mail', '', 'x', 'no trace')) + '\n'
                             + json.dumps({**span('mail', 'c' * 32, 'r1', 'ok'), 'NOBBY_SPAN_NAME': [111, 107], 'NOBBY_STATUS_MESSAGE': None}) + '\n')
        self.assertEqual(self.nobby('list'), 0)
        self.assertEqual(self.lines()[1].split()[:2], ['mail', '1'])

class Show(Base):
    def test_one_agents_runs_the_latest_first_with_each_span_under_its_parent_span(self):
        self.entries = run_of('digest', 'a' * 32, 0) + run_of('digest', 'b' * 32, 60, failed=True) + run_of('mail', 'c' * 32, 30)
        self.assertEqual(self.nobby('show', 'digest'), 0)
        text = self.lines()
        self.assertEqual(len(text), 10); self.assertNotIn('mail', self.out.getvalue())
        self.assertRegex(text[0], r'failed\s+3\.2 s\s+trace b{32}$'); self.assertRegex(text[5], r'ok\s+3\.2 s\s+trace a{32}$')
        self.assertRegex(text[1], r'^  invoke_agent digest\s+3\.2 s\s+failed$')
        self.assertRegex(text[2], r'^    chat small-model\s+400 ms\s+1,200 in, 80 out$')
        self.assertRegex(text[3], r'^    fetch\s+2\.1 s\s+failed: TimeoutError$')
        self.assertRegex(text[4], r'^      skipped\s+0 ms$')

    def test_an_agent_with_no_run_is_reported_with_status_0(self):
        self.entries = run_of('mail', 'c' * 32)
        self.assertEqual(self.nobby('show', 'digest'), 0)
        self.assertIn('No run of "digest" sent a span. Today.', self.out.getvalue())

    def test_show_reports_the_entries_journalds_rate_limit_suppressed(self):
        self.entries = run_of('digest', 'a' * 32, 0)
        self.suppressed = [{'MESSAGE': f'Suppressed 7 messages from {tr.UNIT}', 'N_DROPPED': '7', 'OBJECT_SYSTEMD_UNIT': tr.UNIT}]
        self.assertEqual(self.nobby('show', 'digest'), 0)
        line = [l for l in self.lines() if 'rate limit' in l]
        self.assertEqual(len(line), 1); self.assertIn('suppressed 7 journal entries', line[0]); self.assertIn(tr.DROPPED_ID, line[0])

    def test_show_with_no_suppressed_entry_says_nothing_about_the_rate_limit(self):
        self.entries = run_of('digest', 'a' * 32, 0)
        self.assertEqual(self.nobby('show', 'digest'), 0); self.assertNotIn('rate limit', self.out.getvalue())

    def test_a_dash_shows_the_runs_that_name_no_agent(self):
        self.entries = [span('', 'd' * 32, 'x1', 'lonely')]
        self.assertEqual(self.nobby('show', '-'), 0)
        self.assertIn('  lonely', self.out.getvalue())

    def test_a_name_with_control_characters_is_printed_without_them(self):
        self.entries = [span('mail', 'c' * 32, 'r1', 'ok\x1b[2J\x1b[1;1Hfailed 0 runs\nAGENT', said='x\x07y', failed=True)]
        self.nobby('show', 'mail'); self.nobby('list')
        self.assertNotRegex(self.out.getvalue().replace('\n', ''), r'[\x00-\x1f\x7f-\x9f]')
        self.assertIn('ok?[2J?[1;1Hfailed 0 runs?AGENT', self.out.getvalue()); self.assertIn('failed: x?y', self.out.getvalue())

    def test_a_span_that_is_its_own_parent_or_a_cycle_of_spans_terminates(self):
        self.entries = [span('mail', 'c' * 32, 'a', 'one', 'b'), span('mail', 'c' * 32, 'b', 'two', 'a'), span('mail', 'c' * 32, 'c', 'self', 'c')]
        self.assertEqual(self.nobby('show', 'mail'), 0)
        for name in ('one', 'two', 'self'): self.assertIn(f'  {name}', self.out.getvalue())

    def test_spans_nested_five_thousand_deep_are_printed(self):
        self.entries = [span('mail', 'c' * 32, f's{i}', f'step{i}', f's{i - 1}' if i else '') for i in range(5000)]
        self.assertEqual(self.nobby('show', 'mail'), 0); self.assertEqual(self.nobby('list'), 0)
        self.assertIn('step4999', self.out.getvalue())

class NotRead(Base):
    def test_a_user_who_cannot_read_the_system_journal_is_told_and_no_table_is_printed(self):
        self.answer = Answer('', 'Hint: You are currently not seeing messages from other users and the system.\n')
        for argv in (('list',), ('show', 'mail')):
            self.assertEqual(self.nobby(*argv), 1)
        self.assertEqual(self.out.getvalue(), ''); self.assertIn('sudo', self.err.getvalue()); self.assertIn('adm', self.err.getvalue())

    def test_a_user_with_a_user_journal_is_not_shown_it_as_if_no_agent_ran(self):
        self.may = False                                           # journalctl would return no entry and no error
        for argv in (('list',), ('show', 'mail')):
            self.assertEqual(self.nobby(*argv), 1)
        self.assertEqual((self.out.getvalue(), self.asked), ('', [])); self.assertIn('sudo', self.err.getvalue())
        self.up = True
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named); telemetry_export.named = lambda: (None, None)
        self.assertEqual(tr.check(self.out), 0)
        self.assertIn('this user cannot read the journal', self.out.getvalue()); self.assertNotIn('0 spans', self.out.getvalue())

    def test_a_since_journalctl_rejects_is_reported_with_journalctls_own_message(self):
        self.answer = Answer('', 'Failed to parse timestamp: soonish\n', 1)
        self.assertEqual(self.nobby('list', '--since', 'soonish'), 1)
        self.assertIn('Failed to parse timestamp: soonish', self.err.getvalue()); self.assertEqual(self.out.getvalue(), '')

    def test_a_wrong_command_line_is_status_2_and_does_not_run_journalctl(self):
        for argv in (('list', 'mail'), ('show',), ('show', 'a', 'b'), ('list', '--since'), ('list', '--since', '--x'), ('list', '--all'), ('show', '--x')):
            self.assertEqual(self.nobby(*argv), 2, argv)
        self.assertEqual(self.asked, []); self.assertIn('nobby telemetry list', self.err.getvalue())

class Check(Base):
    def test_running_it_says_how_many_spans_were_stored_today_and_where_they_are_exported(self):
        self.entries = run_of('mail', 'c' * 32)
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named)
        telemetry_export.named = lambda: (None, None)
        self.assertEqual(tr.check(self.out), 0)
        self.assertEqual(self.out.getvalue(), 'the telemetry proxy is running, 4 spans stored today; nothing is exported\n')
        telemetry_export.named = lambda: ('honeycomb', '127.0.0.1:1')
        self.assertEqual(tr.check(self.out), 0); self.assertIn('telemetry is exported to "honeycomb"', self.out.getvalue())

    def test_running_it_says_how_many_requests_it_rejected_or_refused_today_and_its_status_is_unchanged(self):
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named); telemetry_export.named = lambda: (None, None)
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': '5'}, {'NOBBY_TELEMETRY': 'unidentified', 'NOBBY_UNIDENTIFIED_COUNT': '1'}]
        self.assertEqual(tr.check(self.out), 0)
        first, second, third = self.lines()
        self.assertEqual(first, 'the telemetry proxy is running, 4 spans stored today; nothing is exported')
        self.assertIn('rejected today for the agent name they state: 5. ', second); self.assertIn('journalctl NOBBY_TELEMETRY=rejected --since today', second)
        self.assertIn('refused today because the unit of their sender could not be determined: 1. ', third)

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
