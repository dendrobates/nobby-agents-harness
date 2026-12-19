#!/usr/bin/env python3
"""Tests of nobby_harness/json_document.py: the JSON document a nobby command prints with --json
(docs/design/desktop.md, "JSON output").

Nothing is read from this machine and nothing leaves it. Run: python3 tests/test_json_document.py
"""
import io, json, os, sys, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
import nobby_harness
from nobby_harness import json_document as jd


class Document(unittest.TestCase):
    def test_a_document_has_schema_1_the_version_the_command_a_time_and_a_status(self):
        d = jd.document('show', {'agent': jd.ok(name='mail')}, now=1797000000)
        self.assertEqual({k: d[k] for k in ('schema', 'nobby', 'command', 'generated', 'status')},
                         {'schema': 1, 'nobby': nobby_harness.__version__, 'command': 'show', 'generated': '2026-12-11T14:40:00Z', 'status': 'ok'})
        self.assertEqual(d['agent'], {'status': 'ok', 'name': 'mail'})

    def test_one_unavailable_section_makes_the_document_partial_and_a_section_not_collected_does_not(self):
        self.assertEqual(jd.document('show', {'a': jd.ok(), 'b': jd.not_collected('requires_root')})['status'], 'ok')
        self.assertEqual(jd.document('show', {'a': jd.ok(), 'b': jd.unavailable('permission_denied', 'x')})['status'], 'partial')

    def test_an_unavailable_section_has_its_reason_and_every_other_key_null(self):
        self.assertEqual(jd.unavailable('permission_denied', 'policy', 'hosts'), {'status': 'unavailable', 'reason': 'permission_denied', 'policy': None, 'hosts': None})
        with self.assertRaises(ValueError): jd.unavailable('because')

    def test_it_is_written_as_one_line_of_utf8_json_and_the_status_is_0(self):
        out = io.StringIO()
        self.assertEqual(jd.write(out, jd.document('list', {'agents': jd.ok(agents=[{'name': 'café'}])})), 0)
        text = out.getvalue()
        self.assertTrue(text.endswith('\n')); self.assertEqual(text.count('\n'), 1); self.assertIn('café', text)
        self.assertEqual(json.loads(text)['agents']['agents'], [{'name': 'café'}])

    def test_an_error_document_has_a_code_and_a_message_no_section_and_status_1_with_the_message_on_standard_error(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(jd.write(out, jd.error('show', 'agent_not_found', 'nobby show: there is no agent "x"'), err), 1)
        d = json.loads(out.getvalue())
        self.assertEqual((d['status'], d['error']), ('error', {'code': 'agent_not_found', 'message': 'nobby show: there is no agent "x"'}))
        self.assertEqual(sorted(d), ['command', 'error', 'generated', 'nobby', 'schema', 'status'])
        self.assertEqual(err.getvalue(), 'nobby show: there is no agent "x"\n')


class Values(unittest.TestCase):
    def test_a_time_is_rfc_3339_in_utc_and_a_span_time_has_nine_decimal_places(self):
        self.assertEqual(jd.when(0), '1970-01-01T00:00:00Z')
        self.assertEqual(jd.when_ns(1797000000123456789), '2026-12-11T14:40:00.123456789Z')
        for nothing in (None, '', 'soon'): self.assertIsNone(jd.when(nothing)); self.assertIsNone(jd.when_ns(nothing))

    def test_text_an_agent_supplied_loses_its_control_characters_and_is_cut_at_120_characters(self):
        self.assertEqual(jd.plain('a\x1b[31mb\nc\x00\x9b'), 'a?[31mb?c??')
        long = jd.plain('x' * 500)
        self.assertEqual((len(long), long[-3:]), (120, '...'))
        self.assertEqual(jd.plain('<b>bold</b> & "quoted"'), '<b>bold</b> & "quoted"')        # markup is returned as the text it is
        self.assertIsNone(jd.plain(None))


if __name__ == '__main__':
    unittest.main()
