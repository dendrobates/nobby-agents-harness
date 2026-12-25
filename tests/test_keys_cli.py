# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby keys (nobby_harness/keys_cli.py) and the key proxy's own settings. systemd, the journal,
root and the proxy's user are mocks, and every path is under a temporary directory. So these
test what the command writes and prints, not that systemd then does it."""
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
REAL_OWN_COMMAND = keys_cli._own_command

class Base(unittest.TestCase):
    def setUp(self):
        for d in ('models', 'private'): os.makedirs(os.path.join(ETC, d), exist_ok=True)
        self.addCleanup(shutil.rmtree, TOP, True)
        self.write(os.path.join(ETC, 'models', 'anthropic.conf'), '[service]\nform = anthropic-messages\nurl = https://api.example.com\nkey = model-anthropic\n[request]\nmax_tokens = 5\n')
        self.write(os.path.join(ETC, 'models', 'local.conf'), '[service]\nform = openai-chat\nurl = http://127.0.0.1:8080/v1\n')
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), REAL + '\n')
        self.calls, self.active, self.journal = [], False, ''
        self.restart, self.state = (0, ''), 'active'          # systemd's result for a restart of an agent, and the state it then reports
        class Done:
            def __init__(s, code, out='', err=''): s.returncode, s.stdout, s.stderr = code, out, err
        def systemctl(*argv):
            self.calls.append(argv)
            if argv[0] == 'restart' and argv[1].startswith('agent-'): return Done(self.restart[0], '', self.restart[1])
            if argv[0] == 'show': return Done(0, self.state + '\n') if self.state is not None else Done(1)
            return Done(0 if argv[0] != 'is-active' or self.active else 3)
        saved = {n: getattr(keys_cli, n) for n in ('_readable', '_root', '_owner', '_systemctl', '_journal', 'DROPINS')}
        self.addCleanup(lambda: [setattr(keys_cli, n, v) for n, v in saved.items()])
        keys_cli._root, keys_cli._owner = (lambda: True), (lambda: (os.getuid(), os.getgid()))
        keys_cli._systemctl, keys_cli._journal = systemctl, (lambda: self.journal)
        self.readable = True; keys_cli._readable = lambda: self.readable       # whether this user reads the system journal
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
        status, out, err = self.keys('add', 'anthropic', 'local', '--cap', '300')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(key_proxy.settings(), {'port': 9400, 'services': ['anthropic', 'local'], 'cap': 300, 'requests': 16, 'connections': 256, 'agent_connections': 32, 'usage_off': [],
                                                'source': os.path.join(ETC, 'key-proxy.conf'), 'given': {}})
        d = self.read(keys_cli.dropin())
        self.assertIn(f'[Service]\nLoadCredential=model-anthropic:{ETC}/private/model-anthropic\n', d)
        self.assertEqual(d.count('LoadCredential='), 1, 'a service with no key gets no line')
        self.assertEqual([c for c in self.calls if c[0] not in ('daemon-reload', 'is-active')], [], 'nothing is started or enabled')
        self.assertIn('sudo systemctl enable --now nobby-key-proxy.service', out)
        self.assertIn('local has no key', out)
        for text in (out, d, self.read(os.path.join(ETC, 'key-proxy.conf'))): self.assertNotIn(REAL, text)

    def test_lines_a_person_added_to_the_settings_by_hand_are_kept_when_add_is_run_again(self):
        self.keys('add', 'anthropic')
        with open(os.path.join(ETC, 'key-proxy.conf'), 'a') as f: f.write('requests = 4\nconnections = 40\n')
        self.assertEqual(self.keys('add', 'anthropic', 'local', '--cap', '9')[0], 0)
        s = key_proxy.settings()
        self.assertEqual((s['services'], s['cap'], s['requests'], s['connections']), (['anthropic', 'local'], 9, 4, 40))
        for wrong in ('requests = 0', 'connections = many'):
            self.write(os.path.join(ETC, 'key-proxy.conf'), f'[key-proxy]\nport = 9400\nservices = anthropic\n{wrong}\n')
            with self.assertRaises(key_proxy.config.ConfigError): key_proxy.settings()

    def test_one_that_is_running_is_told_to_restart(self):
        self.active = True
        self.assertIn('sudo systemctl restart nobby-key-proxy.service', self.keys('add', 'anthropic')[1])

    def test_a_model_service_that_does_not_exist_is_refused_and_nothing_is_written(self):
        status, out, err = self.keys('add', 'anthropic', 'absent')
        self.assertEqual(status, 1); self.assertIn('No model service named "absent"', err)
        self.assertFalse(os.path.exists(os.path.join(ETC, 'key-proxy.conf'))); self.assertFalse(os.path.exists(keys_cli.dropin()))

    def test_a_command_line_that_is_wrong_and_one_not_run_as_root(self):
        for argv in ([], ['setup'], ['add', 'anthropic', '--port', '80'], ['add', 'anthropic', '--cap', '0'], ['add', 'anthropic', '--port'],
                     ['grant', '--show', 'bot'], ['revoke'], ['list', 'x'], ['other'], ['add', 'anthropic', '--fast']):
            self.assertEqual(self.keys(*argv)[0], 2, argv)
        keys_cli._root = lambda: False
        status, out, err = self.keys('add', 'anthropic')
        self.assertEqual((status, err), (1, 'nobby keys: run it as root\n'))

class Tokens(Base):
    def setUp(self):
        super().setUp(); self.keys('add', 'anthropic', 'local', '--port', '9555')

    def test_a_token_is_shown_once_with_the_address_and_only_its_sha256_is_stored(self):
        status, out, err = self.keys('grant', '--show', 'bot', 'anthropic')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('address   http://127.0.0.1:9555/anthropic\n', out)
        made = [l.split()[1] for l in out.splitlines() if l.startswith('  token ')][0]
        text = self.read(key_proxy.tokens_file())
        self.assertNotIn(made, text); self.assertEqual(key_proxy.known(key_proxy.tokens_file()), {key_proxy._hash(made): 'bot'})
        self.assertEqual(key_proxy.made_for(key_proxy.tokens_file()), {key_proxy._hash(made): 'anthropic'}, 'it is good for that model service only')
        self.assertEqual(os.stat(key_proxy.tokens_file()).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(key_proxy.tokens_file())).st_mode & 0o777, 0o700)

    def test_the_tokens_file_is_given_to_the_proxys_user_before_it_has_its_name_and_its_owner_is_not_changed_after(self):
        # Issue 112: nobby-key-proxy.service never finds a tokens file that root owns with mode 0600.
        path, events, me = key_proxy.tokens_file(), [], (os.getuid(), os.getgid())
        fchown, replace, chown = os.fchown, os.replace, os.chown
        for name, real in (('fchown', fchown), ('replace', replace), ('chown', chown)): self.addCleanup(setattr, os, name, real)
        os.fchown = lambda fd, uid, gid: (events.append(('fchown', os.path.exists(path), (uid, gid))), fchown(fd, uid, gid))[1]
        os.replace = lambda a, b: (events.append(('replace', a, b)), replace(a, b))[1]
        os.chown = lambda p, uid, gid: (events.append(('chown', p)), chown(p, uid, gid))[1]
        self.assertEqual(self.keys('grant', '--show', 'bot', 'anthropic')[0], 0)
        self.assertEqual(events, [('chown', os.path.dirname(path)), ('fchown', False, me), ('replace', path + '.new', path)])
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_it_has_the_prefix_of_keys_of_that_kind_and_nothing_else_of_the_key(self):
        # A token's random characters are fixed here, so that each token is compared whole. With random characters, a test
        # that a token has no piece of the key fails when those characters are that piece by chance: "R-" after the prefix
        # was once in 4096 tokens, and this test failed once in about 200 runs.
        fixed, asked, real = 'Q7' * 32, [], key_proxy.secrets.token_urlsafe
        self.addCleanup(setattr, key_proxy.secrets, 'token_urlsafe', real)
        key_proxy.secrets.token_urlsafe = lambda n: (asked.append(n), fixed)[1]
        def token(*more):
            out = self.keys('grant', '--show', 'bot', *more)[1]
            return [l.split()[1] for l in out.splitlines() if l.startswith('  token ')], out
        # The key here has a "-" among its secret characters, right after the known beginning.
        made, out = token('anthropic')
        self.assertEqual(made, ['sk-ant-api03-' + fixed], 'a key of that service whose kind is not listed: an API key\'s beginning, and no other character of the key')
        self.assertNotIn(REAL, out)
        self.assertEqual(token('anthropic', '--like', 'abc-')[0], ['abc-' + fixed])
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), 'sk-ant-usr-SECRETSECRETSECRET\n')
        self.assertEqual(token('anthropic')[0], ['sk-ant-usr-' + fixed])
        self.write(os.path.join(ETC, 'private', 'model-anthropic'), 'zz_unlisted_SECRETSECRET\n')
        made, unlisted = token('anthropic')
        self.assertIn('has no listed prefix', unlisted); self.assertEqual(made, [fixed], 'no character of a key whose beginning is not listed')
        made, plain = token('local')
        self.assertNotIn('no way that is listed', plain, 'a service with no key needs no such word')
        self.assertEqual(made, [fixed])
        self.assertEqual(asked, [48] * 5, 'each token has 48 random bytes from the secrets module, which are 64 characters')
        key_proxy.secrets.token_urlsafe = real
        self.assertRegex(token('local')[0][0], r'^[A-Za-z0-9_-]{64}$')

    def test_a_service_the_proxy_does_not_serve_a_name_that_is_not_one_and_no_setup(self):
        status, out, err = self.keys('grant', '--show', 'bot', 'absent')
        self.assertEqual(status, 1); self.assertIn('does not serve "absent"', err)
        self.assertEqual(self.keys('grant', '--show', 'Bad_Name', 'anthropic')[0], 1)
        os.unlink(os.path.join(ETC, 'key-proxy.conf'))
        status, out, err = self.keys('grant', '--show', 'bot', 'anthropic')
        self.assertEqual(status, 1); self.assertIn('sudo nobby keys add', err)

    def test_revoke_revokes_every_token_of_that_agent_and_of_no_other(self):
        for a in ('bot', 'bot', 'other'): self.keys('grant', '--show', a, 'anthropic')
        status, out, err = self.keys('revoke', 'bot')
        self.assertEqual(status, 0); self.assertIn('Revoked 2 tokens', out)
        self.assertEqual(sorted(key_proxy.known(key_proxy.tokens_file()).values()), ['other'])
        status, out, err = self.keys('revoke', 'bot')
        self.assertEqual(status, 1); self.assertIn('has no token', err)

class List(Base):
    def test_each_agent_with_what_the_service_answered_what_it_refused_and_what_the_proxy_refused(self):
        self.keys('add', 'anthropic', '--cap', '50'); self.keys('grant', '--show', 'bot', 'anthropic'); self.active = True
        self.journal = ('serving anthropic on 127.0.0.1:9400\n'
                        'agent=bot service=anthropic POST /v1/messages 200 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 200 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 400 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages 400 in=10 out=20 ms=5\n'
                        'agent=bot service=anthropic GET /api/tags 404 in=0 out=20 ms=5\n'
                        'agent=bot service=anthropic POST /v1/messages failed:TimeoutError in=10 out=0 ms=5\n'
                        'agent=bot refused=daily-limit-exceeded POST /anthropic/v1/messages 429\n'
                        'agent=gone service=anthropic POST /v1/messages 200 in=1 out=2 ms=3\n'
                        'agent=- refused=invalid-token POST /anthropic/v1/messages 401\n'
                        'agent=- refused=missing-token POST /anthropic/v1/messages 401\n'
                        'agent=- ended=ConnectionResetError\nsome other line\n')
        status, out, err = self.keys('list')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('The key proxy is running: serves anthropic on 127.0.0.1:9400, 50 requests a day for each agent\n', out)
        self.assertRegex(out, r'  bot +1 token, for anthropic\n      anthropic +today: 2 answered\n +the model service refused or did not respond: 4 \(400: 2, 404: 1, failed:TimeoutError: 1\)\n'
                              r' +the proxy refused, and forwarded nothing: 1 \(daily-limit-exceeded: 1\)\n')
        self.assertRegex(out, r'  gone +0 tokens, revoked\n      anthropic +today: 1 answered\n')
        self.assertIn('refused today, from no agent\'s unit or with no token the proxy issued: 2 (invalid-token: 1, missing-token: 1)\n', out)

    def test_a_line_for_connections_turned_away_counts_as_many_as_it_says(self):
        got = keys_cli.tally('agent=- refused=no-agent-unit - / 403 n=12 unit=user@1000.service\nagent=- refused=no-agent-unit - / 403 n=3 unit=cron.service\n'
                             'agent=bot refused=connection-limit-exceeded - / 429 n=4\nagent=bot refused=token-of-another-agent POST /anthropic/v1/messages 403 token-of=mail\n')
        self.assertEqual(got['-']['-']['here'], {'no-agent-unit': 15})
        self.assertEqual(got['bot']['-']['here'], {'connection-limit-exceeded': 4}); self.assertEqual(got['bot']['anthropic']['here'], {'token-of-another-agent': 1})

    def test_check_says_whether_the_proxy_runs_and_counts_what_it_refused_for_where_it_came_from(self):
        import io
        out = io.StringIO(); self.assertEqual(keys_cli.check(out), 0); self.assertIn('not set up', out.getvalue())
        self.keys('add', 'anthropic'); self.active = True
        self.journal = ('agent=- refused=no-agent-unit - / 403 n=12 unit=user@1000.service\nagent=bot refused=token-of-another-agent POST /anthropic/v1/messages 403 token-of=mail\n'
                        'agent=bot refused=invalid-token POST /anthropic/v1/messages 401\nagent=bot service=anthropic POST /v1/messages 200 in=1 out=2 ms=3\n')
        out = io.StringIO(); self.assertEqual(keys_cli.check(out), 0)
        self.assertIn('the key proxy is running; refused today for where a connection or a token came from: 13 (no-agent-unit: 12, token-of-another-agent: 1).', out.getvalue())
        self.journal = ''; out = io.StringIO(); self.assertEqual(keys_cli.check(out), 0); self.assertEqual(out.getvalue(), 'the key proxy is running\n')
        self.active = False
        out = io.StringIO(); self.assertEqual(keys_cli.check(out), 1); self.assertIn('WRONG  the key proxy is set up and is not running', out.getvalue())

    def test_a_request_the_service_refused_is_not_counted_as_answered(self):
        self.assertEqual(keys_cli.tally('agent=bot service=anthropic POST /v1/messages 400 in=1 out=2 ms=3\n'),
                         {'bot': {'anthropic': {'answered': 0, 'service': {'400': 1}, 'here': {}}}})

    def test_an_agent_that_calls_two_model_services_has_a_line_for_each(self):
        self.keys('add', 'anthropic', 'local'); self.keys('grant', '--show', 'bot', 'anthropic'); self.keys('grant', '--show', 'bot', 'local')
        self.journal = ('agent=bot service=anthropic POST /v1/messages 200 in=1 out=2 ms=3\n' * 3 + 'agent=bot service=local POST /v1/chat/completions 200 in=1 out=2 ms=3\n'
                        'agent=bot refused=wrong-service POST /local/v1/chat/completions 403\n')
        out = self.keys('list')[1]
        self.assertRegex(out, r'  bot +2 tokens, for anthropic, local\n      anthropic +today: 3 answered\n      local +today: 1 answered\n +the proxy refused, and forwarded nothing: 1 \(wrong-service: 1\)\n')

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

    def test_the_service_exits_with_status_2_when_its_settings_a_service_or_a_key_is_wrong(self):
        err, old = io.StringIO(), sys.stderr
        try:
            sys.stderr = err
            self.assertEqual(key_proxy.run(), 2)                       # no settings file
            self.conf('[key-proxy]\nport = 9400\nservices = absent\n'); self.assertEqual(key_proxy.run(), 2)
            os.environ['CREDENTIALS_DIRECTORY'] = os.path.join(TOP, 'none')   # as in the unit: a key that was not granted
            self.conf('[key-proxy]\nport = 9400\nservices = anthropic\n'); self.assertEqual(key_proxy.run(), 2)
        finally:
            sys.stderr = old; os.environ.pop('CREDENTIALS_DIRECTORY', None)
        self.assertEqual(err.getvalue().count('key-proxy: '), 3); self.assertNotIn(REAL, err.getvalue())

    def test_connections_the_units_open_files_cannot_serve_are_refused_when_the_service_starts(self):
        self.assertIsNone(key_proxy.fits(256, 1024)); self.assertIsNone(key_proxy.fits(21834, 65536)); self.assertIsNone(key_proxy.fits(65536, key_proxy.resource.RLIM_INFINITY))
        self.assertIn('"connections = 600" needs 1832 open files, and this service may have 1024', key_proxy.fits(600, 1024))
        self.assertIn('The most connections it can serve is 330', key_proxy.fits(600, 1024)); self.assertIsNotNone(key_proxy.fits(21835, 65536))
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'units', 'nobby-key-proxy.service')) as f: self.assertIn('\nLimitNOFILE=65536\n', f.read())
        self.keys('add', 'anthropic'); os.makedirs(os.path.join(TOP, 'held'), exist_ok=True); self.write(os.path.join(TOP, 'held', 'model-anthropic'), 'a-real-key\n')
        with open(os.path.join(ETC, 'key-proxy.conf'), 'a') as f: f.write('connections = 60000\n')
        err, old = io.StringIO(), sys.stderr
        self.addCleanup(setattr, key_proxy, 'fits', key_proxy.fits); real = key_proxy.fits; key_proxy.fits = lambda n: real(n, 65536)
        try:
            sys.stderr = err; os.environ['CREDENTIALS_DIRECTORY'] = os.path.join(TOP, 'held')
            self.assertEqual(key_proxy.run(), 2)
        finally: sys.stderr = old; os.environ.pop('CREDENTIALS_DIRECTORY', None)
        self.assertIn('"connections = 60000" needs 180032 open files', err.getvalue()); self.assertIn('The most connections it can serve is 21834', err.getvalue())

    def test_the_service_does_not_start_when_it_cannot_determine_the_unit_of_a_connection(self):
        self.keys('add', 'anthropic'); os.makedirs(os.path.join(TOP, 'held'), exist_ok=True); self.write(os.path.join(TOP, 'held', 'model-anthropic'), 'a-real-key\n')
        err, old = io.StringIO(), sys.stderr
        self.addCleanup(setattr, key_proxy.peers, 'check', key_proxy.peers.check); key_proxy.peers.check = lambda: 'NETLINK_SOCK_DIAG: Address family not supported by protocol'
        try:
            sys.stderr = err; os.environ['CREDENTIALS_DIRECTORY'] = os.path.join(TOP, 'held')
            self.assertEqual(key_proxy.run(), key_proxy.UNIDENTIFIED)
        finally: sys.stderr = old; os.environ.pop('CREDENTIALS_DIRECTORY', None)
        self.assertIn('cannot be determined (NETLINK_SOCK_DIAG', err.getvalue()); self.assertIn('does not start', err.getvalue())

class Give(Base):
    """nobby keys grant: the agent's own commands are a mock that records what it was run with."""
    def setUp(self):
        super().setUp(); self.keys('add', 'anthropic', '--port', '9555')
        self.ran, self.failing = [], {}
        def inside(agent, argv, text):
            self.ran.append((agent, argv, text))
            return self.failing.get(argv[len(self.cli)], 0), 'it said this\nand the last line with %s in it' % argv[-1]
        saved = {n: getattr(keys_cli, n) for n in ('_own_command', '_unit_command', '_sleep')}
        self.addCleanup(lambda: [setattr(keys_cli, n, v) for n, v in saved.items()])
        self.cli = ['/usr/bin/node', '/code/openclaw.mjs']
        keys_cli._own_command, keys_cli._sleep = inside, (lambda s: None)
        keys_cli._unit_command = lambda agent: ['/usr/bin/node', '--max-old-space-size=9', '/code/dist/index.js', 'gateway']

    def test_the_kind_is_read_from_the_agents_unit_and_one_said_once_is_written_there(self):
        unit = os.path.join(keys_cli.DROPINS, 'agent-bot.service'); os.makedirs(keys_cli.DROPINS, exist_ok=True)
        with open(unit, 'w') as f: f.write('[Service]\nEnvironment=NOBBY_AGENT=bot\nExecStart=/bin/true\n')
        self.assertEqual(self.keys('grant', 'bot', 'anthropic')[0], 2)                     # no kind anywhere: the command line is wrong
        self.assertEqual(self.ran, [])
        # A kind the harness does not know was written into the unit before it was refused (an outside review of f2be888).
        calls = list(self.calls)
        for kind in ('other', 'openclaw\nExecStartPre=/bin/true'):
            status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', kind)
            self.assertEqual(status, 1); self.assertIn('does not support the agent kind', err)
            with open(unit) as f: self.assertEqual(f.read(), '[Service]\nEnvironment=NOBBY_AGENT=bot\nExecStart=/bin/true\n')
        self.assertEqual((self.ran, self.calls), ([], calls))
        self.assertEqual(self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')[0], 0)
        with open(unit) as f: self.assertIn('Environment=NOBBY_AGENT=bot\nEnvironment=NOBBY_AGENT_KIND=openclaw\n', f.read())
        self.assertIn(('daemon-reload',), self.calls, 'systemd reads the line before the agent is restarted')
        ran = len(self.ran)
        self.assertEqual(self.keys('grant', 'bot', 'anthropic')[0], 0)                     # now the unit has it
        self.assertGreater(len(self.ran), ran)

    def test_it_creates_a_token_runs_the_agents_own_commands_with_it_restarts_the_agent_and_never_shows_it(self):
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual((status, err), (0, ''))
        (a1, argv1, in1), (a2, argv2, in2) = self.ran
        self.assertEqual((a1, argv1, in1), ('bot', self.cli + ['config', 'set', 'models.providers.anthropic.baseUrl', 'http://127.0.0.1:9555/anthropic'], None))
        self.assertEqual(argv2, self.cli + ['models', 'auth', 'paste-api-key', '--provider', 'anthropic'])
        made = in2.strip()
        self.assertEqual(key_proxy.known(key_proxy.tokens_file()), {key_proxy._hash(made): 'bot'})
        self.assertNotIn(made, out); self.assertIn('given to the agent, not shown', out)
        self.assertNotIn('it had for', out, 'it had none before')
        self.assertIn(('restart', 'agent-bot.service'), self.calls)

    def test_an_agent_that_does_not_start_after_the_restart_is_reported_so_with_status_1_and_what_was_done_stands(self):
        self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw'); first = self.ran[-1][2].strip()
        for restart, state, word in (((1, 'Job for agent-bot.service failed.\nSee the journal.'), 'active', 'systemd could not restart it: See the journal. The 1 token'),
                                     ((0, ''), 'failed', 'systemd reports it as "failed"'), ((0, ''), 'activating', 'systemd reports it as "activating"'),
                                     ((0, ''), None, 'systemd did not report whether it is running')):
            self.restart, self.state = restart, state
            status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw'); made = self.ran[-1][2].strip()
            self.assertEqual(status, 1, word); self.assertIn(word, err)
            self.assertNotIn('restarted, to read them', out + err); self.assertNotIn('now asks', out)
            self.assertIn('did not start after the restart to load them', err); self.assertIn('The 1 token it had for anthropic before was revoked.', err)
            self.assertIn('If it is still running, it has not loaded them, and the proxy refuses the token it holds.', err)
            self.assertIn('Restart it:  sudo systemctl restart agent-bot.service', err)
            self.assertNotIn(made, out + err); self.assertNotIn(first, out + err)
            self.assertEqual(key_proxy.known(key_proxy.tokens_file()), {key_proxy._hash(made): 'bot'}, 'the new token stands and the one before is gone')
        self.restart, self.state = (0, ''), 'active'
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual((status, err), (0, '')); self.assertIn('It was restarted, to load them. The 1 token it had for anthropic before was revoked.', out)

    def test_the_first_token_of_an_agent_that_does_not_start_after_the_restart_says_nothing_of_a_token_it_holds(self):
        self.restart = (1, '')
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual(status, 1); self.assertIn('systemd could not restart it: status 1.', err)
        self.assertIn('If it is still running, it has not loaded them. Restart it', err); self.assertNotIn('revoked', err)

    def test_given_a_second_time_the_tokens_it_had_for_that_service_are_revoked_and_those_for_another_are_not(self):
        self.keys('add', 'anthropic', 'local', '--port', '9555')
        self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw'); first = self.ran[-1][2].strip()
        self.keys('grant', '--show', 'bot', 'local'); self.keys('grant', '--show', 'other', 'anthropic')
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw'); second = self.ran[-1][2].strip()
        self.assertEqual(status, 0); self.assertIn('The 1 token it had for anthropic before was revoked.', out)
        left = key_proxy.made_for(key_proxy.tokens_file()); who = key_proxy.known(key_proxy.tokens_file())
        self.assertNotIn(key_proxy._hash(first), left); self.assertEqual(left[key_proxy._hash(second)], 'anthropic')
        self.assertEqual(sorted((who[h], s) for h, s in left.items()), [('bot', 'anthropic'), ('bot', 'local'), ('other', 'anthropic')])

    def test_hermes_is_given_the_address_and_its_pool_is_given_the_token_in_place_of_the_key(self):
        keys_cli._unit_command = lambda agent: ['/home/someone/.hermes/hermes-agent/.hermes/bin/hermes', 'gateway', 'run']
        self.cli = ['/home/someone/.hermes/hermes-agent/.hermes/bin/hermes']
        self.failing = {'auth': 0}
        self.assertEqual(self.keys('grant', 'bot', 'anthropic', '--kind', 'hermes')[0], 0)
        words = [argv[1:] for _, argv, _ in self.ran]
        self.assertEqual(words[0], ['config', 'set', 'model.base_url', 'http://127.0.0.1:9555/anthropic'])
        self.assertEqual(words[1], ['auth', 'remove', 'anthropic', '1'])
        self.assertEqual(words[2][:6], ['auth', 'add', 'anthropic', '--type', 'api-key', '--api-key'])
        self.assertIn(key_proxy._hash(words[2][6]), key_proxy.known(key_proxy.tokens_file()))

    def test_a_command_of_the_agents_that_fails_is_retried_then_the_token_is_revoked_and_an_older_one_is_kept(self):
        self.keys('grant', '--show', 'bot', 'anthropic'); before = dict(key_proxy.known(key_proxy.tokens_file()))
        self.failing = {'models': 7}
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual(status, 1); self.assertIn('own command failed with status 7: models auth paste-api-key --provider anthropic', err)
        self.assertEqual(len([r for r in self.ran if r[1][2] == 'models']), keys_cli.RETRY[0])
        self.assertEqual(key_proxy.known(key_proxy.tokens_file()), before, 'the new token is gone and the older one is not')
        self.assertNotIn(('restart', 'agent-bot.service'), self.calls)
        for _, _, text in self.ran:
            if text: self.assertNotIn(text.strip(), err)

    def test_when_the_transient_unit_cannot_be_started_that_is_reported_in_one_line_and_no_token_is_left_behind(self):
        # The agent's own command runs in a transient unit (nobby_harness/own_command.py). Whether the agent is running is not asked.
        from nobby_harness import own_command
        self.addCleanup(setattr, own_command, 'RUN_AGENT', own_command.RUN_AGENT)
        own_command.RUN_AGENT, keys_cli._own_command = os.path.join(TOP, 'no-such-helper'), REAL_OWN_COMMAND       # the real function, with a helper that is not there
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual((status, out), (1, ''))
        self.assertTrue(err.startswith('nobby keys: OpenClaw\'s own command failed with status 1: '), err)
        self.assertIn(f'Its output: {os.path.join(TOP, "no-such-helper")} could not be run (No such file or directory)\n', err)
        self.assertEqual((err.count('\n'), key_proxy.known(key_proxy.tokens_file())), (1, {}))

    def test_what_cannot_work_is_refused_before_a_token_is_created(self):
        for argv, word in ((['grant', 'bot', 'anthropic', '--kind', 'other'], 'does not support the agent kind "other"'), (['grant', 'bot', 'absent', '--kind', 'openclaw'], 'does not serve "absent"')):
            status, out, err = self.keys(*argv)
            self.assertEqual(status, 1, argv); self.assertIn(word, err)
        keys_cli._unit_command = lambda agent: ['/bin/sh', 'run.sh']
        status, out, err = self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw')
        self.assertEqual(status, 1); self.assertIn('--with "PROGRAM"', err)
        self.keys('add', 'anthropic', 'local')
        keys_cli._unit_command = lambda agent: ['/x/bin/hermes', 'gateway', 'run']
        status, out, err = self.keys('grant', 'bot', 'local', '--kind', 'hermes', '--provider', 'anthropic')
        self.assertEqual(status, 1); self.assertIn('only when it ends in /anthropic', err)
        self.assertEqual(self.ran, []); self.assertFalse(os.path.exists(key_proxy.tokens_file()))
        self.assertEqual(self.keys('grant', 'bot', 'anthropic')[0], 2)

    def test_with_names_the_agents_own_program_and_provider_the_name_the_agent_uses_for_the_service(self):
        self.cli = ['/opt/oc', 'run']
        self.assertEqual(self.keys('grant', 'bot', 'anthropic', '--kind', 'openclaw', '--with', '/opt/oc run', '--provider', 'claude')[0], 0)
        self.assertEqual(self.ran[0][1], ['/opt/oc', 'run', 'config', 'set', 'models.providers.claude.baseUrl', 'http://127.0.0.1:9555/anthropic'])

class NotRoot(Base):
    def test_a_user_who_reads_neither_the_tokens_file_nor_the_journal_is_told_so_and_never_that_no_agent_has_a_token(self):
        self.addCleanup(setattr, keys_cli, '_tokens_readable', keys_cli._tokens_readable); keys_cli._tokens_readable = lambda path: False
        self.readable = False
        self.journal = 'agent=bot service=claude POST /v1/messages 200 12ms in=1 out=2\n'
        status, out, err = self.keys('list')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('Which agents hold a token is not known: this user cannot read', out); self.assertIn('The requests of today are not known', out)
        self.assertNotIn('No agent has a token', out); self.assertNotIn('answered', out)


if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
