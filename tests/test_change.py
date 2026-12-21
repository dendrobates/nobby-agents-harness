#!/usr/bin/env python3
"""Tests of nobby_harness/change.py: the options --preview, --expect and --json of a command
that changes an agent, the hash of a change, and the document of a run. Offline; nothing is
written outside this process.
Run: python3 tests/test_change.py
"""
import hashlib, io, json, os, sys, unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)
from nobby_harness import change

SHA = 'a' * 64


class Options(unittest.TestCase):
    def test_the_three_options_are_taken_out_wherever_they_are_and_the_other_words_keep_their_order(self):
        words, flags = change.options(['mail', '--json', '--ro', '/srv', '--expect', SHA, '--yes', '--preview'])
        self.assertEqual(words, ['mail', '--ro', '/srv', '--yes'])
        self.assertEqual(flags, {'preview': True, 'expect': SHA, 'json': True})

    def test_expect_takes_its_value_after_an_equals_sign_too(self):
        self.assertEqual(change.options([f'--expect={SHA}'])[1]['expect'], SHA)

    def test_words_after_two_dashes_are_an_agents_command_and_are_not_read(self):
        words, flags = change.options(['bot', '--', '/usr/bin/tool', '--json', '--preview'])
        self.assertEqual(words, ['bot', '--', '/usr/bin/tool', '--json', '--preview'])
        self.assertEqual(flags, {'preview': False, 'expect': None, 'json': False})

    def test_expect_with_no_value_or_given_twice_gives_no_flags(self):
        self.assertIsNone(change.options(['mail', '--expect'])[1])
        self.assertIsNone(change.options(['--expect', SHA, '--expect', SHA])[1])

    def test_json_goes_with_preview_or_with_yes_and_expect_does_not_go_with_preview(self):
        def flags(**k): return {'preview': False, 'expect': None, 'json': False, **k}
        self.assertTrue(change.valid(flags(), False))
        self.assertFalse(change.valid(flags(json=True), False))
        self.assertTrue(change.valid(flags(json=True), True))
        self.assertTrue(change.valid(flags(json=True, preview=True), False))
        self.assertTrue(change.valid(flags(expect=SHA), True))
        self.assertFalse(change.valid(flags(expect=SHA, preview=True), False))
        self.assertFalse(change.valid(None, True))

    def test_expect_is_64_lower_case_hexadecimal_digits(self):
        for value in ('abc', 'A' * 64, 'g' * 64, SHA + 'a', ''):
            self.assertFalse(change.valid({'preview': False, 'expect': value, 'json': False}, True), value)


class Hash(unittest.TestCase):
    def test_the_hash_of_a_unit_alone_is_the_sha256_of_its_text(self):
        self.assertEqual(change.sha256('[Unit]\n'), hashlib.sha256(b'[Unit]\n').hexdigest())

    def test_the_hash_with_a_timer_is_of_the_two_texts_with_one_newline_between(self):
        self.assertEqual(change.sha256('unit', 'timer'), hashlib.sha256(b'unit\ntimer').hexdigest())
        self.assertNotEqual(change.sha256('unit', ''), change.sha256('unit'))

    def test_the_hash_of_paths_does_not_depend_on_their_order(self):
        self.assertEqual(change.sha256_paths(['/b', '/a']), change.sha256_paths(['/a', '/b']))
        self.assertNotEqual(change.sha256_paths(['/a']), change.sha256_paths(['/a', '/b']))


class TheRun(unittest.TestCase):
    def run_of(self, **flags):
        self.out, self.err = io.StringIO(), io.StringIO()
        return change.Run('paths add', self.out, self.err, {'preview': False, 'expect': None, 'json': False, **flags})

    def test_in_text_mode_a_command_prints_to_standard_output_and_a_refusal_is_one_line_on_standard_error(self):
        run = self.run_of()
        self.assertIs(run.out, self.out)
        self.assertEqual(run.refused('nothing was changed.'), 1)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), ('', 'nobby: nothing was changed.\n'))
        self.assertEqual(run.result(0), 0); self.assertEqual(self.out.getvalue(), '')

    def test_in_json_mode_a_refusal_is_an_error_document_with_its_code_and_exit_status_1(self):
        run = self.run_of(json=True)
        print('not shown', file=run.out)
        self.assertEqual(run.refused('nothing was changed.', 'preview_changed'), 1)
        doc = json.loads(self.out.getvalue())
        self.assertEqual((doc['status'], doc['command'], doc['error']), ('error', 'paths add', {'code': 'preview_changed', 'message': 'nobby paths add: nothing was changed.'}))
        self.assertEqual(self.out.getvalue().count('\n'), 1)

    def test_in_json_mode_the_result_has_the_steps_and_the_lines_the_command_would_have_printed(self):
        run = self.run_of(json=True)
        print('The paths are changed.\n', file=run.out)
        run.step('write_unit'); run.step('start', 'failed', 'It could not be started.')
        self.assertEqual(run.result(1, changed=True), 1)
        doc = json.loads(self.out.getvalue())
        self.assertEqual(doc['status'], 'ok')
        self.assertEqual(doc['result'], {'status': 'ok', 'exit_status': 1, 'changed': True, 'output': ['The paths are changed.'],
                                         'steps': [{'step': 'write_unit', 'status': 'done', 'message': None}, {'step': 'start', 'status': 'failed', 'message': 'It could not be started.'}]})

    def test_in_json_mode_what_a_program_it_runs_prints_goes_to_standard_error_and_standard_output_is_one_document(self):
        import subprocess
        code = ('import subprocess, sys; sys.path.insert(0, sys.argv[1])\n'
                'from nobby_harness import change\n'
                'todo = change.Run("adopt", sys.stdout, sys.stderr, {"preview": False, "expect": None, "json": True})\n'
                'subprocess.run(["/bin/echo", "from the agent"]); print("printed by the command")\n'
                'todo.step("run_once"); sys.exit(todo.result(0))\n')
        done = subprocess.run([sys.executable, '-c', code, REPO], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.count('\n'), 1); self.assertEqual(json.loads(done.stdout)['result']['steps'][0]['step'], 'run_once')
        self.assertIn('from the agent', done.stderr); self.assertIn('printed by the command', done.stderr)

    def test_check_raises_when_the_hash_is_not_the_expected_one_and_not_otherwise(self):
        self.run_of().check(SHA); self.run_of(expect=SHA).check(SHA)
        with self.assertRaises(change.Changed) as raised: self.run_of(expect=SHA).check('b' * 64)
        self.assertIn('Nothing was written', str(raised.exception)); self.assertIn('b' * 64, str(raised.exception))

    def test_a_control_character_in_a_line_of_output_is_replaced(self):
        run = self.run_of(json=True); print('a\x1b[31mb', file=run.out); run.result(0)
        self.assertEqual(json.loads(self.out.getvalue())['result']['output'], ['a?[31mb'])


if __name__ == '__main__': unittest.main()
