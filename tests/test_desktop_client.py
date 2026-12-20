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
        self.assertEqual(sorted(client.COMMANDS), ['list', 'network show', 'show', 'telemetry show'])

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
        self.assertEqual((client.LIMIT, client.KILL, client.TIMEOUT), (8 * 1024 * 1024, 2, {'list': 15, 'show': 15, 'network show': 15, 'telemetry show': 30}))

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
        self.assertEqual([(c.value, c.tone) for c in hermes.cells], [('active', 'success'), ('no run recorded', None), ('limited', None), ('on', None)])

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
        for reason, said in (('permission_denied', 'The agents not read: this user may not read it.'), ('command_failed', 'The agents not read: the command that reads it failed.')):
            self.assertEqual(documents.agents(jd.document('list', {'agents': jd.unavailable(reason, 'agents')})), ([], said))
        self.assertEqual(documents.agents({'schema': 1}), ([], 'The document does not have the agents.'))
        self.assertEqual(documents.agents(listing()), ([], None))

    def test_the_line_under_a_view_says_when_the_document_was_made_and_by_which_nobby(self):
        self.assertEqual(documents.read_line({**listing(), 'nobby': '0.8.5'}), 'Read 2026-12-11 14:40 UTC with nobby 0.8.5.')
        self.assertEqual(documents.read_line({}), 'Read at an unknown time with nobby unknown.')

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

if __name__ == '__main__':
    unittest.main()
