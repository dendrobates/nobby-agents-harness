#!/usr/bin/env python3
"""Tests of the shared settings loader, nobby_harness/config.py.

No network and nothing outside a temporary directory. Run: python3 tests/test_config.py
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

    def test_secret(self):
        self.put(self.cred, 'notify', '[routes]\ndefault = ntfy\n')
        self.assertEqual(config.load('notify'), {'routes': {'default': 'ntfy'}})

    def test_plain_file_in_the_admin_directory(self):
        self.put(self.etc, 'thing.conf', '[a]\nb = c\n')
        self.assertEqual(config.load('thing'), {'a': {'b': 'c'}})

    def test_secret_wins_over_the_plain_file(self):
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

    def test_error_names_the_secret(self):
        self.put(self.cred, 'notify', 'oops\n')
        with self.assertRaises(ConfigError) as e: config.load('notify')
        self.assertNotIsInstance(e.exception, config.Missing)
        self.assertIn('secret "notify", line 1', str(e.exception))

    def test_a_name_cannot_leave_the_directory(self):
        for name in ('../x', 'a/b', '', '.hidden'):
            with self.assertRaises(ConfigError): config.load(name)

SERVICES = """# who may call each shared service
[index]
agents = mail  news\tbot

# one agent only
[calendar]
agents = mail
[other]
agents=bot mail bot
"""

STANDING = """[effects]
send = ask

[standing]
# the mail agent
mail.send = approve
mail2.send = approve
news.read=approve
mail.delete = deny

[limits]
longest = 1h
"""

class Without(unittest.TestCase):
    def test_a_word_is_removed_from_a_value_with_the_whitespace_before_it_or_after_the_first_and_no_other_byte_changes(self):
        got = config.without(SERVICES, 'f', words=[('index', 'agents', 'news'), ('other', 'agents', 'mail')])
        self.assertEqual(got, SERVICES.replace('mail  news\tbot', 'mail\tbot').replace('bot mail bot', 'bot bot'))
        self.assertEqual(config.without(SERVICES, 'f', words=[('index', 'agents', 'mail')]), SERVICES.replace('= mail  news', '= news'))   # the first word
        self.assertEqual(config.without(SERVICES, 'f', words=[('index', 'agents', 'bot')]), SERVICES.replace('news\tbot\n', 'news\n'))      # the last word
        self.assertEqual(config.without(SERVICES, 'f', words=[('other', 'agents', 'bot')]), SERVICES.replace('agents=bot mail bot', 'agents=mail'))   # every occurrence

    def test_a_value_left_with_no_word_loses_its_line_and_with_empty_its_section_loses_the_heading_and_comments_stay(self):
        words = [(s, 'agents', 'mail') for s in ('index', 'calendar', 'other')]
        self.assertEqual(config.without(SERVICES, 'f', words=words, empty=True),
                         '# who may call each shared service\n[index]\nagents = news\tbot\n\n# one agent only\n[other]\nagents=bot bot\n')
        self.assertEqual(config.without(SERVICES, 'f', words=words),
                         '# who may call each shared service\n[index]\nagents = news\tbot\n\n# one agent only\n[calendar]\n[other]\nagents=bot bot\n')
        self.assertEqual(config.parse(config.without(SERVICES, 'f', words=words, empty=True), 'f'), {'index': {'agents': 'news\tbot'}, 'other': {'agents': 'bot bot'}})

    def test_lines_are_removed_whole_and_a_key_that_begins_with_the_same_letters_stays(self):
        got = config.without(STANDING, 'f', lines=[('standing', 'mail.send'), ('standing', 'mail.delete')])
        self.assertEqual(got, STANDING.replace('mail.send = approve\n', '').replace('mail.delete = deny\n', ''))
        self.assertIn('mail2.send = approve\n', got); self.assertIn('# the mail agent\n', got)
        every = [('standing', k) for k in ('mail.send', 'mail2.send', 'news.read', 'mail.delete')]
        self.assertIn('[standing]\n# the mail agent\n\n[limits]', config.without(STANDING, 'f', lines=every))                   # the heading stays
        self.assertNotIn('[standing]', config.without(STANDING, 'f', lines=every, empty=True))
        self.assertIn('[effects]\nsend = ask\n', config.without(STANDING, 'f', lines=every, empty=True))                         # a section this call did not change

    def test_what_names_nothing_in_the_text_removes_nothing_and_line_endings_stay(self):
        self.assertEqual(config.without(SERVICES, 'f', lines=[('nowhere', 'agents'), ('index', 'absent')], words=[('index', 'agents', 'mai'), ('absent', 'agents', 'mail')], empty=True), SERVICES)
        dos = '[index]\r\nagents = mail news\r\n[calendar]\r\nagents = mail'
        self.assertEqual(config.without(dos, 'f', words=[('index', 'agents', 'news'), ('calendar', 'agents', 'mail')], empty=True), '[index]\r\nagents = mail\r\n')
        self.assertEqual(config.without('', 'f', lines=[('a', 'b')]), '')

    def test_a_text_that_does_not_parse_and_a_result_that_differs_from_the_settings_that_were_to_stay_raise(self):
        with self.assertRaisesRegex(ConfigError, 'f, line 1'): config.without('agents = mail\n', 'f', lines=[('a', 'agents')])
        kept, config._less = config._less, lambda raw, gone: raw                     # a removal that removes nothing
        self.addCleanup(setattr, config, '_less', kept)
        with self.assertRaises(ConfigError) as e: config.without(SERVICES, 'f', words=[('index', 'agents', 'news')])
        self.assertIn('nothing was written', str(e.exception)); self.assertNotIn('news', str(e.exception))

class Rewrite(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, 'services.conf')
        with open(self.path, 'w') as f: f.write(SERVICES)
        os.chmod(self.path, 0o640)
    def text(self):
        with open(self.path) as f: return f.read()

    def test_the_new_text_replaces_the_file_with_its_mode_and_owner_and_no_other_file_is_left(self):
        before = os.stat(self.path)
        config.rewrite(self.path, 'new\n', SERVICES)
        after = os.stat(self.path)
        self.assertEqual(self.text(), 'new\n')
        self.assertEqual((after.st_mode, after.st_uid, after.st_gid), (before.st_mode, before.st_uid, before.st_gid))
        self.assertNotEqual(after.st_ino, before.st_ino)                             # another file, put in place with os.replace()
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['services.conf'])

    def test_a_file_of_another_owner_gets_that_owner_before_it_is_put_in_place(self):
        calls, kept = [], (os.geteuid, os.fchown, os.replace)
        self.addCleanup(lambda: [setattr(os, n, f) for n, f in zip(('geteuid', 'fchown', 'replace'), kept)])
        st = os.stat(self.path)
        os.geteuid = lambda: st.st_uid + 1
        os.fchown = lambda fd, uid, gid: calls.append(('fchown', uid, gid))
        os.replace = lambda a, b: (calls.append(('replace',)), kept[2](a, b))[1]
        config.rewrite(self.path, 'new\n', SERVICES)
        self.assertEqual(calls, [('fchown', st.st_uid, st.st_gid), ('replace',)])

    def test_a_file_that_changed_after_it_was_read_is_refused_and_unchanged(self):
        with open(self.path, 'a') as f: f.write('# an edit by the owner\n')
        with self.assertRaisesRegex(ConfigError, 'changed after it was read'): config.rewrite(self.path, 'new\n', SERVICES)
        self.assertTrue(self.text().endswith('# an edit by the owner\n'))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['services.conf'])

    def test_a_symbolic_link_and_a_missing_file_are_refused(self):
        link = self.path + '.link'; os.symlink(self.path, link)
        with self.assertRaisesRegex(ConfigError, 'not a regular file'): config.rewrite(link, 'new\n', SERVICES)
        with self.assertRaisesRegex(ConfigError, 'cannot be read'): config.rewrite(self.path + '.absent', 'new\n', SERVICES)
        self.assertEqual(self.text(), SERVICES)

    def test_what_an_interrupted_rewrite_left_is_replaced_and_a_symbolic_link_of_that_name_is_not_followed(self):
        with open(self.path + '.new', 'w') as f: f.write('half')
        config.rewrite(self.path, 'one\n', SERVICES)
        self.assertEqual(self.text(), 'one\n')
        target = self.path + '.target'
        with open(target, 'w') as f: f.write('kept')
        os.symlink(target, self.path + '.new')
        config.rewrite(self.path, 'two\n', 'one\n')
        self.assertEqual(self.text(), 'two\n')
        with open(target) as f: self.assertEqual(f.read(), 'kept')

    def test_a_replace_that_fails_leaves_the_file_unchanged_and_no_new_file_and_the_error_has_no_text_of_the_file(self):
        kept = os.replace; self.addCleanup(setattr, os, 'replace', kept)
        def fails(a, b): raise PermissionError(13, 'Permission denied')
        os.replace = fails
        with self.assertRaises(ConfigError) as e: config.rewrite(self.path, 'secret-new-text\n', SERVICES)
        self.assertIn('cannot be replaced (Permission denied); it is unchanged', str(e.exception)); self.assertNotIn('secret-new-text', str(e.exception))
        self.assertEqual(self.text(), SERVICES)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['services.conf'])

if __name__ == '__main__':
    unittest.main()
