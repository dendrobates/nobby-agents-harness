# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-keys (nobby_harness/keys_cli.py) and the key proxy's own settings. systemd, the journal,
root and the proxy's user are stand-ins, and every path is under a temporary folder. So these
prove what the command writes and says, not that systemd then does it."""
import io, os, shutil, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-keys-cli-test-')
ETC = os.path.join(TOP, 'etc')
os.environ['NOBBY_AGENTS_ETC'] = ETC
os.environ['NOBBY_KEY_PROXY_STATE'] = os.path.join(TOP, 'state')
os.environ.pop('CREDENTIALS_DIRECTORY', None)
sys.path.insert(0, REPO)
from nobby_harness import config, key_proxy, keys_cli

REAL = 'sk-ant-R-E-A-L-REALREALREALREAL'

class Base(unittest.TestCase):
    def setUp(self):
        for d in ('models', 'private'): os.makedirs(os.path.join(ETC, d), exist_ok=True)
        self.addCleanup(shutil.rmtree, TOP, True)
        self.write(os.path.join(ETC, 'models', 'anthropic.conf'), '[service]\nform = anthropic-messages\nurl = https://api.example.com\nkey = model-anthropic\n[request]\nmax_tokens = 5\n')
        self.write(os.path.join(ETC, 'models', 'local.conf'), '[service]\nform = openai-chat\nurl = http://127.0.0.1:8080/v1\n')
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), REAL + '\n')
        self.calls, self.active, self.journal = [], False, ''
        class Done:
            def __init__(s, code): s.returncode, s.stdout = code, ''
        def systemctl(*argv):
            self.calls.append(argv); return Done(0 if argv[0] != 'is-active' or self.active else 3)
        saved = {n: getattr(keys_cli, n) for n in ('_root', '_owner', '_systemctl', '_journal', 'DROPINS')}
        self.addCleanup(lambda: [setattr(keys_cli, n, v) for n, v in saved.items()])
        keys_cli._root, keys_cli._owner = (lambda: True), (lambda: (os.getuid(), os.getgid()))
        keys_cli._systemctl, keys_cli._journal = systemctl, (lambda: self.journal)
        keys_cli.DROPINS = os.path.join(TOP, 'systemd')

    def write(self, path, text):
        with open(path, 'w') as f: f.write(text)
    def read(self, path):
        with open(path) as f: return f.read()
    def keys(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        return keys_cli.main(list(argv), out, err), out.getvalue(), err.getvalue()

class Setup(Base):
    def test_it_writes_the_settings_and_one_line_for_each_key_and_starts_nothing(self):
        status, out, err = self.keys('setup', 'anthropic', 'local', '--cap', '300')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(key_proxy.settings(), {'port': 9400, 'services': ['anthropic', 'local'], 'cap': 300, 'source': os.path.join(ETC, 'key-proxy.conf')})
        d = self.read(keys_cli.dropin())
        self.assertIn(f'[Service]\nLoadCredential=model-anthropic:{ETC}/private/model-anthropic\n', d)
        self.assertEqual(d.count('LoadCredential='), 1, 'a service with no key gets no line')
        self.assertEqual([c for c in self.calls if c[0] not in ('daemon-reload', 'is-active')], [], 'nothing is started or enabled')
        self.assertIn('sudo systemctl enable --now nobby-key-proxy.service', out)
        self.assertIn('local has no key', out)
        for text in (out, d, self.read(os.path.join(ETC, 'key-proxy.conf'))): self.assertNotIn(REAL, text)

    def test_one_that_is_running_is_said_to_need_starting_again(self):
        self.active = True
        self.assertIn('sudo systemctl restart nobby-key-proxy.service', self.keys('setup', 'anthropic')[1])

    def test_a_model_service_that_is_not_there_is_refused_and_nothing_is_written(self):
        status, out, err = self.keys('setup', 'anthropic', 'absent')
        self.assertEqual(status, 1); self.assertIn('No model service named "absent"', err)
        self.assertFalse(os.path.exists(os.path.join(ETC, 'key-proxy.conf'))); self.assertFalse(os.path.exists(keys_cli.dropin()))

    def test_a_command_line_that_is_wrong_and_one_not_run_as_root(self):
        for argv in ([], ['setup'], ['setup', 'anthropic', '--port', '80'], ['setup', 'anthropic', '--cap', '0'], ['setup', 'anthropic', '--port'],
                     ['token', 'bot'], ['revoke'], ['list', 'x'], ['other'], ['setup', 'anthropic', '--fast']):
            self.assertEqual(self.keys(*argv)[0], 2, argv)
        keys_cli._root = lambda: False
        status, out, err = self.keys('setup', 'anthropic')
        self.assertEqual((status, err), (1, 'nobby-keys: run it as root\n'))

class Tokens(Base):
    def setUp(self):
        super().setUp(); self.keys('setup', 'anthropic', 'local', '--port', '9555')

    def test_a_token_is_shown_once_with_the_address_and_only_its_sha256_is_kept(self):
        status, out, err = self.keys('token', 'bot', 'anthropic')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('address   http://127.0.0.1:9555/anthropic\n', out)
        made = [l.split()[1] for l in out.splitlines() if l.startswith('  token ')][0]
        text = self.read(key_proxy.tokens_file())
        self.assertNotIn(made, text); self.assertEqual(key_proxy.known(key_proxy.tokens_file()), {key_proxy._hash(made): 'bot'})
        self.assertEqual(os.stat(key_proxy.tokens_file()).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(key_proxy.tokens_file())).st_mode & 0o777, 0o700)

    def test_it_begins_as_keys_of_that_kind_are_known_to_begin_and_holds_nothing_else_of_the_key(self):
        # The key here has a "-" among its secret characters, right after the known beginning.
        for _ in range(20):
            out = self.keys('token', 'bot', 'anthropic')[1]
            made = [l.split()[1] for l in out.splitlines() if l.startswith('  token ')][0]
            self.assertTrue(made.startswith('sk-ant-api03-'), 'a key of that service whose kind is not listed: an API key\'s beginning')
            self.assertFalse(made.startswith('sk-ant-api03-R-'))
            for piece in ('R-E', 'E-A', 'REAL'): self.assertNotIn(piece, out)
        other = self.keys('token', 'bot', 'anthropic', '--like', 'abc-')[1]
        self.assertIn('  token     abc-', other)
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), 'sk-ant-usr-SECRETSECRETSECRET\n')
        self.assertIn('  token     sk-ant-usr-', self.keys('token', 'bot', 'anthropic')[1])
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), 'zz_unlisted_SECRETSECRET\n')
        unlisted = self.keys('token', 'bot', 'anthropic')[1]
        self.assertIn('begins in no way that is listed', unlisted); self.assertNotIn('zz_', unlisted)
        plain = self.keys('token', 'bot', 'local')[1]
        self.assertNotIn('no way that is listed', plain, 'a service with no key needs no such word')
        self.assertRegex(plain, r'  token     [A-Za-z0-9_-]{60,}\n')

    def test_a_service_the_proxy_does_not_serve_a_name_that_is_not_one_and_no_setup(self):
        status, out, err = self.keys('token', 'bot', 'absent')
        self.assertEqual(status, 1); self.assertIn('does not serve "absent"', err)
        self.assertEqual(self.keys('token', 'Bad_Name', 'anthropic')[0], 1)
        os.unlink(os.path.join(ETC, 'key-proxy.conf'))
        status, out, err = self.keys('token', 'bot', 'anthropic')
        self.assertEqual(status, 1); self.assertIn('sudo nobby-keys setup', err)

    def test_revoke_takes_every_token_of_that_agent_and_of_no_other(self):
        for a in ('bot', 'bot', 'other'): self.keys('token', a, 'anthropic')
        status, out, err = self.keys('revoke', 'bot')
        self.assertEqual(status, 0); self.assertIn('Took away 2 tokens', out)
        self.assertEqual(sorted(key_proxy.known(key_proxy.tokens_file()).values()), ['other'])
        status, out, err = self.keys('revoke', 'bot')
        self.assertEqual(status, 1); self.assertIn('has no token', err)

class List(Base):
    def test_each_agent_with_what_the_service_answered_what_it_refused_and_what_the_proxy_refused(self):
        self.keys('setup', 'anthropic', '--cap', '50'); self.keys('token', 'bot', 'anthropic'); self.active = True
        self.journal = ('serving anthropic on 127.0.0.1:9400\n'
                        'agent=bot service=anthropic POST /v1/messages 200 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 200 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 400 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 400 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic GET /api/tags 404 in=0 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages failed:TimeoutError in=10 out=0 ms=5\n'
                        'agent=bot refused=over-limit POST /anthropic/v1/messages 429\n'
                        'agent=gone service=anthropic POST /v1/messages 200 in=1 out=2 ms=3\n'
                        'agent=- refused=unknown-token POST /anthropic/v1/messages 401\n'
                        'agent=- refused=no-token POST /anthropic/v1/messages 401\n'
                        'agent=- ended=ConnectionResetError\nsome other line\n')
        status, out, err = self.keys('list')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('The key proxy is running: serves anthropic on 127.0.0.1:9400, 50 requests a day for each agent\n', out)
        self.assertRegex(out, r'  bot +1 token    today: 2 answered\n +the model service refused or did not answer: 4 \(400: 2, 404: 1, failed:TimeoutError: 1\)\n'
                              r' +the proxy refused, and sent nothing on: 1 \(over-limit: 1\)\n')
        self.assertRegex(out, r'  gone +0 tokens, taken away    today: 1 answered\n')
        self.assertIn('requests today with no token the proxy gave, refused: 2 (no-token: 1, unknown-token: 1)\n', out)

    def test_a_request_the_service_refused_is_not_counted_as_answered(self):
        self.assertEqual(keys_cli.tally('agent=bot service=anthropic POST /v1/messages 400 in=1 out=2 ms=3\n'),
                         {'bot': {'answered': 0, 'service': {'400': 1}, 'here': {}}})

    def test_with_nothing_set_up_it_says_so_and_needs_no_root(self):
        keys_cli._root = lambda: False
        status, out, err = self.keys('list')
        self.assertEqual(status, 0); self.assertIn('not running: not set up', out); self.assertIn('No agent has a token.', out)

class Settings(Base):
    def conf(self, body): self.write(os.path.join(ETC, 'key-proxy.conf'), body)
    def test_settings_the_proxy_cannot_use_are_refused_with_the_file_and_the_key(self):
        for body, word in (('[key-proxy]\nport = 80\nservices = anthropic\n', '"port"'), ('[key-proxy]\nport = 9400\nservices = \n', 'services'),
                           ('[key-proxy]\nport = 9400\nservices = anthropic\ncap = none\n', '"cap"'), ('[other]\nx = 1\n', '[other]'),
                           ('[key-proxy]\nport = 9400\nservices = Bad!\n', 'not a name'), ('[key-proxy]\nservices = anthropic\n', 'port')):
            self.conf(body)
            with self.assertRaises(config.ConfigError) as c: key_proxy.settings()
            self.assertIn(word, str(c.exception), body)

    def test_the_service_ends_with_status_2_when_its_settings_a_service_or_a_key_is_wrong(self):
        err, old = io.StringIO(), sys.stderr
        try:
            sys.stderr = err
            self.assertEqual(key_proxy.run(), 2)                       # no settings file
            self.conf('[key-proxy]\nport = 9400\nservices = absent\n'); self.assertEqual(key_proxy.run(), 2)
            os.environ['CREDENTIALS_DIRECTORY'] = os.path.join(TOP, 'none')   # as in the unit: a key that was not handed over
            self.conf('[key-proxy]\nport = 9400\nservices = anthropic\n'); self.assertEqual(key_proxy.run(), 2)
        finally:
            sys.stderr = old; os.environ.pop('CREDENTIALS_DIRECTORY', None)
        self.assertEqual(err.getvalue().count('key-proxy: '), 3); self.assertNotIn(REAL, err.getvalue())

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
