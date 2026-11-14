#!/usr/bin/env python3
"""Tests of the shared settings loader, nobby_harness/config.py.

No network and nothing outside a temporary folder. Run: python3 tests/test_config.py
"""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from nobby_harness import config, paths
from nobby_harness.config import ConfigError

GOOD = '''
# routes first
[routes]
default = ntfy
4 = ntfy slack
5 =

[ntfy]
url = https://example.com/topic?a=b#c
'''

class Parse(unittest.TestCase):
    def test_sections_keys_values(self):
        c = config.parse(GOOD, 'f')
        self.assertEqual(c['routes'], {'default': 'ntfy', '4': 'ntfy slack', '5': ''})

    def test_value_keeps_equals_and_hash(self):
        self.assertEqual(config.parse(GOOD, 'f')['ntfy']['url'], 'https://example.com/topic?a=b#c')

    def test_empty_text_is_no_sections(self):
        self.assertEqual(config.parse('\n# only a comment\n', 'f'), {})

    def bad(self, text, says):
        with self.assertRaises(ConfigError) as e: config.parse(text, 'the-file')
        self.assertIn('the-file, line', str(e.exception))
        self.assertIn(says, str(e.exception))
        return str(e.exception)

    def test_key_before_any_section(self): self.bad('a = 1\n', 'line 1: "a" comes before any [section]')
    def test_line_without_equals(self): self.bad('[s]\nnonsense\n', 'line 2: not a "key = value" line')
    def test_section_twice(self): self.bad('[s]\n[t]\n[s]\n', 'line 3: section [s] appears twice')
    def test_key_twice(self): self.bad('[s]\na = 1\na = 2\n', 'line 3: "a" appears twice')
    def test_unclosed_heading(self): self.bad('[s\n', 'line 1: not a section heading')
    def test_bad_section_name(self): self.bad('[Has Space]\n', 'line 1: not a section heading')
    def test_bad_key_name(self): self.bad('[s]\nBad Key = 1\n', 'line 2: not a "key = value" line')

    def test_indented_line_is_not_folded_into_the_value_above(self):
        self.bad('[s]\na = 1\n   more\n', 'line 3')

    def test_an_error_never_shows_a_value(self):
        for text in ('[s]\ntoken = hunter2\ntoken = hunter2\n', '[s]\nhunter2\n', 'token = hunter2\n'):
            self.assertNotIn('hunter2', self.bad(text, 'line'))

class Check(unittest.TestCase):
    A = {'url': 'required secret', 'timeout': 'optional'}

    def test_good_section_is_returned(self):
        v = {'url': 'x', 'timeout': '5'}
        self.assertIs(config.check(v, self.A, 'f', 'ntfy'), v)

    def test_optional_may_be_missing(self):
        config.check({'url': 'x'}, self.A, 'f', 'ntfy')

    def raises(self, values, accepts, says):
        with self.assertRaises(ConfigError) as e: config.check(values, accepts, 'f', 'ntfy')
        self.assertIn('f [ntfy]: ' + says, str(e.exception))

    def test_unknown_key(self): self.raises({'url': 'x', 'urll': 'y'}, self.A, '"urll" is not a setting here')
    def test_required_missing(self): self.raises({}, self.A, '"url" is required')
    def test_required_empty(self): self.raises({'url': ''}, self.A, '"url" is required')

    def test_star_accepts_any_key(self):
        config.check({'default': 'a', '5': 'b'}, {'*': 'optional'}, 'f', 'routes')

    def test_star_does_not_hide_a_required_key(self):
        self.raises({'other': '1'}, {'*': 'optional', 'default': 'required'}, '"default" is required')

    def test_declaration_must_say_required_or_optional(self):
        for words in ('secret', 'required optional', 'requried', ''):
            self.raises({'url': 'x'}, {'url': words}, 'the declaration for "url"')

    def test_an_error_never_shows_a_value(self):
        with self.assertRaises(ConfigError) as e: config.check({'hunter2key': 'hunter2'}, self.A, 'f', 'ntfy')
        self.assertNotIn('"hunter2"', str(e.exception))

class Shown(unittest.TestCase):
    def test_secret_is_masked_and_plain_is_not(self):
        got = config.shown({'url': 'https://secret', 'timeout': '5'}, Check.A)
        self.assertEqual(got, {'url': '***', 'timeout': '5'})

    def test_undeclared_key_is_masked(self):
        self.assertEqual(config.shown({'x': 'v'}, {}), {'x': '***'})

    def test_star_words_apply(self):
        self.assertEqual(config.shown({'5': 'ntfy'}, {'*': 'optional'}), {'5': 'ntfy'})
        self.assertEqual(config.shown({'k': 'v'}, {'*': 'optional secret'}), {'k': '***'})

class Load(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cred = os.path.join(self.tmp.name, 'cred'); self.etc = os.path.join(self.tmp.name, 'etc')
        os.mkdir(self.cred); os.mkdir(self.etc)
        self.old_etc, paths.ETC = paths.ETC, self.etc
        self.old_cred = os.environ.get('CREDENTIALS_DIRECTORY')
        os.environ['CREDENTIALS_DIRECTORY'] = self.cred

    def tearDown(self):
        paths.ETC = self.old_etc
        if self.old_cred is None: os.environ.pop('CREDENTIALS_DIRECTORY', None)
        else: os.environ['CREDENTIALS_DIRECTORY'] = self.old_cred
        self.tmp.cleanup()

    def put(self, folder, name, text):
        with open(os.path.join(folder, name), 'w') as f: f.write(text)

    def test_private_item(self):
        self.put(self.cred, 'notify', '[routes]\ndefault = ntfy\n')
        self.assertEqual(config.load('notify'), {'routes': {'default': 'ntfy'}})

    def test_plain_file_in_the_admin_folder(self):
        self.put(self.etc, 'thing.conf', '[a]\nb = c\n')
        self.assertEqual(config.load('thing'), {'a': {'b': 'c'}})

    def test_private_item_wins_over_the_plain_file(self):
        self.put(self.cred, 'notify', '[from]\nwhere = private\n')
        self.put(self.etc, 'notify.conf', '[from]\nwhere = plain\n')
        self.assertEqual(config.load('notify')['from']['where'], 'private')

    def test_plain_file_works_with_no_credentials_at_all(self):
        del os.environ['CREDENTIALS_DIRECTORY']
        self.put(self.etc, 'thing.conf', '[a]\nb = c\n')
        self.assertEqual(config.load('thing'), {'a': {'b': 'c'}})

    def test_missing_names_both_places(self):
        with self.assertRaises(config.Missing) as e: config.load('absent')
        self.assertIsInstance(e.exception, ConfigError)
        self.assertIn('no settings named "absent"', str(e.exception))
        self.assertIn(os.path.join(self.etc, 'absent.conf'), str(e.exception))

    def test_error_names_the_private_item(self):
        self.put(self.cred, 'notify', 'oops\n')
        with self.assertRaises(ConfigError) as e: config.load('notify')
        self.assertNotIsInstance(e.exception, config.Missing)
        self.assertIn('private item "notify", line 1', str(e.exception))

    def test_a_name_cannot_leave_the_folder(self):
        for name in ('../x', 'a/b', '', '.hidden'):
            with self.assertRaises(ConfigError): config.load(name)

if __name__ == '__main__':
    unittest.main()
