# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-desktop without a display (desktop/nobby_desktop/client.py and documents.py). No process is
started and gi is not imported: a test gives interpret() what a process would have printed. The
documents are built by nobby_harness/json_document.py, which nobby itself prints them with, and
by hand where a test needs one that nobby does not print. So these test what nobby-desktop makes
of each outcome, not Gio.Subprocess, the window, or what nobby prints on a real machine."""
import json, os, re, sys, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO); sys.path.insert(0, os.path.join(REPO, 'desktop'))
from nobby_harness import json_document as jd
from nobby_desktop import client, documents

MAIL = {'name': 'mail', 'unit': 'agent-mail.service', 'kind': None, 'mode': 'scheduled', 'active_state': 'failed',
        'last_result': 'exit-code', 'last_exit': '2026-12-11T14:40:04Z', 'network': 'limited_not_loaded', 'telemetry': 'none'}
HERMES = {'name': 'hermes', 'unit': 'agent-hermes.service', 'kind': 'hermes', 'mode': 'daemon', 'active_state': 'active',
          'last_result': None, 'last_exit': None, 'network': 'limited', 'telemetry': 'on'}

def printed(doc, status=0, ended=None):
    """What a process that printed this document is to interpret()."""
    return client.Outcome((json.dumps(doc, ensure_ascii=False, separators=(',', ':')) + '\n').encode(), status, ended)

def listing(*agents): return jd.document('list', {'agents': jd.ok(agents=list(agents))}, now=1797000000)

class Requests(unittest.TestCase):
    def test_each_command_is_an_argument_vector_of_usr_bin_nobby_with_json_last(self):
        self.assertEqual(client.request('list').argv, ['/usr/bin/nobby', 'list', '--json'])
        self.assertEqual(client.request('show', 'mail').argv, ['/usr/bin/nobby', 'show', 'mail', '--json'])
        self.assertEqual(client.request('network show', 'mail', since='yesterday').argv, ['/usr/bin/nobby', 'network', 'show', 'mail', '--since', 'yesterday', '--json'])
        self.assertEqual(client.request('telemetry show', 'a-1').argv, ['/usr/bin/nobby', 'telemetry', 'show', 'a-1', '--json'])
        self.assertEqual(sorted(client.COMMANDS), ['adopt', 'list', 'network show', 'paths add', 'paths remove', 'remove', 'show', 'telemetry show'])
        self.assertEqual(client.READS, ('list', 'show', 'network show', 'telemetry show'))

    def test_a_command_it_does_not_run_and_a_name_that_is_no_agents_name_are_refused(self):
        for command, agent in (('remove', 'mail'), ('run', 'mail'), ('list', 'mail'), ('show', None), ('show', '--all'), ('show', '-x'), ('show', 'a b'),
                               ('show', 'Mail'), ('show', 'a;b'), ('show', ''), ('show', ['mail']), ('telemetry show', '../x')):
            with self.assertRaises(ValueError, msg=(command, agent)): client.request(command, agent)
        for command, since in (('list', 'today'), ('show', 'today'), ('telemetry show', '--json'), ('telemetry show', ' '), ('network show', 7)):
            with self.assertRaises(ValueError, msg=(command, since)): client.request(command, None if command == 'list' else 'mail', since=since)

    def test_the_text_form_is_the_command_a_person_types_without_json(self):
        self.assertEqual(client.text_form(client.request('list')), 'nobby list')
        self.assertEqual(client.text_form(client.request('telemetry show', 'mail', since='2 days ago')), "nobby telemetry show mail --since '2 days ago'")

class Outcomes(unittest.TestCase):
    def setUp(self): self.req = client.request('list')
    def failure(self, outcome): r = client.interpret(self.req, outcome); self.assertIsNone(r.document); return r.failure

    def test_a_document_with_status_ok_or_partial_is_the_result(self):
        r = client.interpret(self.req, printed(listing(MAIL)))
        self.assertEqual((r.failure, r.document['agents']['agents'][0]['name'], r.request), (None, 'mail', self.req))
        partial = jd.document('list', {'agents': jd.unavailable('permission_denied', 'agents')})
        self.assertEqual(client.interpret(self.req, printed(partial)).document['status'], 'partial')

    def test_an_error_document_is_a_failure_with_nobbys_own_code_and_sentence(self):
        f = self.failure(printed(jd.error('list', 'units_unreadable', 'nobby list: /etc/systemd/system cannot be listed by this user.'), status=1))
        self.assertEqual(f, client.Failure('units_unreadable', 'nobby list: /etc/systemd/system cannot be listed by this user.'))

    def test_a_schema_above_the_one_it_reads_is_a_failure_that_names_the_version_of_nobby(self):
        doc = {**listing(MAIL), 'schema': 2, 'nobby': '0.9.0'}
        self.assertEqual(self.failure(printed(doc)), client.Failure('schema', 'This version of nobby-desktop does not read the output of nobby 0.9.0.'))
        self.assertIsNotNone(client.interpret(self.req, printed({**listing(MAIL), 'schema': 1})).document)

    def test_output_that_is_not_one_json_document_of_that_command_is_a_failure_with_the_command_and_the_exit_status(self):
        show = jd.document('show', {'agent': jd.ok(name='mail')})
        for out, status in ((b'', 0), (b'AGENT  KIND\nmail   -\n', 0), (b'[1, 2]\n', 0), (b'{"schema": 1}\n', 0), (b'\xff\xfe{}', 0), (b'{"schema": true, "command": "list", "status": "ok"}', 0),
                            (printed(listing(MAIL)).stdout * 2, 0), (printed(show).stdout, 0), (printed({**listing(), 'status': 'fine'}).stdout, 0), (b'Traceback (most recent call last):\n', 1),
                            (b'[' * 100000, 0)):
            f = self.failure(client.Outcome(out, status, None))
            self.assertEqual((f.code, f.message), ('not_json', f'The command "nobby list" did not print one JSON document of nobby (exit status {status}).'), out[:40])
        self.assertIn('(no exit status)', self.failure(client.Outcome(b'', None, None)).message)

    def test_a_missing_nobby_a_timeout_and_output_past_the_limit_are_each_one_sentence_with_the_command(self):
        said = {'not_installed': '/usr/bin/nobby is not installed, and nobby-desktop reads agents with the command "nobby list".',
                'not_started': 'The command "nobby list" could not be started.',
                'timeout': 'The command "nobby list" did not finish in 15 seconds and was ended.',
                'too_large': 'The command "nobby list" printed more than 8 MiB and was ended.'}
        for ended, message in said.items():
            self.assertEqual(self.failure(client.Outcome(printed(listing(MAIL)).stdout, None, ended)), client.Failure(ended, message))
        slow = client.interpret(client.request('telemetry show', 'mail'), client.Outcome(b'', None, 'timeout'))
        self.assertIn('did not finish in 30 seconds', slow.failure.message)
        self.assertEqual(self.failure(client.Outcome(b'', None, 'cancelled')).code, 'cancelled')
        self.assertEqual((client.LIMIT, client.KILL, client.TIMEOUT), (8 * 1024 * 1024, 2, {'list': 15, 'show': 15, 'network show': 15, 'telemetry show': 30, 'adopt': 30, 'paths add': 30, 'paths remove': 30, 'remove': 30}))

    def test_text_of_a_document_in_a_message_has_no_control_character_and_a_fixed_length(self):
        f = self.failure(printed({**jd.error('list', 'x\x1b[2J', 'a\x1b]0;title\x07b' + 'c' * 900)}, status=1))
        self.assertEqual(f.code, 'x?[2J'); self.assertNotRegex(f.message, r'[\x00-\x1f\x7f-\x9f]'); self.assertEqual(len(f.message), client.SHOWN)
        f = self.failure(printed({**listing(), 'schema': 9, 'nobby': '9\n' + 'x' * 200}))
        self.assertNotIn('\n', f.message); self.assertLess(len(f.message), 130)
        f = self.failure(printed({**jd.error('list', None, None)}, status=1))
        self.assertEqual((f.code, f.message), ('error', 'The command "nobby list" reported an error and gave no message.'))

class AgentsView(unittest.TestCase):
    def rows(self, *agents):
        rows, problem = documents.agents(listing(*agents)); self.assertIsNone(problem); return rows

    def test_one_row_for_each_agent_in_the_documents_order_with_state_and_last_result_as_separate_cells(self):
        hermes, mail = self.rows(HERMES, MAIL)
        self.assertEqual((hermes.name, hermes.about, mail.name, mail.about), ('hermes', 'hermes, daemon', 'mail', 'scheduled'))
        self.assertEqual([c.title for c in mail.cells], ['State', 'Last result', 'Network', 'Telemetry'])
        self.assertEqual([(c.value, c.tone) for c in mail.cells], [('failed', 'error'), ('exit-code, 2026-12-11 14:40 UTC', 'error'), ('limited, not loaded', None), ('none', None)])
        self.assertEqual([(c.value, c.tone) for c in hermes.cells], [('active', 'success'), ('none yet: the unit has not exited', None), ('limited', None), ('on', None)])
        never = documents.agents(listing({**HERMES, 'active_state': 'inactive'}))[0][0]
        self.assertEqual(never.cells[1].value, 'no run recorded')                       # a unit that is not running and has no result

    def test_every_status_is_text_and_the_row_has_one_sentence_as_its_accessible_name(self):
        mail, = self.rows(MAIL)
        self.assertEqual(mail.sentence, 'mail, scheduled. State: failed. Last result: exit-code, 2026-12-11 14:40 UTC. Network: limited, not loaded. Telemetry: none.')
        for cell in mail.cells: self.assertTrue(cell.value)

    def test_a_value_that_is_absent_null_or_of_another_type_is_shown_as_unknown_and_a_word_of_a_later_nobby_as_itself(self):
        row, = self.rows({'name': 'x', 'mode': 7, 'active_state': ['a'], 'last_result': 'success', 'network': 'tunnelled', 'telemetry': None})
        self.assertEqual((row.about, [c.value for c in row.cells]), ('unknown', ['unknown', 'success', 'tunnelled', 'unknown']))
        row, = self.rows({'name': 'y', 'mode': 'scheduled', 'active_state': None, 'last_result': 'success', 'last_exit': 'not a time', 'network': 'open', 'telemetry': 'off'})
        self.assertEqual([c.value for c in row.cells][:2], ['not loaded', 'success, not a time'])
        self.assertEqual([r.name for r in self.rows('text', {'name': ''}, {'kind': 'k'}, {'name': 9}, MAIL)], ['mail'])     # an element that is no agent is left out

    def test_text_with_control_characters_or_markup_is_shown_as_text_of_a_fixed_length(self):
        row, = self.rows({**MAIL, 'name': 'a\x1b[2J<b>x</b>' + 'n' * 300, 'kind': '<i>k</i>\n', 'last_result': 'r\x07' + 'z' * 99})
        text = json.dumps(row)
        self.assertNotRegex(row.name + row.about + row.sentence, r'[\x00-\x1f\x7f-\x9f]')
        self.assertEqual((len(row.name), row.about, row.name[:13]), (80, '<i>k</i>?, scheduled', 'a?[2J<b>x</b>'))
        self.assertLessEqual(len(row.cells[1].value), 40 + len(', 2026-12-11 14:40 UTC')); self.assertIn('<b>x</b>', text)

    def test_a_section_that_was_not_read_gives_no_row_and_one_sentence_with_the_reason(self):
        for reason, said in (('permission_denied', 'The agents could not be read: this user has no permission to read the source.'),
                             ('command_failed', 'The agents could not be read: the command that reads the source failed.')):
            self.assertEqual(documents.agents(jd.document('list', {'agents': jd.unavailable(reason, 'agents')})), ([], said))
        self.assertEqual(documents.agents({'schema': 1}), ([], 'The document does not have the agents.'))
        self.assertEqual(documents.agents(listing()), ([], None))

    def test_the_line_under_a_view_says_when_the_document_was_made_and_by_which_nobby(self):
        self.assertEqual(documents.read_line({**listing(), 'nobby': '0.8.5'}), 'Read 2026-12-11 14:40 UTC with nobby 0.8.5.')
        self.assertEqual(documents.read_line({}), 'Read at an unknown time with nobby unknown.')

def span(i, parent, name, at, ms, sender=None, provenance='harness', tin=None, tout=None, status='unset', error=None, address=None, port=None, run=None):
    return {'span_id': i, 'parent_span_id': parent, 'name': name, 'started': f'2026-12-11T14:40:{at:06.3f}000000Z', 'ended': f'2026-12-11T14:40:{at + ms / 1000:06.3f}000000Z',
            'status': status, 'message': None, 'operation': None, 'error_type': error, 'tokens_in': tin, 'tokens_out': tout, 'provenance': provenance, 'sender': sender,
            'server_address': address, 'server_port': port, 'run_id': run}

def shown(**sections):
    base = {'agent': jd.ok(name='mail', unit='agent-mail.service', kind=None, mode='scheduled'),
            'systemd': jd.ok(active_state='failed', sub_state='failed', result='exit-code', exit_status=1, invocation_id='5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f', started='2026-12-11T14:40:00Z',
                             exited='2026-12-11T14:40:04Z', restarts=0, memory_max=None, timer={'unit': 'agent-mail.timer', 'active_state': 'active', 'last': None, 'next': '2026-12-11T15:40:00Z'}),
            'identity': jd.ok(user='_nobby-agent-mail', group='_nobby-agent-mail', uid=994, shared_with=[]),
            'grants': jd.ok(evidence='configured', recognized=True, paths=[{'option': '--ro', 'path': '/etc/nobby-agents/mail'}, {'option': '--rw', 'path': '/var/lib/nobby-agents/mail'},
                                                                         {'option': '--ro', 'path': '/usr/share/zoneinfo'}], models=['local'], credentials=['imap']),
            'network': jd.ok(policy='limited', dns=False, watch_until=None, hosts=1)}
    return jd.document('show', {**base, **sections}, now=1797000000)

def reached(policy=None, connections=None):
    return jd.document('network show', {'policy': policy or jd.ok(policy='limited', address='10.90.0.4', dns=False, watch_until=None, hosts=['example.com']),
                                        'connections': connections or jd.ok(since='today', hosts=[])}, now=1797000000)

def spans(traces=(), proxy=(), tin=0, tout=0, **more):
    return jd.document('telemetry show', {'totals': jd.ok(since='24 hours ago', tokens_in=tin, tokens_out=tout, truncated=False),
                                          'traces': jd.ok(**{'since': '24 hours ago', 'truncated': False, 'limit': None, 'traces': list(traces), **more}),
                                          'proxy_spans': jd.ok(truncated=False, spans=list(proxy))}, now=1797000000)

class PermissionsView(unittest.TestCase):
    def groups(self, *documents_): return {g.title: g for g in documents.permissions(*documents_)}

    def test_the_groups_are_the_unix_user_the_paths_by_option_the_model_services_the_credential_names_and_the_network(self):
        g = self.groups(shown(), reached())
        self.assertEqual(list(g), ['Unix user', 'Readable paths', 'Writable paths', 'Model services', 'Credential names', 'Network', 'Allowed hosts'])
        self.assertEqual([(c.title, c.value) for c in g['Unix user'].rows], [('User', '_nobby-agent-mail'), ('Group', '_nobby-agent-mail'), ('UID', '994')])
        self.assertEqual([c.value for c in g['Readable paths'].rows], ['/etc/nobby-agents/mail', '/usr/share/zoneinfo'])          # the unit's order
        self.assertEqual([c.value for c in g['Writable paths'].rows], ['/var/lib/nobby-agents/mail'])
        self.assertEqual(([c.value for c in g['Model services'].rows], [c.value for c in g['Credential names'].rows]), (['local'], ['imap']))
        self.assertEqual([(c.title, c.value) for c in g['Network'].rows], [('Policy', 'limited'), ('DNS', 'blocked')])
        self.assertIn('127.0.0.1', g['Network'].note)
        self.assertEqual([c.value for c in g['Allowed hosts'].rows], ['example.com'])
        self.assertTrue(all(x.problem is None for x in g.values()))

    def test_an_option_that_is_neither_ro_nor_rw_is_shown_with_its_option_and_other_agents_with_the_same_user_are_named(self):
        doc = shown(grants=jd.ok(evidence='configured', recognized=True, paths=[{'option': '--hide', 'path': '/srv/x'}, {'option': '--net', 'path': None}], models=[], credentials=[]),
                    identity=jd.ok(user='nobby-agents', group='nobby-agents', uid=990, shared_with=['digest', 'news']))
        g = self.groups(doc, reached())
        self.assertEqual([c.value for c in g['Other sandbox options'].rows], ['--hide /srv/x', '--net'])
        self.assertEqual((g['Readable paths'].rows, g['Readable paths'].problem), ([], None))
        self.assertEqual(g['Unix user'].note, 'Other agents with this user: digest, news.')

    def test_a_user_the_unit_file_does_not_name_is_shown_with_what_sets_it_and_so_is_an_answer_read_from_the_files(self):
        # Issue 95: the user is the one systemd runs the agent as.
        def note(**more): return self.groups(shown(identity=jd.ok(user='shared', group='shared', uid=990, shared_with=['news'], **more)), reached())['Unix user'].note
        self.assertEqual(note(source='systemd', unit_file_user=None, set_in=[], needs_reload=False), 'Other agents with this user: news.')
        self.assertEqual(note(source='systemd', unit_file_user='_nobby-agent-mail', set_in=['/etc/systemd/system/service.d/50-all.conf'], needs_reload=False),
                         'Other agents with this user: news. The unit file names _nobby-agent-mail. Set in: /etc/systemd/system/service.d/50-all.conf.')
        self.assertIn('The unit file names x. systemd has not read the unit file since it changed.', note(source='systemd', unit_file_user='x', set_in=[], needs_reload=True))
        self.assertIn('A setting outside the unit file decides.', note(source='systemd', unit_file_user='x', set_in=[], needs_reload=False))
        self.assertTrue(note(source='unit_files', unit_file_user=None, set_in=[], needs_reload=False).endswith('systemd gave no answer: this is the user the unit files name.'))
        self.assertEqual(note(), 'Other agents with this user: news.')               # a document of release 0.8.5: none of the keys
        self.assertEqual(note(source=7, unit_file_user=['x'], set_in='x', needs_reload='yes'), 'Other agents with this user: news.')     # wrong types are not shown

    def test_a_unit_that_is_not_in_the_form_nobby_writes_states_that_and_still_has_its_credential_names(self):
        g = self.groups(shown(grants=jd.ok(evidence='configured', recognized=False, paths=None, models=None, credentials=['imap'])), reached())
        for title in ('Readable paths', 'Writable paths', 'Model services'): self.assertIn('does not have the form nobby writes', g[title].problem)
        self.assertEqual(([c.value for c in g['Credential names'].rows], g['Credential names'].problem), (['imap'], None))

    def test_a_section_that_was_not_read_has_its_reason_in_place_of_its_rows(self):
        g = self.groups(shown(network=jd.unavailable('permission_denied', 'policy', 'dns', 'watch_until', 'hosts'), grants=jd.unavailable('parse_error', 'paths')),
                        reached(policy=jd.unavailable('permission_denied', 'policy', 'address', 'dns', 'watch_until', 'hosts')))
        self.assertEqual(g['Network'].problem, 'The network policy could not be read: this user has no permission to read the source.')
        self.assertEqual(g['Allowed hosts'].problem, 'The allowlist could not be read: this user has no permission to read the source.')
        for title in ('Readable paths', 'Writable paths', 'Model services', 'Credential names'): self.assertEqual(g[title].problem, 'The grants could not be read: the source cannot be parsed.')

    def test_a_command_that_has_not_finished_says_reading_and_one_that_failed_gives_its_sentence(self):
        g = self.groups(None, 'The command "nobby network show mail" did not finish in 15 seconds and was ended.')
        self.assertEqual({x.problem for t, x in g.items() if t != 'Allowed hosts'}, {'Reading.'})
        self.assertIn('did not finish in 15 seconds', g['Allowed hosts'].problem)

    def test_an_agent_with_no_allowlist_file_is_stated_as_open(self):
        g = self.groups(shown(network=jd.ok(policy='open', dns=None, watch_until=None, hosts=None)), reached(policy=jd.ok(policy='open', address=None, dns=None, watch_until=None, hosts=[])))
        self.assertEqual([(c.title, c.value) for c in g['Network'].rows], [('Policy', 'open')]); self.assertIsNone(g['Network'].note)
        self.assertEqual(g['Allowed hosts'].problem, 'The agent has no allowlist file: its network is open.')

    def test_text_of_the_documents_is_shown_as_text_of_a_fixed_length(self):
        doc = shown(grants=jd.ok(evidence='configured', recognized=True, paths=[{'option': '--ro', 'path': '/x\x1b[31m<b>' + 'y' * 500}], models=['m\n' * 90], credentials=[7, None]))
        g = self.groups(doc, reached())
        path = g['Readable paths'].rows[0].value
        self.assertEqual((len(path), '\x1b' in path, '<b>' in path), (200, False, True))
        self.assertEqual((len(g['Model services'].rows[0].value), g['Credential names'].rows), (80, []))

class ActivityView(unittest.TestCase):
    def trace(self, failed=True):
        root = dict(span('r0', None, 'invoke_agent mail', 0, 4200, 'run_span', status='error', error='exit-code'), run={'exit_code': 1})
        return {'trace_id': 'a' * 32, 'started': '2026-12-11T14:40:00.000000000Z', 'ended': '2026-12-11T14:40:04.200000000Z', 'duration': 4200, 'failed': failed, 'tokens_in': 824, 'tokens_out': 192,
                'spans': [span('h1', 'r0', 'CONNECT', 2.1, 310, 'egress_proxy', address='example.com', port=443), root,
                          span('k1', 'r0', 'chat m', 0.6, 1240, 'key_proxy', tin=412, tout=96), span('a1', 'r0', 'chat m', 0.5, 1400, None, 'agent_unit', 412, 96),
                          span('t1', 'a1', 'execute_tool x', 0.7, 20, None, 'agent_unit'), span('u1', None, 'other', 3, 5, None, 'unverified'), span('w1', 'r0', 'audit', 3.5, 5, None, 'harness')]}

    def test_the_last_invocation_is_systemds_and_names_the_unit(self):
        last = documents.activity(shown(), spans(), reached()).last
        self.assertEqual(last.title, 'Last invocation of agent-mail.service')
        self.assertEqual([(c.title, c.value, c.tone) for c in last.rows], [('State', 'failed', 'error'), ('Result', 'exit-code, exit status 1', 'error'), ('Started', '2026-12-11 14:40 UTC', None),
            ('Exited', '2026-12-11 14:40 UTC', None), ('Invocation ID', '5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f', None), ('Timer', 'active', None), ('Next run', '2026-12-11 15:40 UTC', None)])
        running = shown(systemd=jd.ok(active_state='active', sub_state='running', result=None, exit_status=None, invocation_id=None, started='2026-12-11T14:40:00Z', exited=None, restarts=2, memory_max=None, timer=None))
        self.assertEqual([(c.title, c.value, c.tone) for c in documents.activity(running, spans(), reached()).last.rows],
                         [('State', 'active, running', 'success'), ('Result', 'none yet: the unit has not exited', None), ('Started', '2026-12-11 14:40 UTC', None), ('Restarts', '2', None)])
        never = shown(systemd=jd.ok(active_state='inactive', sub_state='dead', result=None, exit_status=None, invocation_id=None, started=None, exited=None, restarts=0, memory_max=None, timer=None))
        self.assertEqual([(c.title, c.value) for c in documents.activity(never, spans(), reached()).last.rows], [('State', 'inactive, dead'), ('Result', 'no run recorded')])
        noted = shown(agent=jd.ok(name='mail', unit='agent-mail.service', kind=None, mode='triggered', triggers=['agent-mail.path', 5], timer_not_started=None,
                                  notes=[{'key': 'no_sandbox', 'text': 'its unit runs no libexec/sandbox\x1b[2J'}, {'key': 'x'}, 'y']))
        self.assertEqual([(c.title, c.value) for c in documents.activity(noted, spans(), reached()).last.rows][-2:],
                         [('Started by', 'agent-mail.path'), ('Note', documents.clean('its unit runs no libexec/sandbox\x1b[2J', 400))])
        self.assertNotIn('\x1b', documents.activity(noted, spans(), reached()).last.rows[-1].value)
        stated = shown(facts=jd.ok(running=True, invocation='ab', started_by={}, facts={}, said=[{'key': 'memory_max', 'text': 'memory: 128M. changed since this start\x1b[2J'}, {'key': 'x'}, 7,
                                                                                               {'key': 'summary', 'text': 'evidence: 10 of 11 facts agree, 1 does not'}]))
        self.assertEqual([(c.title, c.value, c.tone) for c in documents.activity(stated, spans(), reached()).last.rows][-2:],
                         [('Evidence', documents.clean('memory: 128M. changed since this start\x1b[2J', 600), None), ('Evidence', 'evidence: 10 of 11 facts agree, 1 does not', None)])
        for facts in (jd.unavailable('command_failed', 'said'), {'status': 'ok', 'said': 'text'}, {'status': 'ok'}):
            self.assertFalse([c for c in documents.activity(shown(facts=facts), spans(), reached()).last.rows if c.title == 'Evidence'])
        for facts in ('text', None, 7):                                                          # a document of another program
            self.assertFalse([c for c in documents.activity(dict(shown(), facts=facts), spans(), reached()).last.rows if c.title == 'Evidence'])

    def test_the_tokens_are_the_documents_total_once_and_a_trace_states_what_its_own_spans_state(self):
        a = documents.activity(shown(), spans([self.trace()], tin=412, tout=96), reached())
        self.assertEqual(a.tokens, '412 tokens in, 96 out since 24 hours ago. Each model call is counted once.')
        self.assertEqual(a.traces.rows[0].about, 'failed, its spans state 824 in, 192 out, trace ' + 'a' * 32)
        for n, said in ((0, ''), (1, ", 1 span of the agent's own process with the ID of a span the harness sent is not shown"), (3, ", 3 spans of the agent's own process with the ID of a span the harness sent are not shown"), ('x', '')):
            t = dict(self.trace(), displaced=n)
            self.assertEqual(documents.activity(shown(), spans([t]), reached()).traces.rows[0].about, 'failed, its spans state 824 in, 192 out, trace ' + 'a' * 32 + said, n)
        # Issue 96: one trace with more spans than the limit comes with its latest spans, and the row and the note say so.
        doc = spans([dict(self.trace(), spans_left_out=151)]); doc['traces'].update(truncated=True, limit='spans')
        a = documents.activity(shown(), doc, reached())
        self.assertTrue(a.traces.rows[0].about.endswith('151 of its earlier spans are not shown, and the times, the result and the tokens are of all of them'))
        self.assertEqual(a.traces.note, 'The trace has more spans than are shown: the limit of spans was reached. Every span of a trace: journalctl NOBBY_TRACE_ID=ID')
        doc = spans([dict(self.trace(), spans_left_out=0)]); doc['traces'].update(truncated=True, limit='spans')
        self.assertEqual(documents.activity(shown(), doc, reached()).traces.note, 'Older traces are not shown: the limit of spans was reached.')
        doc = spans(tin=22724, tout=127); doc['totals']['truncated'] = True
        self.assertEqual(documents.activity(shown(), doc, reached()).tokens, '22,724 tokens in, 127 out since 24 hours ago. Each model call is counted once. Not every stored span was read.')

    def test_each_span_is_a_line_under_its_parent_by_the_time_it_began_with_who_sent_it(self):
        self.assertIsNone(documents.activity(shown(), spans([self.trace()]), reached()).stored)
        self.assertIsNone(documents.activity(shown(), spans([self.trace()]), reached()).sent)                  # a document with no `spans` key, and 'all' below
        self.assertIsNone(documents.activity(shown(telemetry=jd.ok(state='none', spans='all', spans_set_in=None)), spans(), reached()).sent)
        a = documents.activity(shown(telemetry=jd.ok(state='none', spans='harness', spans_set_in='/etc/systemd/system/agent-mail.service')), spans(), reached())
        self.assertEqual(a.sent, '/etc/systemd/system/agent-mail.service sets NOBBY_OTEL=harness: the harness sends the run span and the spans of the key proxy and '
                                 "the egress proxy. nobby_harness.otel and nobby-agent in the agent's own process send none.")
        a = documents.activity(shown(telemetry=jd.ok(state='none', spans='none', spans_set_in=None)), spans(), reached())
        self.assertEqual(a.sent, "The agent's unit sets NOBBY_OTEL=off: no span about this agent is sent, so no trace of a run made from now is stored.")
        self.assertIsNone(documents.activity(shown(telemetry=jd.ok(state='none', spans=['none'])), spans(), reached()).sent)

    def test_a_telemetry_proxy_that_is_not_running_is_stated_with_who_receives_the_spans_and_no_trace_is_not_none(self):
        def state(active, listening=None, held=None):
            doc = spans()
            doc['telemetry_proxy'] = jd.ok(unit='nobby-telemetry-proxy.service', active_state=active, port=4318, port_listening=listening, port_held_by=held)
            return doc
        a = documents.activity(shown(), state('inactive', True, 'otelcol'), reached())
        self.assertEqual(a.stored, 'The telemetry proxy is not running: nobby-telemetry-proxy.service is inactive. '
                                   'otelcol receives the spans agents send to port 4318, and nothing is stored on this machine.')
        self.assertEqual((a.traces.rows, a.traces.problem), ([], 'None is stored for this time.'))
        self.assertTrue(documents.activity(shown(), state('inactive', True), reached()).stored.endswith('Another program receives the spans agents send to port 4318, and nothing is stored on this machine.'))
        self.assertEqual(documents.activity(shown(), state('failed', False), reached()).stored,
                         'The telemetry proxy is not running: nobby-telemetry-proxy.service is failed. Nothing listens on port 4318: every span agents send is dropped.')
        before = state('inactive', False); before['traces']['traces'] = [self.trace()]
        a = documents.activity(shown(), before, reached())
        self.assertTrue(a.stored); self.assertEqual((len(a.traces.rows), a.traces.problem), (1, None))          # traces stored before it stopped are still listed
        a = documents.activity(shown(), state('active'), reached())
        self.assertEqual((a.stored, a.traces.problem), (None, None))
        for other in ({'status': 'unavailable', 'reason': 'command_failed'}, 'x', None, {'status': 'ok'}, {'status': 'ok', 'active_state': 7}):
            doc = spans(); doc['telemetry_proxy'] = other
            self.assertIsNone(documents.activity(shown(), doc, reached()).stored)
        self.assertIsNone(documents.activity(shown(), 'The command failed.', reached()).stored)

    def test_a_trace_row_states_when_it_began_and_what_its_spans_state(self):
        t, = documents.activity(shown(), spans([self.trace()]), reached()).traces.rows
        self.assertEqual((t.title, t.tone), ('2026-12-11 14:40 UTC, 4.2 s', 'error'))
        self.assertEqual([(line.depth, line.text, line.tone) for line in t.lines], [
            (0, 'invoke_agent mail    4.2 s    failed: exit-code    sent by the harness', 'error'),
            (1, "chat m    1.4 s    412 in, 96 out    sent by the agent's unit", None),
            (2, "execute_tool x    20 ms    sent by the agent's unit", None),
            (1, 'chat m    1.2 s    412 in, 96 out    sent by the key proxy', None),
            (1, 'CONNECT example.com:443    310 ms    sent by the egress proxy', None),
            (1, 'audit    5 ms    sent by the harness', None),
            (0, 'other    5 ms    sender not verified', None)])

    def test_a_span_of_a_document_without_the_sender_key_is_labelled_from_its_provenance_and_a_later_word_as_itself(self):
        s = span('k1', None, 'chat m', 0, 10); del s['sender']
        t = {'trace_id': 'b' * 32, 'started': None, 'duration': None, 'failed': False, 'tokens_in': 0, 'tokens_out': 0, 'spans': [s, span('z', None, 'n', 1, 1, 'later_sender', 'later_word')]}
        got, = documents.activity(shown(), spans([t]), reached()).traces.rows
        self.assertEqual([line.text for line in got.lines], ['chat m    10 ms    sent by the harness', 'n    1 ms    later_word'])
        self.assertEqual((got.title, got.about), ('unknown time', 'not failed, trace ' + 'b' * 32))

    def test_spans_whose_parents_form_a_cycle_are_each_shown_once(self):
        t = {'trace_id': 'c' * 32, 'spans': [span('a', 'b', 'one', 0, 1), span('b', 'a', 'two', 1, 1), span('s', 's', 'self', 2, 1), 'not a span']}
        got, = documents.activity(shown(), spans([t]), reached()).traces.rows
        self.assertEqual(sorted(line.text.split()[0] for line in got.lines), ['one', 'self', 'two'])

    def test_the_proxies_single_spans_are_groups_by_run_id_in_the_documents_order_each_line_with_its_time(self):
        proxy = [dict(span('k2', None, 'chat m', 22, 2120, 'key_proxy', tin=5, tout=1, run='run-2'), trace_id='1' * 32),
                 dict(span('h1', None, 'CONNECT', 21, 31, 'egress_proxy', status='error', error='host-not-allowed', address='example.org', port=443, run='run-2'), trace_id='2' * 32),
                 dict(span('k1', None, 'chat m', 3, 1480, 'key_proxy', tin=5, tout=1, run='run-1'), trace_id='3' * 32), dict(span('k0', None, 'chat m', 1, 10, 'key_proxy'), trace_id='4' * 32)]
        a = documents.activity(shown(), spans(proxy=proxy), reached())
        self.assertEqual([g.title for g in a.proxy], ['Run ID run-2', 'Run ID run-1', 'No run ID'])
        self.assertEqual([(line.text, line.tone) for line in a.proxy[0].rows], [('2026-12-11 14:40 UTC  chat m    2.1 s    5 in, 1 out    sent by the key proxy', None),
            ('2026-12-11 14:40 UTC  CONNECT example.org:443    31 ms    failed: host-not-allowed    sent by the egress proxy', 'error')])
        self.assertIsNone(a.proxy_note)
        doc = spans(proxy=proxy); doc['proxy_spans']['truncated'] = True
        self.assertEqual(documents.activity(shown(), doc, reached()).proxy_note, 'The latest 500 are shown.')

    def test_the_egress_proxys_counts_are_a_list_for_each_host_with_its_time_range_and_a_row_not_attributed_to_the_agent(self):
        hosts = [{'host': '-', 'allowed': 0, 'watched': 0, 'refused': 2, 'reasons': ['unidentified']}, {'host': 'example.com', 'allowed': 1400, 'watched': 0, 'refused': 0, 'reasons': []},
                 {'host': 'example.org', 'allowed': 0, 'watched': 0, 'refused': 3, 'reasons': ['host-not-allowed']}]
        c = documents.activity(shown(), spans(), reached(connections=jd.ok(since='today', hosts=hosts))).connections
        self.assertEqual(c.title, 'Connections through the egress proxy since today')
        self.assertEqual([(x.title, x.value, x.tone) for x in c.rows], [('Refused before a request was read, not attributed to the agent', '0 allowed, 0 watched, 2 refused (unidentified)', 'error'),
            ('example.com', '1,400 allowed, 0 watched, 0 refused', None), ('example.org', '0 allowed, 0 watched, 3 refused (host-not-allowed)', 'error')])

    def test_a_user_who_cannot_read_the_system_journal_sees_the_last_invocation_and_one_sentence_for_each_section_not_read(self):
        no = lambda *keys: jd.unavailable('permission_denied', *keys)
        telemetry = jd.document('telemetry show', {'totals': no('since', 'tokens_in', 'tokens_out', 'truncated'), 'traces': no('since', 'truncated', 'limit', 'traces'), 'proxy_spans': no('truncated', 'spans')}, now=1797000000)
        a = documents.activity(shown(), telemetry, reached(connections=no('since', 'hosts')))
        self.assertEqual(len(a.last.rows), 7)
        said = 'could not be read: this user has no permission to read the source.'
        self.assertEqual((a.tokens, a.traces.problem, a.proxy_note, a.connections.problem), (f'The tokens {said}', f'The traces {said}',
                         f'The spans of the key proxy and the egress proxy {said}', f'The connections {said}'))
        self.assertEqual((a.traces.rows, a.proxy), ([], []))

    def test_a_command_that_failed_gives_its_sentence_once_for_the_traces_and_one_not_finished_says_reading(self):
        a = documents.activity(None, 'The command "nobby telemetry show mail" could not be started.', None)
        self.assertEqual((a.last.title, a.last.problem, a.connections.problem), ("The unit's last invocation", 'Reading.', 'Reading.'))
        self.assertEqual((a.tokens, a.traces.problem, a.proxy, a.proxy_note), ('The command "nobby telemetry show mail" could not be started.',) * 2 + ([], None))

    def test_the_limit_a_document_reached_is_stated_under_the_traces(self):
        for limit, said in (('traces', 'The latest 1 traces are shown.'), ('spans', 'Older traces are not shown: the limit of spans was reached.'),
                            ('entries', 'Older traces are not shown: the limit of journal entries read was reached.'), ('later', 'Older traces are not shown.')):
            self.assertEqual(documents.activity(shown(), spans([self.trace()], truncated=True, limit=limit), reached()).traces.note, said)
        self.assertIsNone(documents.activity(shown(), spans([self.trace()]), reached()).traces.note)

    def test_documents_of_no_expected_form_give_text_and_never_raise(self):
        for bad in ({}, {'traces': 7, 'totals': [], 'proxy_spans': 'x'}, {'traces': {'status': 'ok', 'traces': [7, {'spans': 7}, {'spans': [{'started': 7, 'ended': [], 'span_id': {}}]}]},
                    'totals': {'status': 'ok', 'tokens_in': 'many'}, 'proxy_spans': {'status': 'ok', 'spans': [None, {'run_id': 9}]}}):
            a = documents.activity(bad, bad, bad)
            self.assertIsInstance(a.tokens, str); documents.permissions(bad, bad)
        self.assertEqual(a.tokens, 'unknown tokens in, unknown out since unknown. Each model call is counted once.')

class Boundary(unittest.TestCase):
    def test_nobby_desktop_imports_nothing_of_nobby_harness_and_client_and_documents_import_no_gi(self):
        self.assertNotIn('gi', sys.modules); self.assertNotIn('gi.repository', sys.modules)
        top = os.path.join(REPO, 'desktop')
        files = [os.path.join(d, f) for d, _, fs in os.walk(top) for f in fs if f.endswith('.py') or os.path.basename(d) == 'bin']
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            with open(path) as f: text = f.read()
            self.assertIsNone(re.search(r'^\s*(import|from)\s+nobby_harness\b', text, re.M), path)
            self.assertNotIn('shell=True', text, path); self.assertNotIn('os.system', text, path)

    def test_a_process_is_started_in_client_py_and_in_no_other_file(self):
        top = os.path.join(REPO, 'desktop', 'nobby_desktop')
        for name in sorted(os.listdir(top)):
            if not name.endswith('.py') or name == 'client.py': continue
            with open(os.path.join(top, name)) as f: text = f.read()
            for word in ('Subprocess', 'subprocess', 'spawn', 'Popen', 'os.exec'): self.assertNotIn(word, text, (name, word))
            self.assertIsNone(re.search(r'^\s*(import|from)\s+.*\bsocket\b', text, re.M), name)

CMD = ['/usr/bin/python3', '/home/me/bot/run.py']

def preview(**values):
    """An adopt preview document: nobby's defaults for a scheduled agent in place, with these values given."""
    shown = {'code': '/home/me/bot', 'copy': False, 'user': '_nobby-agent-bot', 'ro': [], 'rw': [], 'model': None, 'mode': 'scheduled', 'memory': None,
             'cgroup': None, 'network': 'limited', 'every': 'hourly', 'kind': None, 'keys': None, 'telemetry': False, 'run': True}
    section = {k: {'value': values.get(k, v), 'source': 'given' if k in values else 'default'} for k, v in shown.items()}
    return jd.document('adopt', {
        'values': jd.ok(**section, choices={'model': ['local'], 'kind': ['hermes', 'openclaw']}),
        'unit': jd.ok(path='/etc/systemd/system/agent-bot.service', text='[Unit]\nDescription=Agent: bot\n', timer_path='/etc/systemd/system/agent-bot.timer',
                      timer_text='[Timer]\nOnCalendar=hourly\n', sha256='c' * 64),
        'mounts': jd.ok(mounts=[{'path': '/home/me/bot', 'owner': 'me', 'group': 'me', 'foreign_count': 2, 'foreign_first': '/home/me/bot/x'}]),
        'network': jd.ok(policy='limited', hosts=['models.example'], private_address=None),
        'effects': jd.ok(effects=[{'effect': 'create_user', 'detail': '_nobby-agent-bot'}, {'effect': 'start_mounts', 'detail': '1 mount unit'},
                                  {'effect': 'write_unit', 'detail': '/etc/systemd/system/agent-bot.service'}, {'effect': 'limit_network', 'detail': None},
                                  {'effect': 'run_once', 'detail': 'agent-bot.service'}, {'effect': 'of_a_later_nobby', 'detail': 'x'}])}, now=1797000000)

def applied(status=0, *steps):
    steps = steps or (('write_unit', 'done', None), ('run_once', 'done', None))
    return jd.document('adopt', {'result': jd.ok(exit_status=status, steps=[{'step': s, 'status': how, 'message': m} for s, how, m in steps], output=['x'])}, now=1797000000)

class AdoptRequests(unittest.TestCase):
    def test_the_preview_runs_as_this_user_with_preview_and_json_before_the_two_dashes(self):
        req = client.adopt('bot', CMD)
        self.assertEqual(req.argv, ['/usr/bin/nobby', 'adopt', 'bot', '--preview', '--json', '--', *CMD])
        self.assertEqual((req.command, req.privileged, client.text_form(req)), ('adopt', False, 'nobby adopt bot --preview -- /usr/bin/python3 /home/me/bot/run.py'))

    def test_the_apply_runs_through_pkexec_with_yes_expect_and_json_and_its_text_form_is_the_sudo_command(self):
        req = client.adopt('bot', CMD, {'copy': True}, 'c' * 64)
        self.assertEqual(req.argv, ['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/nobby', 'adopt', 'bot', '--copy', '--yes', '--expect', 'c' * 64, '--json', '--', *CMD])
        self.assertEqual((req.privileged, client.text_form(req)), (True, 'sudo nobby adopt bot --copy -- /usr/bin/python3 /home/me/bot/run.py'))
        for sha in ('', 'c' * 63, 'C' * 64, '--yes', 5): self.assertRaises(ValueError, client.adopt, 'bot', CMD, {}, sha)

    def test_only_a_value_the_owner_changed_is_sent_each_as_its_option_in_one_order(self):
        self.assertEqual(client.adopt('bot', CMD, {}).argv[3:5], ['--preview', '--json'])
        edited = {'run': False, 'telemetry': False, 'keys': 'local', 'kind': 'hermes', 'network': 'open', 'cgroup': 'g', 'memory': '4G', 'every': 'daily', 'mode': 'daemon',
                  'model': 'local', 'rw': ['/srv/out'], 'ro': ['/srv/a', '/srv/b c'], 'user': 'me', 'copy': False, 'code': '/home/me/bot'}
        self.assertEqual(client.adopt('bot', CMD, edited).argv[3:-5],
                         ['--code', '/home/me/bot', '--in-place', '--user', 'me', '--ro', '/srv/a', '--ro', '/srv/b c', '--rw', '/srv/out', '--model', 'local', '--daemon',
                          '--every', 'daily', '--memory', '4G', '--cgroup', 'g', '--network', 'open', '--kind', 'hermes', '--keys', 'local', '--no-telemetry', '--no-run'])
        for edited, options in (({'model': None}, ['--no-model']), ({'mode': 'scheduled'}, []), ({'telemetry': True}, []), ({'run': True}, []), ({'ro': []}, [])):
            self.assertEqual(client.adopt('bot', CMD, edited).argv[3:-5], options, edited)

    def test_a_word_of_the_agents_command_is_passed_as_it_is_after_the_two_dashes_json_included(self):
        req = client.adopt('bot', ['/usr/bin/tool', '--json', '--yes', 'a b'], {}, 'c' * 64)
        self.assertEqual(req.argv[req.argv.index('--') + 1:], ['/usr/bin/tool', '--json', '--yes', 'a b'])
        self.assertEqual(client.text_form(req), "sudo nobby adopt bot -- /usr/bin/tool --json --yes 'a b'")

    def test_a_name_a_word_a_key_or_a_value_that_is_not_given_to_nobby_is_refused(self):
        for name in ('', 'Bot', '-x', 'a b', '--yes', None): self.assertRaises(ValueError, client.adopt, name, CMD)
        for command in ([], None, [''], ['-x'], ['/bin/a', 'b\nc'], ['/bin/a', 3], '/bin/a'): self.assertRaises(ValueError, client.adopt, 'bot', command)
        for edited in ({'expect': 'x'}, {'yes': True}, {'user': '--yes'}, {'user': ''}, {'code': 'a\x00b'}, {'network': 'none'}, {'mode': 'other'}, {'copy': 'yes'},
                       {'ro': '/srv/a'}, {'ro': ['--rw']}, {'run': None}, {'every': 5}):
            self.assertRaises(ValueError, client.adopt, 'bot', CMD, edited)
        self.assertRaises(ValueError, client.request, 'adopt', 'bot')

    def test_a_command_typed_on_one_line_is_split_as_a_shell_splits_it_and_nothing_is_expanded(self):
        self.assertEqual(client.words("/usr/bin/python3  '/home/me/my bot/run.py' $HOME *"), ['/usr/bin/python3', '/home/me/my bot/run.py', '$HOME', '*'])
        self.assertEqual(client.words('  '), [])
        self.assertRaises(ValueError, client.words, "/bin/a 'b")

class AdoptOutcomes(unittest.TestCase):
    def setUp(self):
        self.read, self.write = client.adopt('bot', CMD), client.adopt('bot', CMD, {}, 'c' * 64)

    def test_a_dismissed_authentication_and_no_authentication_agent_are_failures_that_say_nothing_was_changed(self):
        dismissed = client.interpret(self.write, client.Outcome(b'', 126, None, b'Error executing command as another user: Request dismissed\n'))
        self.assertEqual((dismissed.failure.code, dismissed.document), ('not_authorized', None)); self.assertIn('Nothing was changed', dismissed.failure.message)
        self.assertIn('Request dismissed', dismissed.stderr)
        none = client.interpret(self.write, client.Outcome(b'', 127, None))
        self.assertEqual(none.failure.code, 'no_authorization'); self.assertIn('sudo nobby adopt bot -- /usr/bin/python3 /home/me/bot/run.py', none.failure.message)
        self.assertEqual(client.interpret(self.read, client.Outcome(b'', 126, None)).failure.code, 'not_json')        # only an apply goes through pkexec

    def test_a_refusal_and_a_changed_unit_are_failures_with_nobbys_code_and_sentence(self):
        for code in ('refused', 'preview_changed'):
            got = client.interpret(self.write, printed(jd.error('adopt', code, 'nobby adopt: the sentence.'), 1))
            self.assertEqual((got.failure.code, got.failure.message), (code, 'nobby adopt: the sentence.'))

    def test_a_result_document_is_the_result_also_when_a_step_failed_with_what_was_printed_on_standard_error(self):
        out = printed(applied(3, ('write_unit', 'done', None), ('run_once', 'failed', 'Its first run ended with exit status 3.')), 3)
        got = client.interpret(self.write, out._replace(stderr=b'from the agent\n\x1b[31mred\x00\n'))
        self.assertIsNone(got.failure); self.assertEqual(got.document['result']['exit_status'], 3)
        self.assertEqual(got.stderr, 'from the agent\n?[31mred?\n')
        self.assertEqual(client.interpret(self.read, printed(preview())).stderr, '')

    def test_pkexec_or_nobby_that_is_not_installed_is_one_sentence_with_the_sudo_command(self):
        got = client.interpret(self.write, client.Outcome(b'', None, 'not_installed'))
        self.assertEqual(got.failure.code, 'not_installed')
        for word in ('/usr/bin/pkexec', '/usr/bin/nobby', 'Nothing was changed', 'sudo nobby adopt bot'): self.assertIn(word, got.failure.message)

class AdoptView(unittest.TestCase):
    def test_the_advanced_form_has_one_row_for_each_value_prefilled_and_marks_what_the_owner_gave(self):
        fields, problem = documents.adopt_form(preview(copy=True, ro=['/srv/a', '/srv/b']))
        by = {f.key: f for f in fields}
        self.assertIsNone(problem)
        self.assertEqual([f.key for f in fields], ['code', 'copy', 'user', 'ro', 'rw', 'model', 'mode', 'every', 'network', 'kind', 'keys', 'telemetry', 'run'])
        self.assertEqual((by['code'].kind, by['code'].value, by['code'].given), ('text', '/home/me/bot', False))
        self.assertEqual((by['copy'].kind, by['copy'].value, by['copy'].given), ('switch', True, True))
        self.assertEqual((by['ro'].kind, by['ro'].value, by['rw'].value), ('paths', ['/srv/a', '/srv/b'], []))
        self.assertEqual((by['model'].value, by['model'].choices), ('none', ('none', 'local')))
        self.assertEqual((by['kind'].value, by['kind'].choices, by['mode'].choices, by['network'].choices),
                         ('none', ('none', 'hermes', 'openclaw'), ('scheduled', 'daemon'), ('limited', 'open')))
        self.assertEqual((by['keys'].value, by['run'].value, by['telemetry'].value), ('', True, False))
        for key, title, kind, about in documents._FIELDS: self.assertIn(key, client.ADOPT)       # every row can be sent back as an option

    def test_a_daemon_agent_has_memory_and_cgroup_in_place_of_the_schedule_and_a_value_nobby_gives_is_among_the_choices(self):
        fields, _ = documents.adopt_form(preview(mode='daemon', memory='2G', model='remote'))
        by = {f.key: f for f in fields}
        self.assertNotIn('every', by); self.assertEqual((by['memory'].value, by['cgroup'].value), ('2G', ''))
        self.assertEqual((by['model'].value, by['model'].choices), ('remote', ('none', 'local', 'remote')))

    def test_the_plan_has_the_unit_as_nobby_gave_it_its_sha256_and_one_line_for_each_effect_mount_and_the_network(self):
        plan, problem = documents.adopt_plan(preview())
        self.assertIsNone(problem)
        self.assertEqual((plan.unit_path, plan.unit_text, plan.timer_path, plan.sha256), ('/etc/systemd/system/agent-bot.service', '[Unit]\nDescription=Agent: bot\n', '/etc/systemd/system/agent-bot.timer', 'c' * 64))
        self.assertEqual(plan.effects, ['Creates the Unix user _nobby-agent-bot', 'Starts 1 mount unit, for directories of another user', 'Writes /etc/systemd/system/agent-bot.service',
                                        'Limits its network to this machine. Its list of hosts is empty', 'Runs the agent once, as agent-bot.service', 'of_a_later_nobby: x'])
        self.assertEqual(len(plan.mounts), 1); self.assertIn('/home/me/bot: owned by me, group me', plan.mounts[0]); self.assertIn('2 entries there have another owner', plan.mounts[0])
        self.assertEqual(plan.network, 'Limited: it reaches this machine and models.example.')

    def test_a_preview_without_its_values_or_its_unit_gives_one_sentence_and_no_row(self):
        doc = preview(); doc['values'] = jd.unavailable('permission_denied'); del doc['unit']
        self.assertEqual(documents.adopt_form(doc), ([], 'The values of the adopt could not be read: this user has no permission to read the source.'))
        self.assertEqual(documents.adopt_plan(doc), (None, 'The document does not have the unit of the adopt.'))
        doc = preview(); doc['unit']['sha256'] = None
        self.assertEqual(documents.adopt_plan(doc)[0], None)
        for junk in (None, 'x', [], {}): self.assertEqual(documents.adopt_form(junk)[0], []); self.assertIsNone(documents.adopt_plan(junk)[0])

    def test_the_result_has_one_line_for_each_step_with_its_status_as_text_and_the_sentence_of_a_failed_one(self):
        done = documents.adopt_result(applied())
        self.assertEqual((done.ok, done.title, [(l.text, l.tone) for l in done.steps]), (True, 'The agent is adopted', [('Write the unit: done', 'success'), ('Run the agent once: done', 'success')]))
        failed = documents.adopt_result(applied(3, ('write_unit', 'done', None), ('run_once', 'failed', 'Its first run ended with exit status 3.\x07')))
        self.assertEqual((failed.ok, failed.title), (False, 'The adopt did not finish as previewed'))
        self.assertEqual([(l.text, l.depth, l.tone) for l in failed.steps], [('Write the unit: done', 0, 'success'), ('Run the agent once: failed', 0, 'error'),
                                                                             ('Its first run ended with exit status 3.?', 1, None), ('Exit status 3', 0, 'error')])
        self.assertFalse(documents.adopt_result({'result': 'x'}).ok); self.assertFalse(documents.adopt_result(None).ok)

def paths_preview(changed=True, restarted=False, state='inactive', access='unavailable'):
    return jd.document('paths add', {
        'changes': jd.ok(changes=[{'path': '/srv/a', 'option': '--ro', 'change': 'added'}]),
        'unit': jd.ok(path='/etc/systemd/system/agent-bot.service', text='x', timer_path=None, timer_text=None, sha256='d' * 64, changed=changed),
        'mounts': jd.ok(replaced=restarted, mounts=[{'path': '/srv/a', 'owner': 'me', 'group': 'me', 'new': True, 'foreign_count': 0, 'foreign_first': None}] if restarted else []),
        'access': jd.unavailable('permission_denied') if access == 'unavailable' else jd.ok(paths=[]),
        'effects': jd.ok(effects=[{'effect': 'stop', 'detail': 'agent-bot.service'}, {'effect': 'write_unit', 'detail': '/etc/systemd/system/agent-bot.service'},
                                  {'effect': 'daemon_reload', 'detail': None}]),
        'service': jd.ok(unit='agent-bot.service', active_state=state, restarted=restarted)}, now=1797000000)

def remove_preview(count=None):
    return jd.document('remove', {
        'deletes': jd.ok(paths=[{'path': '/etc/systemd/system/agent-bot.service', 'what': 'its unit'}], sha256='e' * 64, purge=False),
        'keeps': jd.ok(paths=[{'path': '/etc/nobby-agents/bot/', 'what': 'its settings'}], user='_nobby-agent-bot'),
        'tokens': dict(jd.unavailable('permission_denied'), count=None) if count is None else jd.ok(count=count),
        'effects': jd.ok(effects=[{'effect': 'stop', 'detail': 'agent-bot.service'}, {'effect': 'revoke_tokens', 'detail': None}, {'effect': 'delete', 'detail': None}])}, now=1797000000)

class ChangeRequests(unittest.TestCase):
    def test_paths_add_and_remove_have_a_preview_as_this_user_and_an_apply_through_pkexec(self):
        self.assertEqual(client.paths_add('bot', ['/srv/a'], ['/srv/b c']).argv, ['/usr/bin/nobby', 'paths', 'add', 'bot', '--ro', '/srv/a', '--rw', '/srv/b c', '--preview', '--json'])
        req = client.paths_add('bot', [], ['/srv/b c'], 'd' * 64)
        self.assertEqual(req.argv, ['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/nobby', 'paths', 'add', 'bot', '--rw', '/srv/b c', '--yes', '--expect', 'd' * 64, '--json'])
        self.assertEqual((req.command, req.privileged, req.plain, client.text_form(req)), ('paths add', True, False, "sudo nobby paths add bot --rw '/srv/b c'"))
        self.assertEqual(client.paths_remove('bot', ['/srv/a']).argv, ['/usr/bin/nobby', 'paths', 'remove', 'bot', '/srv/a', '--preview', '--json'])
        req = client.paths_remove('bot', ['/srv/a'], 'd' * 64)
        self.assertEqual((req.argv[:6], client.text_form(req)), (['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/nobby', 'paths', 'remove', 'bot'], 'sudo nobby paths remove bot /srv/a'))
        self.assertEqual(client.text_form(client.paths_remove('bot', ['/srv/a'])), 'nobby paths remove bot /srv/a --preview')

    def test_remove_has_purge_only_when_asked(self):
        self.assertEqual(client.remove('bot').argv, ['/usr/bin/nobby', 'remove', 'bot', '--preview', '--json'])
        req = client.remove('bot', True, 'e' * 64)
        self.assertEqual(req.argv, ['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/nobby', 'remove', 'bot', '--purge', '--yes', '--expect', 'e' * 64, '--json'])
        self.assertEqual(client.text_form(req), 'sudo nobby remove bot --purge')

    def test_run_once_and_systemctl_are_privileged_and_plain(self):
        req = client.run_once('bot')
        self.assertEqual((req.argv, req.privileged, req.plain, client.text_form(req)), (['/usr/bin/pkexec', '--disable-internal-agent', '/usr/bin/nobby', 'run', 'bot'], True, True, 'sudo nobby run bot'))
        for verb, words in (('start', ['start']), ('stop', ['stop']), ('restart', ['restart']), ('enable', ['enable', '--now']), ('disable', ['disable', '--now'])):
            req = client.systemctl(verb, 'agent-bot.timer')
            self.assertEqual((req.argv, req.privileged, req.plain), (['/usr/bin/systemctl', *words, 'agent-bot.timer'], True, True))
        self.assertEqual(client.text_form(client.systemctl('enable', 'agent-bot.service')), 'sudo systemctl enable --now agent-bot.service')

    def test_what_is_not_an_agent_a_path_a_verb_or_an_agents_unit_is_refused(self):
        for call in (lambda: client.paths_add('Bot', ['/a']), lambda: client.paths_add('bot'), lambda: client.paths_add('bot', ['--yes']), lambda: client.paths_add('bot', '/a'),
                     lambda: client.paths_add('bot', ['/a'], expect='x'), lambda: client.paths_remove('bot', []), lambda: client.paths_remove('bot', ['-x']), lambda: client.paths_remove('bot', ['a\nb']),
                     lambda: client.remove('--purge'), lambda: client.remove('bot', 'yes'), lambda: client.run_once('a b'), lambda: client.run_once('--yes'),
                     lambda: client.systemctl('kill', 'agent-bot.service'), lambda: client.systemctl('start', 'sshd.service'), lambda: client.systemctl('start', 'agent-bot.service --now'),
                     lambda: client.systemctl('start', 'agent-bot.mount'), lambda: client.systemctl('daemon-reload', 'agent-bot.service'), lambda: client.systemctl('start', None)):
            self.assertRaises(ValueError, call)

class ChangeOutcomes(unittest.TestCase):
    def test_systemctl_that_fails_is_a_failure_with_its_exit_status_and_the_first_line_it_printed(self):
        got = client.interpret(client.systemctl('stop', 'agent-bot.service'), client.Outcome(b'', 4, None, b'Failed to stop agent-bot.service: Access denied\nSee system logs.\n'))
        self.assertEqual((got.failure.code, got.failure.message), ('failed', '"systemctl stop agent-bot.service" did not succeed (exit status 4). Failed to stop agent-bot.service: Access denied'))
        ok = client.interpret(client.systemctl('stop', 'agent-bot.service'), client.Outcome(b'', 0, None, b''))
        self.assertEqual((ok.failure, ok.document, ok.status), (None, None, 0))
        self.assertEqual(client.interpret(client.systemctl('stop', 'agent-bot.service'), client.Outcome(b'', 126, None, b'')).failure.code, 'failed')       # 126 is pkexec's only through pkexec

    def test_nobby_run_gives_its_exit_status_and_what_it_printed_and_pkexecs_refusals_are_failures(self):
        run = client.run_once('bot')
        got = client.interpret(run, client.Outcome(b'hello\x1b[0m\nstatus 3, 0.1 seconds\n', 3, None, b'warned\n'))
        self.assertEqual((got.failure, got.document, got.status, got.output, got.stderr), (None, None, 3, 'hello?[0m\nstatus 3, 0.1 seconds\n', 'warned\n'))
        self.assertEqual(client.interpret(run, client.Outcome(b'', 126, None, b'')).failure.code, 'not_authorized')
        self.assertEqual(client.interpret(run, client.Outcome(b'', 127, None, b'')).failure.code, 'no_authorization')
        self.assertEqual(client.interpret(run, client.Outcome(b'x', None, None, b'')).failure.code, 'failed')
        missing = client.interpret(client.systemctl('start', 'agent-bot.service'), client.Outcome(b'', None, 'not_installed'))
        self.assertIn('/usr/bin/systemctl is not installed', missing.failure.message); self.assertNotIn(' or ', missing.failure.message.split(',')[0])

    def test_a_preview_and_a_result_of_paths_and_remove_are_read_as_documents_of_their_command(self):
        self.assertIsNone(client.interpret(client.paths_add('bot', ['/srv/a']), printed(paths_preview())).failure)
        self.assertEqual(client.interpret(client.remove('bot'), printed(paths_preview())).failure.code, 'not_json')            # the document of another command
        self.assertIsNone(client.interpret(client.remove('bot'), printed(remove_preview())).failure)

class FormRevisions(unittest.TestCase):
    """Issue 93. The dialogs' use of this in app.py needs GTK and is not run by a test."""
    def test_a_result_is_used_only_while_the_form_has_the_revision_it_was_requested_for(self):
        form = client.Revisions()
        first = form.now
        self.assertTrue(form.current(first))
        self.assertEqual(form.changed(), first + 1)                      # a value changed while the first preview was being read
        self.assertFalse(form.current(first)); self.assertTrue(form.current(form.now))
        second = form.now; form.changed(); form.changed()
        self.assertEqual([form.current(r) for r in (first, second, form.now)], [False, False, True])

    def test_both_dialogs_count_a_revision_when_a_value_changes_and_discard_a_result_of_another(self):
        with open(os.path.join(REPO, 'desktop', 'nobby_desktop', 'app.py')) as f: text = f.read()
        self.assertEqual(text.count('self.revisions = client.Revisions()'), 2)
        self.assertEqual(text.count('self.revisions.changed()'), 3)        # and a text row of Advanced that is typed in
        # An Advanced text row sends its value at "apply". Typed and not applied, it left the preview shown, and
        # Adopt, valid for values the form no longer showed (an outside review of f2be888).
        self.assertIn("row.connect('changed', lambda r: self.typing(f.key))", text)
        typing = text[text.index('    def typing(self, key):'):text.index('    def edit(self, key, value):')]
        for line in ('self.unapplied.add(key)', 'self.current = None; self.adopt.set_sensitive(False); self.revisions.changed()'): self.assertIn(line, typing)
        self.assertIn('if self.unapplied: return self.say(UNAPPLIED)', text[text.index('    def previewed(self, revision, asked, result):'):text.index('    def fill(self, fields):')])
        self.assertEqual(text.count('if not self.revisions.current(revision) or'), 2)
        self.assertEqual(text.count('revision=self.revisions.now: self.previewed(revision, '), 2)


class ChangeView(unittest.TestCase):
    def test_the_plan_of_a_change_of_paths_states_the_change_whether_the_agent_restarts_and_each_effect(self):
        change, problem = documents.paths_plan(paths_preview())
        self.assertEqual((problem, change.sha256, change.changed), (None, 'd' * 64, True))
        parts = {p.title: p.lines for p in change.parts}
        self.assertEqual(parts['The change to its paths'], ['/srv/a: added (--ro)'])
        self.assertEqual(parts['The agent'], ['agent-bot.service is inactive. The change applies from its next run.'])
        self.assertIn("Whether the agent's user can reach the path", parts)
        self.assertEqual(parts['What applying it does, in order'], ['Stops agent-bot.service', 'Writes /etc/systemd/system/agent-bot.service', 'Reloads systemd'])
        self.assertNotIn('Its mount units are written again', parts)

    def test_a_restart_a_running_agent_that_is_not_restarted_and_nothing_to_change_are_each_stated(self):
        restarted = {p.title: p.lines for p in documents.paths_plan(paths_preview(restarted=True, state='active', access='ok'))[0].parts}
        self.assertIn('It is restarted', restarted['The agent'][0]); self.assertEqual(restarted['Its mount units are written again'], ['/srv/a: owned by me, group me, new'])
        self.assertNotIn("Whether the agent's user can reach the path", restarted)
        kept = {p.title: p.lines for p in documents.paths_plan(paths_preview(state='active'))[0].parts}
        self.assertIn('keeps the paths it started with', kept['The agent'][0])
        self.assertFalse(documents.paths_plan(paths_preview(changed=False))[0].changed)
        doc = paths_preview(); del doc['unit']
        self.assertEqual(documents.paths_plan(doc), (None, 'The document does not have the unit of the change.'))
        for junk in (None, 'x', {}): self.assertIsNone(documents.paths_plan(junk)[0]); self.assertIsNone(documents.remove_plan(junk)[0])

    def test_the_plan_of_a_removal_lists_what_is_deleted_and_kept_and_never_a_number_of_tokens_that_was_not_read(self):
        change, problem = documents.remove_plan(remove_preview())
        parts = {p.title: p.lines for p in change.parts}
        self.assertEqual((problem, change.sha256, change.changed), (None, 'e' * 64, True))
        self.assertEqual(parts['It deletes'], ['/etc/systemd/system/agent-bot.service: its unit'])
        self.assertEqual(parts['It keeps'], ['/etc/nobby-agents/bot/: its settings', 'The Unix user _nobby-agent-bot: the harness never deletes a user'])
        self.assertEqual(parts['Its key proxy tokens'], ['They are revoked. Their number is not readable without root; the result states it.'])
        self.assertEqual({p.title: p.lines for p in documents.remove_plan(remove_preview(0))[0].parts}['Its key proxy tokens'], ['It has none.'])
        self.assertEqual({p.title: p.lines for p in documents.remove_plan(remove_preview(3))[0].parts}['Its key proxy tokens'], ['3 are revoked.'])

    def test_the_plan_of_a_removal_states_the_sections_the_lines_and_each_restart_of_a_shared_service_and_says_when_they_were_not_read(self):
        title = 'Shared services and approval rules'
        self.assertNotIn(title, {p.title for p in documents.remove_plan(remove_preview())[0].parts})          # a document of release 0.8.6.1 has no such section
        doc = remove_preview()
        doc['authority'] = {'status': 'ok', 'services': ['index', 'calendar'], 'services_path': '/etc/nobby-agents/services.conf', 'services_text': '',
                            'sockets': ['calendar', 'index'], 'restarts': ['nobby-service@index.service'],
                            'standing': ['bot.send'], 'standing_path': '/etc/nobby-agents/approvals.conf', 'standing_text': ''}
        doc['effects']['effects'] += [{'effect': 'revoke_services', 'detail': {'path': '/etc/nobby-agents/services.conf', 'sections': ['index', 'calendar']}}, {'effect': 'stop_serving', 'detail': ['nobby-service@index.service']}]
        parts = {p.title: p.lines for p in documents.remove_plan(doc)[0].parts}
        self.assertEqual(parts[title], ['Its name is taken out of [index], [calendar] in /etc/nobby-agents/services.conf',
                                        'nobby-service@index.service is restarted: a call of another agent that is in progress at that service is ended',
                                        'These lines of [standing] in /etc/nobby-agents/approvals.conf are removed: bot.send'])
        self.assertEqual(parts['What removing it does, in order'][-2:], ['Takes its name out of services.conf', 'Ends its socket at each shared service'])
        doc['authority'] = {'status': 'unavailable', 'reason': 'permission_denied', 'services': None}
        self.assertIn('not readable without root', {p.title: p.lines for p in documents.remove_plan(doc)[0].parts}[title][0])
        doc['authority'] = {'status': 'ok', 'services': [], 'sockets': [], 'restarts': [], 'standing': []}
        self.assertNotIn(title, {p.title for p in documents.remove_plan(doc)[0].parts})
        records = 'Its approval requests and decisions'
        self.assertNotIn(records, {p.title for p in documents.remove_plan(doc)[0].parts})
        doc['approvals'] = {'status': 'ok', 'path': '/var/lib/nobby-agents-harness/approvals/bot', 'retired_to': '/var/lib/nobby-agents-harness/approvals-removed'}
        self.assertEqual({p.title: p.lines for p in documents.remove_plan(doc)[0].parts}[records],
                         ['/var/lib/nobby-agents-harness/approvals/bot is moved to /var/lib/nobby-agents-harness/approvals-removed, where no command and no service reads it'])
        doc['approvals']['retired_to'] = None
        self.assertEqual({p.title: p.lines for p in documents.remove_plan(doc)[0].parts}[records], ['/var/lib/nobby-agents-harness/approvals/bot is deleted'])
        doc['approvals']['path'] = None
        self.assertNotIn(records, {p.title for p in documents.remove_plan(doc)[0].parts})

    def test_the_result_of_a_removal_states_the_number_of_tokens_revoked(self):
        doc = applied(0, ('stop', 'done', None), ('revoke_tokens', 'done', None), ('delete', 'done', None)); doc['command'] = 'remove'; doc['result']['tokens_revoked'] = 2
        done = documents.applied(doc, 'The agent is removed', 'The removal did not finish as previewed')
        self.assertEqual((done.ok, done.title, [l.text for l in done.steps]), (True, 'The agent is removed', ['Stop the agent: done', 'Revoke its key proxy tokens: done', 'Delete its files: done', 'Key proxy tokens revoked: 2']))

    def test_the_controls_are_the_timer_for_a_scheduled_agent_and_the_service_for_a_daemon_agent(self):
        def show(mode, unit='agent-bot.service'): return {'agent': jd.ok(name='bot', unit=unit, kind=None, mode=mode)}
        self.assertEqual([(c.verb, c.unit, c.label) for c in documents.controls(show('scheduled'))],
                         [('enable', 'agent-bot.timer', 'Enable its timer'), ('disable', 'agent-bot.timer', 'Disable its timer')])
        self.assertEqual([(c.verb, c.unit) for c in documents.controls(show('daemon'))], [(v, 'agent-bot.service') for v in ('start', 'stop', 'restart', 'enable', 'disable')])
        for c in documents.controls(show('daemon')) + documents.controls(show('scheduled')): client.systemctl(c.verb, c.unit)       # each is a request the client builds
        for other in (show('other'), show('daemon', None), show('daemon', 'x.timer'), {'agent': jd.unavailable('permission_denied')}, {}, None, 'x'):
            self.assertEqual(documents.controls(other), [])

    def test_the_controls_and_run_once_follow_what_starts_the_agent(self):
        def show(mode, **more): return {'agent': jd.ok(name='bot', unit='agent-bot.service', kind=None, mode=mode, **more)}
        def units(doc): return [(c.verb, c.unit, c.label) for c in documents.controls(doc)]
        timer = [('enable', 'agent-bot.timer', 'Enable its timer'), ('disable', 'agent-bot.timer', 'Disable its timer')]
        self.assertEqual(units(show('scheduled', triggers=['agent-bot.timer', 'agent-bot.path'])), timer)
        self.assertEqual(units(show('manual', triggers=[], timer_not_started='/etc/systemd/system/agent-bot.timer')), timer)      # the timer that is not started can be enabled
        self.assertEqual(units(show('triggered', triggers=['agent-bot.path'], timer_not_started=None)), [])
        self.assertEqual(units(show('manual', triggers=[], timer_not_started=None)), [])
        self.assertEqual(units(show('scheduled', triggers=['other.timer'])), [])                    # not a unit the client runs systemctl on
        self.assertEqual([u for _, u, _ in units(show('scheduled', triggers=['agent-bot.timer', 'agent-b.timer']))], ['agent-bot.timer'] * 2 + ['agent-b.timer'] * 2)
        self.assertEqual(units(show('scheduled', triggers=['agent-bot.timer', 'agent-b.timer']))[0][2], 'Enable agent-bot.timer')
        for bad in ('x', None, ['agent-bot.timer', 5, 'a b.timer', '../x.timer']):
            self.assertIn(units(show('scheduled', triggers=bad)), ([], timer), bad)
        self.assertEqual(units(show('manual', triggers=[], timer_not_started='/x/../evil name.timer')), [])
        for c in documents.controls(show('manual', triggers=[], timer_not_started='/etc/systemd/system/agent-bot.timer')): client.systemctl(c.verb, c.unit)
        self.assertEqual([documents.runs_once(show(m)) for m in ('scheduled', 'triggered', 'manual', 'daemon', None, 'other')], [True, True, True, False, False, False])
        for other in ({'agent': jd.unavailable('permission_denied')}, {}, None, 'x'): self.assertFalse(documents.runs_once(other))


if __name__ == '__main__':
    unittest.main()
