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
        self.agents = []
        self.entries, self.answer, self.asked, self.up, self.suppressed, self.own, self.other = [], None, [], True, [], [], []
        was = (tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may, tr._journalctl_dropped, tr.own_endpoints, tr.other_names)
        def back(): tr._journalctl, hosts_cli._active, hosts_cli._property, tr._holder, tr._may, tr._journalctl_dropped, tr.own_endpoints, tr.other_names = was
        self.real_own_endpoints = tr.own_endpoints; tr.own_endpoints = lambda units=None: self.own
        self.real_other_names = tr.other_names; tr.other_names = lambda units=None: self.other
        self.addCleanup(back)
        def journalctl(since, agent=None):
            self.asked.append(since); self.agents.append(agent)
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

    def test_which_spans_a_unit_leaves_is_read_from_the_last_assignment_of_nobby_otel_in_the_unit_and_its_drop_ins(self):
        d = self.units({'agent-a.service': '[Service]\nEnvironment=NOBBY_AGENT=a\n',
                        'agent-b.service': '[Service]\nEnvironment=NOBBY_AGENT=b NOBBY_OTEL=off\n',
                        'agent-c.service': '[Service]\nEnvironment="NOBBY_OTEL=harness"\n# Environment=NOBBY_OTEL=off\n',
                        'agent-d.service': '[Service]\nEnvironment=NOBBY_OTEL=off\n',
                        'agent-d.service.d/10-own.conf': '[Service]\nEnvironment=NOBBY_OTEL=harness\n',
                        'agent-e.service': '[Service]\nEnvironment=NOBBY_OTEL=off\n',
                        'agent-e.service.d/10-own.conf': '[Service]\nEnvironment=\nEnvironment=NOBBY_AGENT=e\n',
                        'agent-f.service': '[Service]\nEnvironment=NOBBY_OTEL=harness\n',
                        'agent-f.service.d/10-own.conf': '[Service]\nEnvironment=NOBBY_OTEL=on\n',
                        'agent-g.service': '[Service]\nEnvironment=X=NOBBY_OTEL=off NOBBY_OTEL=offline\n'})
        at = lambda name: os.path.join(d, name)
        self.assertEqual(tr.spans_of('a', d), ('all', None))
        self.assertEqual(tr.spans_of('b', d), ('none', at('agent-b.service')))
        self.assertEqual(tr.spans_of('c', d), ('harness', at('agent-c.service')))
        self.assertEqual(tr.spans_of('d', d), ('harness', at('agent-d.service.d/10-own.conf')))
        self.assertEqual(tr.spans_of('e', d), ('all', None))                                        # an empty Environment= removes the earlier assignments
        self.assertEqual(tr.spans_of('f', d), ('all', at('agent-f.service.d/10-own.conf')))         # a value that is neither: as unset, and the file is named
        self.assertEqual(tr.spans_of('g', d), ('all', at('agent-g.service')))
        self.assertEqual(tr.spans_of('absent', d), ('all', None))
        self.assertEqual(tr.limited_spans(d), [('b', 'none', at('agent-b.service')), ('c', 'harness', at('agent-c.service')), ('d', 'harness', at('agent-d.service.d/10-own.conf'))])
        self.assertEqual(tr.limited_spans(os.path.join(d, 'absent')), [])

    def test_check_names_each_agent_whose_unit_limits_its_spans_and_its_status_is_unchanged(self):
        was = tr.limited_spans; self.addCleanup(setattr, tr, 'limited_spans', was)
        tr.limited_spans = lambda units=None: []
        plain = io.StringIO(); status = tr.check(plain)
        tr.limited_spans = lambda units=None: [('mail', 'none', '/etc/systemd/system/agent-mail.service'), ('news', 'harness', '/etc/systemd/system/agent-news.service.d/10-own.conf')]
        self.assertEqual(tr.check(self.out), status)
        said = self.out.getvalue()
        self.assertTrue(said.startswith(plain.getvalue()))
        self.assertIn('agent "mail": /etc/systemd/system/agent-mail.service sets NOBBY_OTEL=off, so no span about this agent is sent', said)
        self.assertIn('nobby telemetry list and a backend do not have it. To send every span, remove the assignment.', said)
        self.assertIn('agent "news": /etc/systemd/system/agent-news.service.d/10-own.conf sets NOBBY_OTEL=harness, so the harness sends the run span', said)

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

    def test_a_span_whose_time_is_out_of_range_has_no_time_in_its_agents_row_and_every_agent_is_listed(self):
        for far in (10**30, -10**30, 10**400):                       # datetime.fromtimestamp() raises for the first two; the third is more than a float holds
            self.out = io.StringIO()
            odd = span('odd', 'd' * 32, 'r1', 'invoke_agent odd', operation='invoke_agent'); odd['NOBBY_START_NS'] = str(far); odd['NOBBY_END_NS'] = str(far)
            self.entries = run_of('digest', 'a' * 32, 0) + [odd] + run_of('mail', 'c' * 32, 30)
            self.assertEqual(self.nobby('list'), 0, far)
            rows = [l.split() for l in self.lines()]
            self.assertEqual([r[:5] for r in rows[1:4]], [['digest', '1', '0', '1,200', '80'], ['mail', '1', '0', '1,200', '80'], ['odd', '1', '0', '0', '0']])
            self.assertEqual(rows[3][5:], ['?']); self.assertNotEqual(rows[1][5:], ['?']); self.assertNotEqual(rows[2][5:], ['?'])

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
        self.assertEqual(self.lines()[-2:], ['Requests rejected for the agent name or an attribute of the harness they state: 1,203. The unit that sent each may not state it. The units and names: journalctl NOBBY_TELEMETRY=rejected --since "yesterday"',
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

    def test_a_span_whose_time_is_out_of_range_is_shown_with_no_time_and_no_duration_and_the_other_spans_with_theirs(self):
        for far in (10**30, -10**30, 10**400):
            self.out = io.StringIO()
            odd = span('digest', 'a' * 32, 'x1', 'far', 'r1'); odd['NOBBY_START_NS'] = str(far); odd['NOBBY_END_NS'] = str(far * 2)
            alone = span('digest', 'e' * 32, 'r1', 'invoke_agent digest', operation='invoke_agent'); alone['NOBBY_START_NS'] = alone['NOBBY_END_NS'] = str(far)
            self.entries = run_of('digest', 'a' * 32, 0) + [odd, alone]
            self.assertEqual(self.nobby('show', 'digest'), 0, far)
            text = self.out.getvalue()
            self.assertRegex(text, r'(?m)^\?  ok\s+(\?|0 ms)\s+trace e{32}$')              # a trace of that one span: no time
            self.assertRegex(text, r'(?m)^    chat small-model\s+400 ms\s+1,200 in, 80 out$'); self.assertRegex(text, r'(?m)^    far(    |$)')
            self.assertEqual(self.nobby('show', 'digest', '--json'), 0, far)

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
        self.addCleanup(setattr, telemetry_export, 'host_named', telemetry_export.host_named)
        telemetry_export.host_named = lambda: True
        self.assertEqual(tr.check(self.out), 0); self.assertIn('telemetry is exported to "honeycomb", with this machine\'s host name as host.name', self.out.getvalue())
        telemetry_export.host_named = lambda: False
        self.out = io.StringIO(); self.assertEqual(tr.check(self.out), 0); self.assertIn('telemetry is exported to "honeycomb", without host.name', self.out.getvalue())

    def test_running_it_says_how_many_requests_it_rejected_or_refused_today_and_its_status_is_unchanged(self):
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named); telemetry_export.named = lambda: (None, None)
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': '5'}, {'NOBBY_TELEMETRY': 'unidentified', 'NOBBY_UNIDENTIFIED_COUNT': '1'}]
        self.assertEqual(tr.check(self.out), 0)
        first, second, third = self.lines()
        self.assertEqual(first, 'the telemetry proxy is running, 4 spans stored today; nothing is exported')
        self.assertIn('rejected today for the agent name or an attribute of the harness they state: 5. ', second); self.assertIn('journalctl NOBBY_TELEMETRY=rejected --since today', second)
        self.assertIn('refused today because the unit of their sender could not be determined: 1. ', third)

    def test_running_it_says_how_many_connections_were_closed_on_the_socket_for_the_harnesss_spans_and_its_status_is_unchanged(self):
        from nobby_harness import telemetry_export
        self.addCleanup(setattr, telemetry_export, 'named', telemetry_export.named); telemetry_export.named = lambda: (None, None)
        self.entries = run_of('mail', 'c' * 32) + [{'NOBBY_TELEMETRY': 'not-admitted', 'NOBBY_NOT_ADMITTED_COUNT': '4'}, {'NOBBY_TELEMETRY': 'not-admitted', 'NOBBY_NOT_ADMITTED_COUNT': '3'}]
        self.assertEqual(tr.check(self.out), 0)
        first, second = self.lines()
        self.assertIn('closed today on /run/nobby-telemetry/harness.sock: 7. That socket admits root, nobby-key-proxy.service and nobby-host-proxy.service. ', second)
        self.assertIn('journalctl NOBBY_TELEMETRY=not-admitted --since today', second)
        self.out = io.StringIO(); self.assertEqual(self.nobby('list'), 0); self.assertNotIn('not-admitted', self.out.getvalue())

    def test_not_running_with_the_port_free_is_wrong_and_says_spans_are_dropped(self):
        self.up = False
        self.assertEqual(tr.check(self.out), 1); self.assertIn('every span agents send is dropped', self.out.getvalue())

    def test_not_running_because_another_program_has_the_port_is_not_wrong_and_names_it(self):
        self.up = False; tr._holder = lambda: 'otelcol'
        self.assertEqual(tr.check(self.out), 0); self.assertIn('held by otelcol', self.out.getvalue())

    def test_turned_off_by_the_owner_is_not_wrong(self):
        self.up = False; hosts_cli._property = lambda name, which: 'disabled'
        self.assertEqual(tr.check(self.out), 0); self.assertIn('turned off', self.out.getvalue())

SECRET = 'SECRET-MARKER-9c1e'       # a value that no output may contain

def run_span(agent, trace, at=0, failed=False, **more):
    """The run span as libexec/run-span sends it, with the fields the telemetry proxy stores for it."""
    e = span(agent, trace, trace[:16], f'invoke_agent {agent}', '', at, 3200, failed=failed, said='exit-code: exit status 2' if failed else '',
             operation='invoke_agent', error_type='exit-code' if failed else '')
    e.update({'NOBBY_SOURCE': 'harness', 'NOBBY_STATUS': 'error' if failed else 'ok', 'SPAN_NOBBY_MEMORY_PEAK': '1048576', 'SPAN_NOBBY_CPU_TIME': '0.25',
              'SPAN_NOBBY_RESTARTS': '0'})
    if failed: e['SPAN_PROCESS_EXIT_CODE'] = '2'
    e.update(more)
    return e

class Json(Base):
    def json(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        status = self.nobby('show', *argv, '--json')
        return status, json.loads(self.out.getvalue())

    def test_show_json_is_one_document_with_the_agents_traces_the_latest_first_and_each_span_with_its_times_and_status(self):
        t1, t2 = 'a' * 32, 'b' * 32
        step = span('digest', t2, 's1', 'fetch', t2[:16], 61, 2100, failed=True, said='timed out', error_type='TimeoutError', tin=10, tout=2); step['NOBBY_UNIT'] = 'agent-digest.service'
        self.entries = [run_span('digest', t1, 0), run_span('digest', t2, 60, failed=True), step, run_span('mail', 'c' * 32, 30)]
        status, d = self.json('digest')
        self.assertEqual((status, self.err.getvalue(), self.out.getvalue().count('\n')), (0, '', 1))
        self.assertEqual((d['schema'], d['command'], d['status']), (1, 'telemetry show', 'ok'))
        self.assertEqual({k: d['traces'][k] for k in ('status', 'since', 'truncated', 'limit')}, {'status': 'ok', 'since': '24 hours ago', 'truncated': False, 'limit': None})
        self.assertEqual((self.asked, self.agents), (['24 hours ago'], ['digest']))          # journalctl is asked for that agent's entries only
        self.assertEqual([t['trace_id'] for t in d['traces']['traces']], [t2, t1])
        failed = d['traces']['traces'][0]
        self.assertEqual((failed['failed'], failed['duration'], failed['tokens_in'], failed['tokens_out'], len(failed['spans'])), (True, 3200, 10, 2, 2))
        self.assertEqual(failed['spans'][0], {
            'span_id': t2[:16], 'parent_span_id': None, 'name': 'invoke_agent digest', 'started': '2026-11-30T00:54:20.000000000Z', 'ended': '2026-11-30T00:54:23.200000000Z',
            'status': 'error', 'message': 'exit-code: exit status 2', 'operation': 'invoke_agent', 'error_type': 'exit-code', 'tokens_in': None, 'tokens_out': None,
            'provenance': 'harness', 'sender': 'run_span', 'run': {'exit_code': 2, 'result': 'exit-code', 'memory_peak': 1048576, 'cpu_time': 250, 'restarts': 0, 'trigger': None},
            'server_address': None, 'server_port': None, 'run_id': None})
        self.assertEqual({k: failed['spans'][1][k] for k in ('parent_span_id', 'status', 'message', 'error_type', 'provenance', 'run')},
                         {'parent_span_id': t2[:16], 'status': 'error', 'message': 'timed out', 'error_type': 'TimeoutError', 'provenance': 'agent_unit', 'run': None})
        ok = d['traces']['traces'][1]['spans'][0]
        self.assertEqual((ok['status'], ok['run']['result'], ok['run']['exit_code']), ('ok', 'success', None))

    def test_a_spans_provenance_is_harness_agent_unit_or_unverified_and_only_a_span_the_harness_sent_has_run(self):
        t = 'a' * 32
        named = span('digest', t, 'x1', 'invoke_agent digest', '', 0, 5, operation='invoke_agent')      # an agent's own invoke_agent span: no run
        named['SPAN_PROCESS_EXIT_CODE'] = '0'
        inside = span('digest', t, 'x2', 'step', 'x1', 1, 5); inside['NOBBY_UNIT'] = 'agent-digest.service'
        self.entries = [named, inside]
        status, d = self.json('digest')
        self.assertEqual([(s['provenance'], s['run']) for s in d['traces']['traces'][0]['spans']], [('unverified', None), ('agent_unit', None)])

    def test_text_an_agent_supplied_is_literal_without_control_characters_and_at_most_120_characters_and_no_other_attribute_is_returned(self):
        t = 'a' * 32
        e = span('digest', t, 's1', '<script>alert(1)</script>\x1b[2J' + 'n' * 300, '', 0, 5, failed=True, said='m' * 300 + '\n', error_type='E\x07')
        e.update({'SPAN_API_KEY': SECRET, 'RESOURCE_TOKEN': SECRET, 'NOBBY_SPAN_JSON': json.dumps({'span': {'attributes': [{'key': 'k', 'value': SECRET}]}}),
                  'SPAN_GEN_AI_PROMPT': SECRET})
        self.entries = [e]
        status, d = self.json('digest')
        s = d['traces']['traces'][0]['spans'][0]
        self.assertTrue(s['name'].startswith('<script>alert(1)</script>?[2J')); self.assertEqual((len(s['name']), len(s['message'])), (120, 120))
        self.assertEqual(s['error_type'], 'E?')
        self.assertNotIn(SECRET, self.out.getvalue()); self.assertNotIn(SECRET, self.err.getvalue())
        self.assertEqual(sorted(s), ['ended', 'error_type', 'message', 'name', 'operation', 'parent_span_id', 'provenance', 'run', 'run_id', 'sender', 'server_address', 'server_port', 'span_id', 'started', 'status', 'tokens_in', 'tokens_out'])
        self.assertNotIn('SPAN_API_KEY', tr.FIELDS); self.assertNotIn('NOBBY_SPAN_JSON', tr.FIELDS)        # journalctl is not asked for them

    def test_at_most_100_traces_are_returned_the_latest_and_the_document_says_it_was_truncated_by_traces(self):
        self.entries = [run_span('digest', f'{i:032x}', i * 10) for i in range(130)]
        status, d = self.json('digest')
        got = d['traces']
        self.assertEqual((got['truncated'], got['limit'], len(got['traces'])), (True, 'traces', 100))
        self.assertEqual((got['traces'][0]['trace_id'], got['traces'][-1]['trace_id']), (f'{129:032x}', f'{30:032x}'))

    def test_at_most_5000_spans_are_returned_and_the_oldest_traces_are_dropped_whole(self):
        self.entries = []
        for i in range(4):
            t = f'{i:032x}'
            self.entries += [run_span('digest', t, i * 1000)] + [span('digest', t, f'{n:016x}', 'step', t[:16], i * 1000 + 1, 1) for n in range(1, 2000)]
        status, d = self.json('digest')
        got = d['traces']
        self.assertEqual((got['truncated'], got['limit'], [t['trace_id'] for t in got['traces']]), (True, 'spans', [f'{3:032x}', f'{2:032x}']))
        self.assertEqual([len(t['spans']) for t in got['traces']], [2000, 2000])

    def test_one_trace_with_more_spans_than_the_limit_is_returned_with_its_latest_spans_and_says_how_many_it_left_out(self):
        # Through release 0.8.5 the loop that drops the oldest traces stopped at the last one, and it was returned whole (issue 96).
        self.addCleanup(setattr, tr, 'SPANS', tr.SPANS); tr.SPANS = 50
        t = 'a' * 32
        self.entries = [run_span('digest', t, 0)] + [span('digest', t, f'{n:016x}', 'step', t[:16], n, 1) for n in range(1, 201)]
        self.entries += [run_span('digest', 'b' * 32, -5000)]                       # an older trace, which is dropped whole first
        status, d = self.json('digest')
        got = d['traces']; only, = got['traces']
        self.assertEqual((status, got['truncated'], got['limit'], only['trace_id'], len(only['spans']), only['spans_left_out']), (0, True, 'spans', t, 50, 151))
        ids = [s['span_id'] for s in only['spans']]
        self.assertEqual(ids[0], t[:16])                                            # the run span is kept, though it is the earliest
        self.assertEqual(ids[1:], [f'{n:016x}' for n in range(152, 201)])           # and the latest 49 of the others, in their order
        self.assertEqual(only['spans'][0]['provenance'], 'harness')
        tr.SPANS = 300; status, d = self.json('digest')                             # under the limit: nothing is left out
        self.assertEqual([(len(x['spans']), x['spans_left_out']) for x in d['traces']['traces']], [(201, 0), (1, 0)]); self.assertFalse(d['traces']['truncated'])

    def test_a_trace_cut_at_the_limit_keeps_its_first_root_span_when_the_harness_sent_no_run_span(self):
        self.addCleanup(setattr, tr, 'SPANS', tr.SPANS); tr.SPANS = 10
        t = 'c' * 32
        self.entries = [own('digest', t, 'f' * 16, '', at=0)] + [own('digest', t, f'{n:016x}', 'f' * 16, at=n) for n in range(1, 31)]
        only, = self.json('digest')[1]['traces']['traces']
        self.assertEqual(([s['span_id'] for s in only['spans']][0], len(only['spans']), only['spans_left_out']), ('f' * 16, 10, 21))

    def test_when_the_journal_has_more_entries_than_are_read_a_trace_whose_root_span_began_before_the_earliest_entry_read_is_not_returned(self):
        self.addCleanup(setattr, tr, 'ENTRIES', tr.ENTRIES); tr.ENTRIES = 4
        old, new = 'a' * 32, 'b' * 32
        def at(e, seconds): e['__REALTIME_TIMESTAMP'] = str((DAY // 1000) + seconds * 10**6); return e
        # The journal, in the order written: a step of the old trace whose earlier spans are not read, then the new trace whole.
        self.entries = [at(span('digest', old, 'o0', 'dropped by the limit', old[:16], 1, 1), 2), at(span('digest', old, 'o1', 'late step', old[:16], 5, 1), 6),
                        at(run_span('digest', old, 0), 7), at(span('digest', new, 'n1', 'step', new[:16], 9, 1), 10), at(run_span('digest', new, 8), 12)]
        status, d = self.json('digest')
        got = d['traces']
        self.assertEqual((got['truncated'], got['limit'], [t['trace_id'] for t in got['traces']]), (True, 'entries', [new]))
        self.assertEqual(len(got['traces'][0]['spans']), 2)
        self.out = io.StringIO(); self.assertEqual(self.nobby('show', 'digest'), 0)
        self.assertIn('The journal holds more than 4 entries', self.out.getvalue())

    def test_a_user_who_cannot_read_the_journal_gets_a_partial_document_with_the_section_unavailable_and_status_0(self):
        self.may = False
        status, d = self.json('digest')
        self.assertEqual((status, d['status']), (0, 'partial'))
        self.assertEqual(d['traces'], {'status': 'unavailable', 'reason': 'permission_denied', 'since': None, 'truncated': None, 'limit': None, 'traces': None})
        self.assertEqual(d['proxy_spans'], {'status': 'unavailable', 'reason': 'permission_denied', 'truncated': None, 'spans': None})
        self.assertEqual(d['totals'], {'status': 'unavailable', 'reason': 'permission_denied', 'since': None, 'tokens_in': None, 'tokens_out': None, 'truncated': None})

    def test_a_since_journalctl_rejects_is_an_error_document_invalid_since_and_status_1(self):
        self.answer = Answer('', 'Failed to parse timestamp: sometime\n', 1)
        status, d = self.json('digest', '--since', 'sometime')
        self.assertEqual((status, d['status'], d['error']['code']), (1, 'error', 'invalid_since')); self.assertIn('Failed to parse timestamp', self.err.getvalue())

    def test_show_json_states_whether_the_telemetry_proxy_runs_and_who_listens_on_its_port_when_it_does_not(self):
        states = {'ActiveState': 'active'}
        hosts_cli._property = lambda name, which: states.get(which)
        self.assertEqual(self.json('nobody')[1]['telemetry_proxy'],
                         {'status': 'ok', 'unit': 'nobby-telemetry-proxy.service', 'active_state': 'active', 'port': 4318, 'port_listening': None, 'port_held_by': None})
        for state, holder, listening, held in (('inactive', 'otelcol', True, 'otelcol'), ('failed', '', False, None), ('inactive', tr.UNSEEN, True, None)):
            states['ActiveState'] = state; tr._holder = lambda: holder
            status, d = self.json('nobody')
            self.assertEqual((status, d['status'], d['traces']['status'], d['traces']['traces']), (0, 'ok', 'ok', []))       # the journal was read and is empty
            self.assertEqual(d['telemetry_proxy'], {'status': 'ok', 'unit': 'nobby-telemetry-proxy.service', 'active_state': state, 'port': 4318,
                                                    'port_listening': listening, 'port_held_by': held})

    def test_show_json_has_the_section_unavailable_when_systemd_did_not_answer_and_also_when_the_journal_was_not_read(self):
        hosts_cli._property = lambda name, which: None
        status, d = self.json('nobody')
        self.assertEqual((status, d['status']), (0, 'partial'))
        self.assertEqual(d['telemetry_proxy'], {'status': 'unavailable', 'reason': 'command_failed', 'unit': None, 'active_state': None, 'port': None,
                                                'port_listening': None, 'port_held_by': None})
        hosts_cli._property = lambda name, which: 'inactive'; tr._may = lambda: False
        d = self.json('nobody')[1]
        self.assertEqual((d['traces']['status'], d['telemetry_proxy']['active_state'], d['telemetry_proxy']['port_listening']), ('unavailable', 'inactive', False))

    def test_an_agent_with_no_span_is_an_empty_array_and_since_is_passed_unchanged_and_list_takes_no_json(self):
        status, d = self.json('nobody', '--since', '2 days ago')
        self.assertEqual((status, d['status'], d['traces']['traces'], d['traces']['since'], self.asked), (0, 'ok', [], '2 days ago', ['2 days ago']))
        self.assertEqual(self.nobby('list', '--json'), 2)


RUN1, RUN2 = '1' * 32, '2' * 32     # run IDs of an agent unit

def proxied(agent, trace, id_, name, at=0, ms=20, run=RUN1, rid='', tin=None, tout=None, operation='chat', address='', port=None, parent='', failed=False, error_type=''):
    """A span as nobby-key-proxy.service sends it, or with operation='' as nobby-host-proxy.service does."""
    e = span(agent, trace, id_, name, parent, at, ms, failed=failed, said=error_type, operation=operation, tin=tin, tout=tout, error_type=error_type)
    e.update({'NOBBY_SOURCE': 'harness', 'SPAN_NOBBY_RUN_ID': run})
    e.update({'SPAN_URL_PATH': '/v1/messages'} if operation else {'SPAN_NOBBY_NETWORK_VERDICT': 'refused' if failed else 'allowed'})
    if rid: e['SPAN_GEN_AI_RESPONSE_ID'] = rid
    if address: e['SPAN_SERVER_ADDRESS'] = address
    if port is not None: e['SPAN_SERVER_PORT'] = str(port)
    return e

def own(agent, trace, id_, parent, rid='', tin=None, tout=None, at=0):
    """A model call span as the agent's own process sends it."""
    e = span(agent, trace, id_, 'chat small-model', parent, at, 400, operation='chat', tin=tin, tout=tout)
    e['NOBBY_UNIT'] = f'agent-{agent}.service'
    if rid: e['SPAN_GEN_AI_RESPONSE_ID'] = rid
    return e

class WhoseSpan(Base):
    """Two spans with one span ID, and the spans of two agents in one trace (issue 89)."""
    T = 'd' * 32
    def run_span(self, failed=True):
        e = span('mail', self.T, self.T[:16], 'invoke_agent mail', '', 0, 3200, failed=failed, said='exit-code' if failed else '', operation='invoke_agent', error_type='exit-code' if failed else '')
        e['NOBBY_SOURCE'] = 'harness'
        return e
    def claim(self):
        e = span('mail', self.T, self.T[:16], 'invoke_agent mail', '', 0, 3200, operation='invoke_agent')      # the agent's: status ok, the run span's IDs
        e['NOBBY_UNIT'] = 'agent-mail.service'
        return e

    def test_the_harnesss_span_is_the_span_of_the_run_whichever_was_stored_first_and_the_other_is_counted(self):
        for order in ((self.claim(), self.run_span()), (self.run_span(), self.claim())):
            self.entries = list(order) + [span('mail', self.T, 's1', 'work', self.T[:16], 1, 100)]
            r, = tr.runs(tr.entries('today')[0])
            top, = r['top']
            self.assertEqual((top['harness'], top['failed'], r['failed'], r['displaced'], len(r['spans'])), (True, True, True, 1, 2))
        self.out = io.StringIO(); self.nobby('show', 'mail')
        said = self.out.getvalue()
        self.assertIn('failed', said.splitlines()[0])
        self.assertIn(f"Not shown: 1 span that the agent's own process sent with the span ID of a span the harness sent. The harness's is shown. Both are stored: journalctl NOBBY_TRACE_ID={self.T}", said)
        self.out = io.StringIO(); self.nobby('show', 'mail', '--json')
        t, = json.loads(self.out.getvalue())['traces']['traces']
        self.assertEqual((t['failed'], t['displaced'], t['spans'][0]['provenance']), (True, 1, 'harness'))

    def test_a_span_sent_twice_by_one_sender_is_one_span_and_nothing_is_counted(self):
        self.entries = [self.run_span(), self.run_span(), span('mail', self.T, 's1', 'work', self.T[:16], 1, 100), span('mail', self.T, 's1', 'work again', self.T[:16], 1, 100)]
        r, = tr.runs(tr.entries('today')[0])
        self.assertEqual((r['displaced'], sorted(s['name'] for s in r['spans'])), (0, ['invoke_agent mail', 'work']))

    def test_the_spans_another_agent_sends_with_the_trace_id_of_a_run_are_a_run_of_its_own(self):
        other = span('news', self.T, 'x1', 'chat m', self.T[:16], 1, 100, operation='chat', tin=9000, tout=900)
        mine = span('mail', self.T, 'c1', 'chat m', self.T[:16], 1, 100, operation='chat', tin=10, tout=1)
        again = span('news', self.T, self.T[:16], 'invoke_agent mail', '', 0, 1)                    # and one with the run span's IDs, from the other agent's unit
        self.entries = [other, again, self.run_span(failed=False), mine]
        by = {r['agent']: r for r in tr.runs(tr.entries('today')[0])}
        self.assertEqual(sorted(by), ['mail', 'news'])
        self.assertEqual((by['mail']['sum_in'], by['mail']['sum_out'], by['mail']['displaced'], sorted(s['id'] for s in by['mail']['spans'])), (10, 1, 0, ['c1', self.T[:16]]))
        self.assertEqual((by['news']['sum_in'], sorted(s['id'] for s in by['news']['spans'])), (9000, [self.T[:16], 'x1']))
        self.out = io.StringIO(); self.nobby('show', 'mail'); self.assertNotIn('9,000', self.out.getvalue()); self.assertNotIn('9000', self.out.getvalue())

    def test_a_span_with_no_agent_is_in_the_run_of_the_one_agent_its_trace_has(self):
        unnamed = span('', self.T, 's1', 'work', self.T[:16], 1, 100)
        self.entries = [self.run_span(failed=False), unnamed]
        r, = tr.runs(tr.entries('today')[0]); self.assertEqual((r['agent'], len(r['spans'])), ('mail', 2))
        self.entries = [self.run_span(failed=False), unnamed, span('news', self.T, 'x1', 'work', '', 1, 100)]      # two agents: it is in neither
        self.assertEqual(sorted((r['agent'], len(r['spans'])) for r in tr.runs(tr.entries('today')[0])), [('', 1), ('mail', 1), ('news', 1)])

class RunId(Base):
    """The run ID of a span in show --json: the field the telemetry proxy writes from the kernel (issue 88). The attribute a span
    states is used for a span the harness sent, and is not a run ID for a span from an agent's process."""
    def test_the_field_of_the_telemetry_proxy_is_used_and_what_an_agents_span_states_is_not_a_run_id(self):
        a, b, c, d = own('mail', 'a' * 32, 'c1', ''), own('mail', 'b' * 32, 'c2', ''), own('mail', 'c' * 32, 'c3', ''), own('mail', 'd' * 32, 'c4', '')
        a['NOBBY_RUN_ID'] = RUN1                                                # from the kernel
        b.update({'NOBBY_RUN_ID': RUN1, 'SPAN_NOBBY_RUN_ID': RUN2})            # both: the field of the telemetry proxy
        c['SPAN_NOBBY_RUN_ID'] = RUN2                                           # stated by the agent's process, and by nothing else: through commit c07a86b this was its run ID
        d.update({'NOBBY_SOURCE': 'harness', 'SPAN_NOBBY_RUN_ID': RUN2})        # sent by the harness on its socket: its own statement
        self.entries = [a, b, c, d]
        got = {s['trace']: s['run_id'] for s in tr.entries('today')[0]}
        self.assertEqual(got, {'a' * 32: RUN1, 'b' * 32: RUN1, 'c' * 32: None, 'd' * 32: RUN2})
        self.assertIn('NOBBY_RUN_ID', tr.FIELDS)

class ProxySpans(Base):
    """The spans of nobby-key-proxy.service and nobby-host-proxy.service in list and show
    (docs/design/proxy-spans.md, implementation step 5)."""
    def row(self, agent):
        self.out = io.StringIO(); self.assertEqual(self.nobby('list'), 0)
        return next(l.split()[1:5] for l in self.lines() if l.split()[:1] == [agent])
    def json(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        status = self.nobby('show', *argv, '--json')
        return status, json.loads(self.out.getvalue())

    def test_a_call_with_the_agents_span_and_the_key_proxys_span_in_one_trace_is_counted_once_from_the_key_proxys(self):
        t = 'a' * 32
        self.entries = [own('digest', t, 'c1', t[:16], 'msg_1', 1000, 70), proxied('digest', t, 'k1', 'chat small-model', rid='msg_1', tin=1200, tout=80, parent=t[:16]),
                        run_span('digest', t)]
        self.assertEqual(self.row('digest'), ['1', '0', '1,200', '80'])

    def test_a_daemon_agents_call_is_counted_once_across_its_own_trace_and_the_key_proxys_trace_of_one_span(self):
        self.entries = [own('lr', 'a' * 32, 'c1', 't1', 'msg_1', 1200, 80), span('lr', 'a' * 32, 't1', 'invoke_agent lr', '', 0, 900, operation='invoke_agent'),
                        proxied('lr', 'b' * 32, 'k1', 'chat small-model', rid='msg_1', tin=1200, tout=80)]
        self.assertEqual(self.row('lr'), ['1', '0', '1,200', '80'])                  # one trace: the key proxy's span is no trace of the agent's

    def test_chat_spans_with_no_response_id_or_with_different_ones_are_each_counted(self):
        t = 'a' * 32
        self.entries = [own('digest', t, 'c1', t[:16], '', 120, 12), own('digest', t, 'c2', t[:16], 'msg_2', 100, 10),
                        proxied('digest', t, 'k1', 'chat', rid='msg_3', tin=100, tout=10, parent=t[:16]), proxied('digest', t, 'k2', 'chat', tin=100, tout=10, parent=t[:16]),
                        run_span('digest', t)]
        self.assertEqual(self.row('digest'), ['1', '0', '420', '42'])            # the span with no ID has counts no span of the key proxy has

    def test_when_the_key_proxys_span_has_no_token_count_the_agents_own_is_counted(self):
        t = 'a' * 32                                                                # a streamed response with no usage: the key proxy read the ID only
        self.entries = [own('digest', t, 'c1', t[:16], 'msg_1', 300, 30), proxied('digest', t, 'k1', 'chat', rid='msg_1', parent=t[:16]), run_span('digest', t)]
        self.assertEqual(self.row('digest'), ['1', '0', '300', '30'])

    def pair(self, agent='lr', tin=11155, tout=54, at=0, lag=0.3, ms=900, own_ms=1500, trace='a', n=1):
        """A call as Hermes Agent's plugin and the key proxy record it: the agent's span has no response ID."""
        mine = own(agent, trace * 32, f'c{n}', 't1', '', tin, tout, at); mine['NOBBY_END_NS'] = str(DAY + at * 10**9 + own_ms * 10**6)
        theirs = proxied(agent, f'{n:032x}', 'k1', 'chat m', at, ms, rid=f'id-{n}', tin=tin, tout=tout)
        theirs['NOBBY_START_NS'] = str(DAY + int((at + lag) * 10**9)); theirs['NOBBY_END_NS'] = str(DAY + int((at + lag) * 10**9) + ms * 10**6)
        return [mine, theirs]

    def test_an_agents_span_with_no_response_id_is_counted_once_with_the_key_proxys_span_of_the_same_counts_within_its_time(self):
        self.entries = self.pair(n=1) + self.pair(tin=11237, tout=83, at=3, n=2) + [proxied('lr', 'f' * 32, 'k9', 'chat m', 0, 500, rid='id-9', tin=277, tout=12)]
        self.assertEqual(self.row('lr'), ['1', '0', '22,669', '149'])              # the two calls once each, and the call only the key proxy recorded

    def test_it_is_not_matched_when_the_counts_differ_or_the_key_proxys_span_is_outside_its_time_or_of_another_agent(self):
        self.entries = self.pair(n=1); self.entries[1]['SPAN_GEN_AI_USAGE_OUTPUT_TOKENS'] = '55'
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '109'])
        self.entries = self.pair(n=1, lag=4)                                        # it ends 3.4 s after the agent's span
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '108'])
        self.entries = self.pair(n=1, lag=-2.5)                                     # it begins 2.5 s before
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '108'])
        self.entries = self.pair(n=1, lag=-1.5, ms=2900)                            # within 2 s at each end
        self.assertEqual(self.row('lr'), ['1', '0', '11,155', '54'])
        self.entries = self.pair(n=1); self.entries[1]['NOBBY_AGENT'] = 'other'
        self.assertEqual(self.row('lr'), ['1', '0', '11,155', '54']); self.assertEqual(self.row('other'), ['0', '0', '11,155', '54'])

    def test_each_span_of_the_key_proxy_is_matched_with_one_span_only(self):
        one = self.pair(n=1); second = own('lr', 'a' * 32, 'c2', 't1', '', 11155, 54, 0); second['NOBBY_END_NS'] = one[0]['NOBBY_END_NS']
        self.entries = one + [second]                                               # two spans of the agent, one of the key proxy: a call that did not pass through it
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '108'])
        self.entries = self.pair(n=1) + self.pair(n=2, trace='b')                   # two calls with the same counts at the same time, both through it
        self.assertEqual(self.row('lr'), ['2', '0', '22,310', '108'])

    def test_a_span_of_the_key_proxy_that_an_agents_span_has_the_response_id_of_is_not_matched_again(self):
        mine, theirs = self.pair(n=1)
        with_id = own('lr', 'a' * 32, 'c2', 't1', 'id-1', 11155, 54, 0)
        self.entries = [mine, theirs, with_id]                                      # the span with the ID is the key proxy's call; the one without is another call
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '108'])

    def test_a_span_with_no_token_count_or_no_time_is_not_matched_without_an_id(self):
        mine, theirs = self.pair(n=1); del mine['SPAN_GEN_AI_USAGE_OUTPUT_TOKENS']; del theirs['SPAN_GEN_AI_USAGE_OUTPUT_TOKENS']
        self.entries = [mine, theirs]
        self.assertEqual(self.row('lr'), ['1', '0', '22,310', '0'])

    def test_two_spans_the_agent_sent_with_one_response_id_are_counted_once_and_the_same_id_of_another_agent_is_its_own(self):
        self.entries = [own('digest', 'a' * 32, 'c1', '', 'msg_1', 300, 30), own('digest', 'a' * 32, 'c2', '', 'msg_1', 300, 30),
                        own('mail', 'c' * 32, 'c1', '', 'msg_1', 50, 5)]
        self.assertEqual(self.row('digest'), ['1', '0', '300', '30']); self.assertEqual(self.row('mail'), ['1', '0', '50', '5'])

    def test_a_trace_of_one_span_of_either_proxy_is_no_trace_and_no_failure_and_its_tokens_are_counted(self):
        self.entries = [proxied('lr', 'a' * 32, 'k1', 'chat m', tin=10, tout=1), proxied('lr', 'b' * 32, 'k2', 'chat', failed=True, error_type='http_400'),
                        proxied('lr', 'c' * 32, 'h1', 'CONNECT', operation='', address='site.test', port=443, failed=True, error_type='host-not-allowed')]
        row = self.row('lr')
        self.assertEqual(row, ['0', '0', '10', '1'])
        self.assertNotIn('?', self.out.getvalue().splitlines()[1])                  # it has a LAST time

    def test_a_run_span_alone_is_still_a_trace(self):
        self.entries = [run_span('digest', 'a' * 32, failed=True)]
        self.assertEqual(self.row('digest'), ['1', '1', '0', '0'])

    def test_show_prints_those_spans_after_the_traces_by_run_id_the_latest_first_and_the_egress_proxys_with_host_and_port(self):
        t = 'a' * 32
        self.entries = [run_span('lr', t, 0), proxied('lr', t, 'h0', 'CONNECT', 1, operation='', address='in.test', port=8443, parent=t[:16]),
                        proxied('lr', 'b' * 32, 'k1', 'chat m', 10, tin=12, tout=3, run=RUN1),
                        proxied('lr', 'c' * 32, 'h1', 'CONNECT', 20, operation='', address='site.test', port=443, failed=True, error_type='host-not-allowed', run=RUN2),
                        proxied('lr', 'd' * 32, 'h2', 'GET', 30, operation='', address='site.test', port=80, run=RUN2)]
        self.assertEqual(self.nobby('show', 'lr'), 0)
        text = self.lines()
        self.assertRegex(text[0], r'ok\s+3\.2 s\s+trace a{32}$')
        self.assertRegex(text[2], r'^    CONNECT in\.test:8443\s+20 ms\s+sent by the egress proxy$')          # in a trace with other spans: in the tree
        self.assertEqual(text[3], 'Requests the key proxy and the egress proxy served, each a trace of one span, by run ID:')
        self.assertEqual(text[4], f'  run {RUN2}')
        self.assertRegex(text[5], r'^    \S+( \S+)?  GET site\.test:80    20 ms    sent by the egress proxy$')
        self.assertRegex(text[6], r'  CONNECT site\.test:443    20 ms    failed: host-not-allowed    sent by the egress proxy$')
        self.assertEqual(text[7], f'  run {RUN1}')
        self.assertRegex(text[8], r'  chat m    20 ms    12 in, 3 out    sent by the key proxy$')
        self.assertEqual(len(text), 9)

    def test_show_prints_the_latest_fifty_and_one_line_with_the_count_of_the_rest(self):
        self.entries = [proxied('lr', f'{n:032x}', 'k1', f'chat m{n}', n) for n in range(1, 58)]
        self.assertEqual(self.nobby('show', 'lr'), 0)
        text = self.lines()
        self.assertEqual(len(text), 1 + 1 + 50 + 1)
        self.assertIn('chat m57 ', text[2]); self.assertIn('chat m8 ', text[51])
        self.assertTrue(text[52].startswith('  7 earlier ones are not printed. All of them: journalctl NOBBY_TELEMETRY=span NOBBY_SOURCE=harness NOBBY_AGENT=lr '))

    def test_an_agent_with_those_spans_and_no_trace_is_not_reported_as_having_sent_no_span(self):
        self.entries = [proxied('lr', 'b' * 32, 'k1', 'chat m', 10)]
        self.assertEqual(self.nobby('show', 'lr'), 0)
        self.assertNotIn('No run of', self.out.getvalue()); self.assertEqual(len(self.lines()), 3)

    def test_a_name_and_a_host_with_control_characters_are_printed_without_them(self):
        self.entries = [proxied('lr', 'b' * 32, 'h1', 'GET\x1b[2J', 10, operation='', address='site\x1b.test', port=80, run='\x1b[1m')]
        self.assertEqual(self.nobby('show', 'lr'), 0)
        self.assertNotIn('\x1b', self.out.getvalue())

    def test_show_json_returns_them_in_the_section_proxy_spans_the_latest_first_and_not_among_the_traces(self):
        t = 'a' * 32
        self.entries = [run_span('lr', t, 0), proxied('lr', t, 'k0', 'chat m', 1, rid='msg_0', tin=5, tout=1, parent=t[:16], address='api.test', port=443),
                        proxied('lr', 'b' * 32, 'k1', 'chat m', 10, tin=12, tout=3),
                        proxied('lr', 'c' * 32, 'h1', 'CONNECT', 20, operation='', address='site.test', port=443, failed=True, error_type='host-not-allowed', run=RUN2)]
        status, d = self.json('lr')
        self.assertEqual((status, d['status']), (0, 'ok'))
        self.assertEqual([x['trace_id'] for x in d['traces']['traces']], [t])
        inside = d['traces']['traces'][0]['spans'][1]
        self.assertEqual((inside['server_address'], inside['server_port'], inside['run_id'], inside['provenance']), ('api.test', 443, RUN1, 'harness'))
        self.assertNotIn('trace_id', inside)
        p = d['proxy_spans']
        self.assertEqual((p['status'], p['truncated'], [s['trace_id'] for s in p['spans']]), ('ok', False, ['c' * 32, 'b' * 32]))
        self.assertEqual({k: p['spans'][0][k] for k in ('name', 'status', 'error_type', 'operation', 'server_address', 'server_port', 'run_id', 'provenance', 'run', 'tokens_in')},
                         {'name': 'CONNECT', 'status': 'error', 'error_type': 'host-not-allowed', 'operation': None, 'server_address': 'site.test', 'server_port': 443,
                          'run_id': RUN2, 'provenance': 'harness', 'run': None, 'tokens_in': None})
        self.assertEqual((p['spans'][1]['tokens_in'], p['spans'][1]['tokens_out'], p['spans'][1]['operation']), (12, 3, 'chat'))

    def test_show_json_returns_at_most_proxy_of_them_and_they_are_among_the_5000_spans(self):
        self.addCleanup(setattr, tr, 'PROXY', tr.PROXY); self.addCleanup(setattr, tr, 'SPANS', tr.SPANS); tr.PROXY, tr.SPANS = 3, 8
        self.entries = [proxied('lr', f'{n:032x}', 'k1', f'chat m{n}', 100 + n) for n in range(1, 6)]
        for n in range(3): self.entries += [run_span('lr', 'abc'[n] * 32, n * 10), own('lr', 'abc'[n] * 32, 'c1', ('abc'[n] * 32)[:16], at=n * 10)]
        status, d = self.json('lr')
        self.assertEqual((d['proxy_spans']['truncated'], [s['name'] for s in d['proxy_spans']['spans']]), (True, ['chat m5', 'chat m4', 'chat m3']))
        self.assertEqual(([x['trace_id'][0] for x in d['traces']['traces']], d['traces']['limit']), (['c', 'b'], 'spans'))    # 3 + 2 + 2 spans; the oldest trace is dropped

    def test_an_agent_with_no_span_has_an_empty_proxy_spans_section(self):
        status, d = self.json('nobody')
        self.assertEqual(d['proxy_spans'], {'status': 'ok', 'truncated': False, 'spans': []})
        self.assertEqual(d['totals'], {'status': 'ok', 'since': '24 hours ago', 'tokens_in': 0, 'tokens_out': 0, 'truncated': False})

    def test_show_json_has_the_tokens_with_each_call_counted_once_and_a_trace_has_the_sum_of_what_its_own_spans_state(self):
        self.entries = self.pair(n=1) + self.pair(tin=11237, tout=83, at=3, n=2) + [proxied('lr', 'f' * 32, 'k9', 'chat m', 0, 500, rid='id-9', tin=277, tout=12)]
        status, d = self.json('lr')
        trace, = d['traces']['traces']
        self.assertEqual((trace['tokens_in'], trace['tokens_out']), (22392, 137))                # what the agent's two spans state
        self.assertEqual(sum(s['tokens_in'] for s in d['proxy_spans']['spans']), 22669)             # what the key proxy's three spans state
        self.assertEqual((d['totals']['tokens_in'], d['totals']['tokens_out'], d['totals']['status']), (22669, 149, 'ok'))
        self.out = io.StringIO(); self.assertEqual(self.nobby('list'), 0)
        self.assertEqual(self.lines()[1].split()[3:5], ['22,669', '149'])                         # the same numbers as nobby telemetry list

    def test_the_totals_are_of_every_entry_read_also_when_the_traces_and_spans_returned_are_cut(self):
        self.addCleanup(setattr, tr, 'PROXY', tr.PROXY); self.addCleanup(setattr, tr, 'TRACES', tr.TRACES); tr.PROXY, tr.TRACES = 2, 1
        self.entries = [proxied('lr', f'{n:032x}', 'k1', 'chat m', n, rid=f'p{n}', tin=10, tout=1) for n in range(1, 6)]
        for n in range(3): self.entries += [run_span('lr', 'abc'[n] * 32, n * 10), own('lr', 'abc'[n] * 32, 'c1', ('abc'[n] * 32)[:16], f'own{n}', 100, 7, at=n * 10)]
        status, d = self.json('lr')
        self.assertEqual((len(d['traces']['traces']), len(d['proxy_spans']['spans'])), (1, 2))
        self.assertEqual((d['totals']['tokens_in'], d['totals']['tokens_out']), (350, 26))

    def test_each_span_the_harness_sent_names_its_sender_and_any_other_span_has_none(self):
        t = 'a' * 32
        other = proxied('lr', t, 'x1', 'audit', 4, operation='', parent=t[:16]); del other['SPAN_NOBBY_NETWORK_VERDICT']
        self.entries = [run_span('lr', t, 0), own('lr', t, 'c1', t[:16], 'msg_1', 5, 1, at=1), proxied('lr', t, 'k1', 'chat m', 2, rid='msg_1', tin=5, tout=1, parent=t[:16]),
                        proxied('lr', t, 'h1', 'CONNECT', 3, operation='', address='site.test', port=443, parent=t[:16]), other,
                        proxied('lr', t, 'k2', 'GET', 5, operation='', parent=t[:16], address='api.test', port=443)]
        self.entries[-1].pop('SPAN_NOBBY_NETWORK_VERDICT'); self.entries[-1]['SPAN_URL_PATH'] = '/v1/models'        # a request to a model service that is no model call
        status, d = self.json('lr')
        by = {s['span_id']: (s['sender'], s['provenance']) for s in d['traces']['traces'][0]['spans']}
        self.assertEqual(by, {t[:16]: ('run_span', 'harness'), 'c1': (None, 'agent_unit'), 'k1': ('key_proxy', 'harness'), 'h1': ('egress_proxy', 'harness'),
                              'x1': (None, 'harness'), 'k2': ('key_proxy', 'harness')})
        self.out = io.StringIO(); self.assertEqual(self.nobby('show', 'lr'), 0)
        text = self.out.getvalue()
        self.assertRegex(text, r'invoke_agent lr\s+3\.2 s\s+sent by the harness\n'); self.assertRegex(text, r'chat m\s+20 ms\s+5 in, 1 out\s+sent by the key proxy\n')
        self.assertRegex(text, r'CONNECT site\.test:443\s+20 ms\s+sent by the egress proxy\n'); self.assertRegex(text, r'audit\s+20 ms\s+sent by the harness\n')
        self.assertRegex(text, r'chat small-model\s+400 ms\s+5 in, 1 out\n')                      # the agent's own span has no such words


if __name__ == '__main__':
    unittest.main()
