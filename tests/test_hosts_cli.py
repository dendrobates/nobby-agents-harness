# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby network (nobby_harness/hosts_cli.py). systemd, the journal, root and the clock are
mocks, and every path is under a temporary directory. So these test what the command writes
and prints, not that systemd then limits the agent: that is tested on a machine."""
import json, io, os, shutil, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-hosts-cli-test-')
ETC = os.path.join(TOP, 'etc')
os.environ['NOBBY_AGENTS_ETC'] = ETC
sys.path.insert(0, REPO)
from nobby_harness import host_proxy, hosts_cli, keys_cli
ENFORCED = hosts_cli._enforced          # the real one; the tests of limit put a mock in its place

NOW = 1_800_000_000

class Base(unittest.TestCase):
    def setUp(self):
        self.units = os.path.join(TOP, 'systemd')
        for d in (ETC, self.units): os.makedirs(d, exist_ok=True)
        self.addCleanup(shutil.rmtree, TOP, True)
        for a in ('bot', 'other'): self.write(os.path.join(self.units, f'agent-{a}.service'), '[Service]\n')
        self.calls, self.active, self.journal = [], {hosts_cli.UNIT}, ''
        class Done:
            def __init__(s, code, said=''): s.returncode, s.stdout = code, said
        # systemd as a mock. It has a unit's limit loaded once daemon-reload ran while the
        # drop-in existed; a running unit has an invocation ID, which a restart changes.
        self.held, self.began, self.under_way = set(), {}, set()
        self.says_nothing_of, self.also_allowed, self.down_after_restart = set(), '', None      # faults, each for one test
        self.restarted, self.state_after_restart = set(), None          # the state systemd reports for a unit once it was restarted; '' is no response
        self.way_starts = self.reload_works = self.restart_works = self.restart_moves_on = self.reads_drop_ins = True
        def systemctl(*argv):
            self.calls.append(argv)
            if argv[0] == 'enable' and self.way_starts: self.active.add(argv[-1])
            if argv[0] == 'daemon-reload':
                if not self.reload_works: return Done(1)
                self.held = {a for a in ('bot', 'other') if self.reads_drop_ins and os.path.exists(hosts_cli.dropin(a))}
            if argv[0] == 'restart':
                if not self.restart_works: self.active.discard(argv[-1]); return Done(1)
                if self.restart_moves_on: self.began[argv[-1]] = self.began.get(argv[-1], 0) + 1
                self.restarted.add(argv[-1])
                if self.down_after_restart is not None:
                    if self.down_after_restart == 0: self.active.discard(argv[-1])
                    self.down_after_restart -= 1
            if argv[0] == 'show':
                name, which = argv[1], argv[3]
                agent = name[len('agent-'):-len('.service')]
                if which in self.says_nothing_of: return Done(1)
                if which == 'IPAddressDeny': return Done(0, '::/0 0.0.0.0/0\n' if agent in self.held else '\n')
                if which == 'IPAddressAllow':
                    line = next((l for l in self.read(hosts_cli.dropin(agent)).splitlines() if l.startswith('IPAddressAllow=')), '=') if agent in self.held else '='
                    return Done(0, ' '.join(a + ('/128' if ':' in a else '/32') for a in line.split('=', 1)[1].split()) + self.also_allowed + '\n')
                if which == 'ActiveState' and self.state_after_restart is not None and name in self.restarted:
                    return Done(0, self.state_after_restart + '\n') if self.state_after_restart else Done(1)
                if which == 'ActiveState': return Done(0, 'activating\n' if name in self.under_way else 'active\n' if name in self.active else 'inactive\n')
                if which == 'InvocationID': return Done(0, f'start-{self.began.get(name, 0)}\n' if name in self.active or name in self.under_way else '\n')
            return Done(0 if argv[0] != 'is-active' or argv[-1] in self.active else 3)
        self.enforced = True
        saved = {n: getattr(hosts_cli, n) for n in ('_readable', '_root', '_systemctl', '_journal', '_now', 'DROPINS', '_enforced')}
        self.addCleanup(lambda: [setattr(hosts_cli, n, v) for n, v in saved.items()])
        hosts_cli._root, hosts_cli._systemctl, hosts_cli._journal = (lambda: True), systemctl, (lambda: self.journal)
        hosts_cli._enforced = lambda: self.enforced
        self.readable = True; hosts_cli._readable = lambda: self.readable      # whether this user reads the system journal
        hosts_cli._now, hosts_cli.DROPINS = (lambda: NOW), self.units

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f: f.write(text)
    def read(self, path):
        with open(path) as f: return f.read()
    def hosts(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        return hosts_cli.main(list(argv), out, err), out.getvalue(), err.getvalue()
    def ok(self, *argv):
        status, out, err = self.hosts(*argv)
        self.assertEqual((status, err), (0, ''), out)
        return out
    def no(self, *argv, status=1):
        got, out, err = self.hosts(*argv)
        self.assertEqual((got, out), (status, ''), err)
        return err
    def did(self, *verbs): return [c for c in self.calls if c[0] in verbs]

class Limit(Base):
    def test_it_gives_an_address_an_empty_list_and_a_drop_in_and_starts_the_egress_proxy(self):
        self.active.discard(hosts_cli.UNIT)
        out = self.ok('limit', 'bot')
        self.assertEqual(hosts_cli.state('bot'), {'address': '127.0.1.2', 'names': [], 'watch': 0, 'resolver': False, 'kind': None})
        d = self.read(hosts_cli.dropin('bot'))
        self.assertIn('IPAddressDeny=any\nIPAddressAllow=127.0.0.1 ::1 127.0.1.2\n', d)
        for v in ('HTTPS_PROXY', 'HTTP_PROXY', 'https_proxy', 'http_proxy'): self.assertIn(f'{v}=http://127.0.1.2:9401', d)
        self.assertIn('NO_PROXY=127.0.0.1,localhost', d); self.assertIn('NODE_USE_ENV_PROXY=1', d)
        self.assertNotIn('127.0.0.53', d)
        self.assertEqual(self.did('daemon-reload', 'enable', 'restart'), [('daemon-reload',), ('enable', '--now', hosts_cli.UNIT)], 'an agent that is not running is not started')
        for said in ('none: it reaches no other machine', 'blocked for it', 'limited from its next start', 'A command of sudo nobby exec is limited too', 'without root, is not.'): self.assertIn(said, out)
        self.assertEqual(os.stat(host_proxy.file_of('bot')).st_mode & 0o777, 0o644)

    def test_a_running_agent_is_restarted_and_names_given_are_its_list(self):
        self.active.add('agent-bot.service')
        out = self.ok('limit', 'bot', 'API.Example.com', '*.example.org', 'example.net:8443')
        self.assertEqual(hosts_cli.state('bot')['names'], ['*.example.org', 'api.example.com', 'example.net:8443'])
        self.assertEqual(self.did('restart'), [('restart', 'agent-bot.service')])
        self.assertIn('It was restarted, to be limited.', out)

    def says_not_limited(self, *why):
        status, out, err = self.hosts('limit', 'bot')
        self.assertEqual((status, err), (1, ''), out)
        self.assertEqual(out.splitlines()[0], 'The agent "bot" is not limited yet.'); self.assertNotIn('is limited:', out)
        for said in why: self.assertIn(said, out)
        return out

    def test_it_is_not_called_limited_when_systemd_daemon_reload_failed(self):
        self.active.add('agent-bot.service'); self.reload_works = False
        self.says_not_limited('systemctl daemon-reload failed', 'sudo nobby network limit bot')
        self.assertEqual(self.did('restart'), [], 'restarted, it would run as before and be called limited')

    def test_it_is_not_called_limited_when_systemd_has_not_loaded_the_limit_for_its_unit(self):
        self.reads_drop_ins = False          # as when another drop-in, read after this one, removes the limit
        self.says_not_limited('systemd has not loaded the limit for its unit', 'systemctl show agent-bot.service -p IPAddressDeny')

    def test_it_is_not_called_limited_when_it_runs_and_was_not_restarted(self):
        self.active.add('agent-bot.service'); self.restart_moves_on = False     # systemctl restart succeeded, and the same process runs
        self.says_not_limited('It could not be restarted, and the running processes are not limited')

    def test_a_run_that_is_in_progress_is_reported_to_be_unlimited_and_is_not_ended(self):
        self.under_way.add('agent-bot.service')
        self.says_not_limited('A run of it is in progress, and that run is not limited', 'sudo systemctl stop agent-bot.service')
        self.assertEqual(self.did('restart', 'stop'), [])

    def test_one_that_was_stopped_and_did_not_restart_is_limited_and_said_to_be_down(self):
        self.active.add('agent-bot.service'); self.restart_works = False
        status, out, err = self.hosts('limit', 'bot')
        self.assertEqual(status, 1); self.assertIn('The agent "bot" is limited', out)
        self.assertIn('It was stopped to be limited and did not restart', out)

    def test_it_is_not_called_limited_when_its_unit_may_reach_more_than_the_limit_allows(self):
        self.also_allowed = ' 10.0.0.0/8'             # as another drop-in of the unit adds
        self.says_not_limited('Its unit may reach more than the limit allows: 10.0.0.0/8', 'systemctl cat agent-bot.service')
        self.also_allowed = ''; self.assertIn('is limited:', self.ok('limit', 'bot', '--dns'))        # the name service's own addresses are the limit's

    def test_an_answer_systemd_did_not_give_is_never_treated_as_one(self):
        self.active.add('agent-bot.service')
        for which, said in (('ActiveState', 'systemd did not report whether it is running'), ('InvocationID', 'It could not be restarted, and the running processes are not limited'),
                            ('IPAddressAllow', 'systemd did not report which addresses its unit may reach'), ('IPAddressDeny', 'systemd has not loaded the limit')):
            self.says_nothing_of = {which}
            self.says_not_limited(said)
        self.says_nothing_of = set(); self.assertIn('is limited:', self.ok('limit', 'bot'))

    def test_one_that_was_restarted_and_is_not_up_is_limited_and_said_to_be_down(self):
        self.active.add('agent-bot.service'); self.down_after_restart = 0
        status, out, err = self.hosts('limit', 'bot')
        self.assertEqual(status, 1); self.assertIn('The agent "bot" is limited', out); self.assertIn('did not restart', out)

    def test_one_restarted_whose_state_systemd_does_not_report_as_active_or_down_is_not_said_to_be_stopped(self):
        for state, said in (('', 'systemd did not respond'), ('activating', 'state: activating'), ('deactivating', 'state: deactivating')):
            self.restarted.clear(); self.active.add('agent-bot.service'); self.state_after_restart = state
            status, out, err = self.hosts('limit', 'bot')
            self.assertEqual((status, err), (1, ''), out); self.assertIn('The agent "bot" is limited', out)
            self.assertIn(f'It was restarted, to be limited. systemd did not report it as active ({said}). See: systemctl status agent-bot.service', out)
            self.assertNotIn('did not restart', out); self.assertNotIn('It was stopped', out)
            self.assertEqual(len(self.did('restart')), 1); self.calls.clear()

    def test_the_test_of_the_machine_on_a_kernel_without_ipv6_tests_127_0_0_1_alone(self):
        import errno, socket, subprocess, types
        real = socket.socket
        def no_ipv6(family=socket.AF_INET, *a, **k):
            if family == socket.AF_INET6: raise OSError(self.error, 'no socket')
            return real(family, *a, **k)
        self.addCleanup(setattr, hosts_cli.socket, 'socket', real); hosts_cli.socket.socket = no_ipv6
        runs = []
        def run(argv, **k):
            runs.append(argv); return types.SimpleNamespace(stdout='reached\n' if len(runs) == 1 else 'no-answer\n', returncode=0)
        self.addCleanup(setattr, hosts_cli.subprocess, 'run', subprocess.run); hosts_cli.subprocess.run = run
        self.error = errno.EAFNOSUPPORT
        self.assertIs(ENFORCED(), True)
        self.assertEqual(runs[0][runs[0].index(hosts_cli.TRY) + 1], '127.0.0.1'); self.assertEqual(len(runs[0]) - runs[0].index(hosts_cli.TRY) - 1, 2)
        # Any other failure to create the socket leaves the result unknown, and no unit is started.
        runs.clear(); self.error = errno.EMFILE
        self.assertIs(ENFORCED(), None); self.assertEqual(runs, [])

    def test_the_test_of_the_machine_takes_only_no_answer_or_not_permitted_at_every_address_as_blocked(self):
        import subprocess, types
        runs = []
        def answers(control, with_rule, code=0):
            said = iter((control, with_rule))
            def run(argv, **k):
                runs.append(argv); return types.SimpleNamespace(stdout=next(said), returncode=code)
            return run
        self.addCleanup(setattr, hosts_cli.subprocess, 'run', subprocess.run)
        n = None
        def tried(control, with_rule, code=0):
            hosts_cli.subprocess.run = answers(control, with_rule, code)
            return ENFORCED()
        first = tried('reached\nreached\n', 'no-answer\nnot-permitted\n')
        n = (len(runs[0]) - runs[0].index(hosts_cli.TRY) - 1) // 2                 # the addresses this machine has: 127.0.0.1, and ::1 where there is one
        every = lambda word: (word + '\n') * n
        self.assertIs(first if n == 2 else tried(every('reached'), every('no-answer')), True)
        self.assertIs(tried(every('reached'), every('not-permitted')), True)
        self.assertIn('IPAddressDeny=any', runs[-1]); self.assertNotIn('IPAddressDeny=any', runs[-2])
        self.assertIs(tried(every('reached'), every('reached')), False)
        self.assertIs(tried(every('reached'), every('failed ECONNREFUSED')), None, 'a try that fails in another way shows nothing')
        self.assertIs(tried(every('failed ENETUNREACH'), every('no-answer')), None, 'without the rule it has to reach it')
        self.assertIs(tried(every('reached'), every('no-answer'), code=1), None)
        if n == 2: self.assertIs(tried(every('reached'), 'no-answer\nreached\n'), False, 'kept from one address and not from the other')

    def test_a_machine_that_does_not_enforce_ip_address_filtering_limits_no_agent_and_nothing_is_written(self):
        for answer, said in ((False, 'does not enforce systemd IP address filtering'), (None, 'could not be tested')):
            self.enforced = answer
            self.assertIn(said, self.no('limit', 'bot'))
            self.assertFalse(os.path.exists(hosts_cli.dropin('bot'))); self.assertFalse(os.path.exists(host_proxy.file_of('bot')))
            self.assertEqual(self.calls, [])

    def test_each_agent_gets_an_address_of_its_own_and_keeps_it(self):
        self.ok('limit', 'bot'); self.ok('limit', 'other', 'example.com')
        self.assertEqual((hosts_cli.state('bot')['address'], hosts_cli.state('other')['address']), ('127.0.1.2', '127.0.1.3'))
        self.ok('open', 'bot'); self.ok('limit', 'bot')
        self.assertEqual(hosts_cli.state('bot')['address'], '127.0.1.2', 'the address that came free')
        self.ok('limit', 'other', 'example.org')
        self.assertEqual((hosts_cli.state('other')['address'], hosts_cli.state('other')['names']), ('127.0.1.3', ['example.com', 'example.org']), 'given again: the same address, the list kept and added to')

    def test_dns_is_allowed_only_with_the_option_and_blocked_again_without(self):
        out = self.ok('limit', 'bot', '--dns')
        self.assertIn('IPAddressAllow=127.0.0.1 ::1 127.0.1.2 127.0.0.53 127.0.0.54\n', self.read(hosts_cli.dropin('bot')))
        self.assertTrue(hosts_cli.state('bot')['resolver']); self.assertIn('allowed for it', out)
        self.ok('limit', 'bot')
        self.assertNotIn('127.0.0.53', self.read(hosts_cli.dropin('bot'))); self.assertFalse(hosts_cli.state('bot')['resolver'])

    def test_the_port_is_the_egress_proxys_own(self):
        self.write(os.path.join(ETC, 'host-proxy.conf'), '[host-proxy]\nport = 9555\n')
        self.ok('limit', 'bot')
        self.assertIn('HTTPS_PROXY=http://127.0.1.2:9555', self.read(hosts_cli.dropin('bot')))

    def test_an_egress_proxy_that_does_not_start_is_reported_and_is_a_failure(self):
        self.active.discard(hosts_cli.UNIT); self.way_starts = False
        status, out, err = self.hosts('limit', 'bot')
        self.assertEqual(status, 1); self.assertIn('The egress proxy did not start, so the agent reaches no other machine', out)

    def test_what_is_refused_writes_nothing(self):
        self.assertIn('there is no agent "ghost"', self.no('limit', 'ghost'))
        for bad, why in (('*', 'every host'), ('*.com', 'two labels or more'), ('exa mple', 'not the name of a host'), ('a.b:99999', 'a port is')):
            self.assertIn(why, self.no('limit', 'bot', bad))
        self.assertEqual(sorted(os.listdir(self.units)), ['agent-bot.service', 'agent-other.service'])
        self.assertFalse(os.path.exists(host_proxy.file_of('bot'))); self.assertFalse(os.path.exists(hosts_cli.dropin('bot')))
        self.assertEqual(self.calls, [])

    def test_a_list_that_cannot_be_parsed_stops_a_new_address_being_given(self):
        self.write(host_proxy.file_of('other'), '[hosts]\naddress = 10.0.0.1\n')
        self.assertIn('"address" is an IPv4 loopback address', self.no('limit', 'bot'))
        self.assertFalse(os.path.exists(host_proxy.file_of('bot')))

    def test_only_root_and_only_a_valid_command_line(self):
        hosts_cli._root = lambda: False
        self.assertIn('run it as root', self.no('limit', 'bot'))
        hosts_cli._root = lambda: True
        for argv in ((), ('limit',), ('limit', 'bot', '--stop'), ('allow', 'bot'), ('watch', 'bot', '--hours', '0'), ('watch', 'bot', '--hours', '169'),
                     ('watch', 'bot', '--hours'), ('watch', 'bot', '--hours', '2', '--stop'), ('open', 'bot', 'x'), ('allow', 'bot', '--all'), ('list', 'a', 'b'), ('frob', 'bot')):
            self.assertIn('nobby network limit AGENT', self.no(*argv, status=2), argv)

class Change(Base):
    def setUp(self):
        super().setUp(); self.ok('limit', 'bot', 'example.com'); self.calls.clear()

    def test_allow_and_deny_change_the_list_and_start_nothing(self):
        out = self.ok('allow', 'bot', 'pypi.org', 'Example.com', '*.example.org')
        self.assertIn('may now reach: pypi.org, *.example.org', out)
        self.assertEqual(hosts_cli.state('bot')['names'], ['*.example.org', 'example.com', 'pypi.org'])
        self.assertIn('Already on the list', self.ok('allow', 'bot', 'pypi.org'))
        self.ok('deny', 'bot', 'pypi.org', 'example.com')
        self.assertEqual(hosts_cli.state('bot')['names'], ['*.example.org'])
        self.assertEqual(self.calls, [], 'the egress proxy reads the file again by itself')
        self.assertEqual(hosts_cli.state('bot')['address'], '127.0.1.2')

    def test_deny_of_a_name_that_is_not_there_changes_nothing(self):
        self.assertIn('not on the list of the agent "bot": pypi.org', self.no('deny', 'bot', 'example.com', 'pypi.org'))
        self.assertEqual(hosts_cli.state('bot')['names'], ['example.com'])

    def test_no_entry_allows_every_host(self):
        for bad in ('*', '*.', '*.com', '*.*.com'): self.no('allow', 'bot', bad)
        self.assertEqual(hosts_cli.state('bot')['names'], ['example.com'])

    def test_an_agent_that_is_not_limited_is_told_how(self):
        for argv in (('allow', 'other', 'example.com'), ('deny', 'other', 'example.com'), ('watch', 'other'), ('list', 'other')):
            self.assertIn('sudo nobby network limit other', self.no(*argv))

    def test_watch_is_a_day_unless_told_and_ends_by_itself_or_when_stopped(self):
        out = self.ok('watch', 'bot')
        self.assertEqual(hosts_cli.state('bot')['watch'], NOW + 24 * 3600); self.assertIn('for 24 hours', out); self.assertIn('not limited to its list', out)
        self.ok('watch', 'bot', '--hours', '168'); self.assertEqual(hosts_cli.state('bot')['watch'], NOW + 168 * 3600)
        self.assertEqual(host_proxy.read('bot')['watch'], NOW + 168 * 3600, 'the egress proxy reads the same time')
        self.assertIn('watched until', self.ok('list')); self.assertIn('every host is allowed', self.ok('deny', 'bot', 'example.com'))
        self.assertIn('not watched any more', self.ok('watch', 'bot', '--stop')); self.assertEqual(hosts_cli.state('bot')['watch'], 0)
        self.ok('watch', 'bot', '--hours', '1'); hosts_cli._now = lambda: NOW + 3601
        self.assertNotIn('watched until', self.ok('list'), 'a watch that has ended is not shown')
        self.assertEqual([c for c in self.calls if c[0] != 'is-active'], [], 'nothing is restarted')

    def test_open_removes_the_limit_and_stops_the_egress_proxy_when_no_agent_is_left(self):
        self.ok('limit', 'other'); self.active.add('agent-bot.service'); self.calls.clear()
        out = self.ok('open', 'bot')
        self.assertFalse(os.path.exists(hosts_cli.dropin('bot'))); self.assertFalse(os.path.exists(host_proxy.file_of('bot')))
        self.assertFalse(os.path.exists(os.path.dirname(hosts_cli.dropin('bot'))), 'its empty drop-in directory goes too')
        self.assertEqual(self.did('daemon-reload', 'restart', 'disable'), [('daemon-reload',), ('restart', 'agent-bot.service')], 'another agent is limited: the egress proxy stays')
        self.assertIn('reaches any host', out); self.assertIn('It was restarted.', out)
        self.ok('open', 'other')
        self.assertEqual(self.did('disable'), [('disable', '--now', hosts_cli.UNIT)])
        self.assertIn('is not limited', self.no('open', 'bot'))

    def test_open_reads_what_systemd_has_loaded_and_a_limit_that_is_still_there_is_exit_1_and_no_restart(self):
        # Through release 0.8.6.1 the result of daemon-reload was not read and the agent was reported as not limited.
        self.active.add('agent-bot.service'); self.reload_works = False; self.calls.clear()
        status, out, err = self.hosts('open', 'bot')
        self.assertEqual((status, err, os.path.exists(hosts_cli.dropin('bot')), self.did('restart', 'disable')), (1, '', False, []))
        self.assertIn('systemd still has the limit loaded for agent-bot.service: IPAddressDeny=::/0 0.0.0.0/0.', out); self.assertIn('The agent is still limited.', out)
        self.assertNotIn('reaches any host', out)
        self.reload_works = True; self.ok('limit', 'bot'); self.says_nothing_of.add('IPAddressDeny')        # no answer is not "the limit is gone"
        status, out, err = self.hosts('open', 'bot')
        self.assertEqual(status, 1); self.assertIn('it did not report IPAddressDeny', out)

    def test_open_leaves_other_drop_ins_of_the_unit(self):
        mine = os.path.join(os.path.dirname(hosts_cli.dropin('bot')), '50-mine.conf'); self.write(mine, '[Service]\n')
        self.ok('open', 'bot'); self.assertTrue(os.path.exists(mine))

class List(Base):
    LINES = ('the egress proxy, on port 9401 at each agent\'s own address\n'
             'agent=bot host=example.com:443 allowed in=10 out=20\nagent=bot host=example.com:443 allowed in=1 out=2\n'
             'agent=bot host=pypi.org:443 refused=host-not-allowed\nagent=bot host=pypi.org:443 refused=host-not-allowed\nagent=bot host=10.0.0.5:443 refused=ip-address-not-allowed\n'
             'agent=bot host=models.dev:443 watched in=5 out=6\nagent=bot host=example.com:80 watched in=5 out=6\n'
             'agent=other host=example.org:443 allowed in=1 out=1\nagent=bot unread=ConfigError\n')

    def test_a_user_who_cannot_read_the_journal_is_told_the_counts_are_not_known_and_never_that_no_host_was_requested(self):
        self.ok('limit', 'bot', 'example.com'); self.journal = self.LINES
        self.readable = False
        one = self.ok('list', 'bot')
        self.assertIn('Today: not known. This user cannot read the journal of the system', one); self.assertNotIn('it requested no host', one); self.assertNotIn('allowed  ', one)
        self.assertIn('example.com', one)                          # its list is a file this user reads
        every = self.ok('list')
        self.assertIn('today: not known', every); self.assertIn('The counts are not known: this user cannot read the journal', every); self.assertNotIn('0 allowed', every)

    def test_show_takes_since_and_passes_it_to_journalctl_and_list_takes_neither_since_nor_json(self):
        self.ok('limit', 'bot', 'example.com')
        asked = []
        hosts_cli._journal = lambda since='today': (asked.append(since), self.LINES)[1]
        self.assertIn('Since yesterday:', self.ok('list', 'bot', '--since', 'yesterday')); self.assertEqual(asked, ['yesterday'])
        self.assertIn('Today:', self.ok('list', 'bot')); self.assertEqual(asked, ['yesterday', 'today'])
        for argv in (('list', '--json'), ('list', '--since', 'yesterday'), ('list', 'bot', '--since'), ('list', 'bot', '--since', '-1h', '--bad')): self.no(*argv, status=2)

    def test_show_json_has_the_policy_from_the_file_and_systemd_and_the_connections_by_host(self):
        self.ok('limit', 'bot', 'example.com', 'pypi.org:8443'); self.journal = self.LINES + 'agent=bot host=- refused=unidentified n=3\n'
        status, out, err = self.hosts('list', 'bot', '--json')
        d = json.loads(out)
        self.assertEqual((status, err, out.count('\n'), d['status'], d['command'], d['schema']), (0, '', 1, 'ok', 'network show', 1))
        self.assertEqual(d['policy'], {'status': 'ok', 'policy': 'limited', 'address': '127.0.1.2', 'dns': False, 'watch_until': None, 'hosts': ['example.com', 'pypi.org:8443']})
        self.assertEqual(d['connections']['since'], 'today')
        self.assertEqual(d['connections']['hosts'], [
            {'host': '-', 'allowed': 0, 'watched': 0, 'refused': 3, 'reasons': ['unidentified']},
            {'host': '10.0.0.5:443', 'allowed': 0, 'watched': 0, 'refused': 1, 'reasons': ['ip-address-not-allowed']},
            {'host': 'example.com:443', 'allowed': 2, 'watched': 0, 'refused': 0, 'reasons': []},
            {'host': 'example.com:80', 'allowed': 0, 'watched': 1, 'refused': 0, 'reasons': []},
            {'host': 'models.dev:443', 'allowed': 0, 'watched': 1, 'refused': 0, 'reasons': []},
            {'host': 'pypi.org:443', 'allowed': 0, 'watched': 0, 'refused': 2, 'reasons': ['host-not-allowed']}])

    def test_show_json_for_a_user_who_cannot_read_the_journal_is_partial_with_the_policy_and_connections_unavailable(self):
        self.ok('limit', 'bot', 'example.com'); self.journal = self.LINES
        self.readable = False
        status, out, err = self.hosts('list', 'bot', '--json')
        d = json.loads(out)
        self.assertEqual((status, d['status'], d['policy']['status']), (0, 'partial', 'ok'))
        self.assertEqual(d['connections'], {'status': 'unavailable', 'reason': 'permission_denied', 'since': None, 'hosts': None})

    def test_show_json_for_an_agent_with_no_list_is_open_and_for_no_such_agent_an_error_document(self):
        status, out, err = self.hosts('list', 'other', '--json')
        self.assertEqual((status, json.loads(out)['policy']), (0, {'status': 'ok', 'policy': 'open', 'address': None, 'dns': None, 'watch_until': None, 'hosts': []}))
        status, out, err = self.hosts('list', 'nobody', '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (1, 'agent_not_found')); self.assertIn('there is no agent "nobody"', err)

    def test_the_lines_are_counted_by_agent_and_host(self):
        t = hosts_cli.tally(self.LINES)
        many = hosts_cli.tally('agent=bot host=- refused=no-agent-unit n=12 unit=user@1000.service\nagent=bot host=- refused=no-agent-unit n=3 unit=cron.service\n'
                               'agent=bot host=- refused=unit-of-another-agent n=1 unit=agent-mail.service\nagent=bot host=a.test:443 refused=host-not-allowed\n')
        self.assertEqual(many['bot']['refused'], {'-': {'no-agent-unit': 15, 'unit-of-another-agent': 1}, 'a.test:443': {'host-not-allowed': 1}})
        self.assertEqual(t['bot'], {'allowed': {'example.com:443': 2}, 'watched': {'models.dev:443': 1, 'example.com:80': 1},
                                    'refused': {'pypi.org:443': {'host-not-allowed': 2}, '10.0.0.5:443': {'ip-address-not-allowed': 1}}})
        self.assertEqual(t['other']['allowed'], {'example.org:443': 1})

    def test_every_limited_agent_and_one_agents_hosts(self):
        self.ok('limit', 'bot', 'example.com'); self.ok('limit', 'other'); self.journal = self.LINES
        hosts_cli._root = lambda: False                          # list is not root's alone
        out = self.ok('list')
        self.assertIn('The egress proxy is running: on port 9401', out)
        self.assertRegex(out, r'bot +127\.0\.1\.2 +1 name +today: 2 allowed, 2 watched, 3 refused')
        self.assertRegex(out, r'other +127\.0\.1\.3 +0 names +today: 1 allowed, 0 watched, 0 refused')
        out = self.ok('list', 'bot')
        self.assertIn('through the egress proxy at 127.0.1.2:\n  example.com\n', out); self.assertIn('DNS is blocked for it.', out)
        self.assertRegex(out, r'allowed +example\.com:443 +2\n'); self.assertRegex(out, r'watched +models\.dev:443 +1 +not on its list\n')
        self.assertRegex(out, r'watched +example\.com:80 +1\n'); self.assertRegex(out, r'refused +pypi\.org:443 +2 +host-not-allowed\n')
        self.assertIn('its list is empty', self.ok('list', 'other'))

    def test_what_is_wrong_is_reported(self):
        self.active.discard(hosts_cli.UNIT)
        self.assertIn('The egress proxy is not running', self.ok('list')); self.assertIn('No agent is limited.', self.ok('list'))
        self.active.add(hosts_cli.UNIT); self.ok('limit', 'bot'); os.unlink(hosts_cli.dropin('bot'))
        self.assertIn('its unit has no limit: sudo nobby network limit bot', self.ok('list'))
        self.assertIn('Its unit has no limit, so it reaches any host', self.ok('list', 'bot'))
        self.assertIn('Today: it requested no host.', self.ok('list', 'bot'))
        self.write(host_proxy.file_of('other'), '[hosts]\nnames = *\n')
        self.assertIn('its list cannot be parsed, so it reaches no other machine', self.ok('list'))

class AKind(Base):
    """An agent the harness supports: its own component is configured for the egress proxy with its own commands."""
    def setUp(self):
        super().setUp()
        self.write(os.path.join(self.units, 'agent-bot.service'), '[Service]\nExecStart=/x/sandbox \\\n    -- /usr/bin/node /opt/oc/dist/index.js gateway\n')
        self.inside, self.fails = [], set()
        def inside(agent, argv, text):
            self.inside.append((agent, argv))
            return (1, 'no such setting') if argv[3] in self.fails else (0, '')        # argv: its program's two words, then config set|unset ...
        saved = (keys_cli._own_command, keys_cli._sleep)
        self.addCleanup(lambda: (setattr(keys_cli, '_own_command', saved[0]), setattr(keys_cli, '_sleep', saved[1])))
        keys_cli._own_command, keys_cli._sleep = inside, (lambda s: None)
        self.active.add('agent-bot.service')

    UNIT = '[Service]\nEnvironment=NOBBY_AGENT=bot\n%sExecStart=/x/sandbox \\\n    -- /usr/bin/node /opt/oc/dist/index.js gateway\n'

    def test_the_kind_said_once_is_written_into_the_unit_of_an_agent_adopted_before_it_was_stored_there(self):
        unit = os.path.join(self.units, 'agent-bot.service'); self.write(unit, self.UNIT % '')
        # A kind the harness does not know was written into the unit before it was refused, a newline in it included
        # (an outside review of f2be888).
        for kind in ('other', 'openclaw\nExecStartPre=/bin/true'):
            self.assertIn('does not support the agent kind', self.no('limit', 'bot', '--kind', kind))
            self.assertEqual(self.read(unit), self.UNIT % '')
        self.ok('limit', 'bot', '--kind', 'openclaw')
        self.assertEqual(self.read(unit), self.UNIT % 'Environment=NOBBY_AGENT_KIND=openclaw\n')

    def test_an_agent_whose_unit_says_its_kind_is_limited_as_that_kind_with_no_option(self):
        self.write(os.path.join(self.units, 'agent-bot.service'), self.UNIT % 'Environment=NOBBY_AGENT_KIND=openclaw\n')
        out = self.ok('limit', 'bot')
        self.assertEqual(hosts_cli.state('bot')['kind'], 'openclaw'); self.assertIn('OpenClaw\'s own components were configured for the egress proxy', out)

    def test_a_running_openclaw_is_configured_for_the_egress_proxy_for_its_browser_and_restarted(self):
        out = self.ok('limit', 'bot', '--kind', 'openclaw')
        cli = ['/usr/bin/node', '/opt/oc/openclaw.mjs']
        self.assertEqual(self.inside, [('bot', cli + ['config', 'set', 'browser.ssrfPolicy.dangerouslyAllowPrivateNetwork', 'true']),
                                       ('bot', cli + ['config', 'set', 'browser.extraArgs', '["--proxy-server=http://127.0.1.2:9401"]'])])
        self.assertEqual(self.did('restart'), [('restart', 'agent-bot.service')] * 2, 'once to be limited, once to read its settings')
        self.assertIn('OpenClaw\'s own components were configured for the egress proxy, with 2 of its own settings', out)
        self.assertEqual(hosts_cli.state('bot')['kind'], 'openclaw')
        self.assertIn('127.0.0.53', self.read(hosts_cli.dropin('bot')), 'its file says it needs the name service'); self.assertIn('allowed for it', out)
        self.assertEqual(host_proxy.read('bot')['address'], '127.0.1.2', 'the egress proxy reads a file that names a kind')

    def test_one_that_is_not_running_is_limited_and_told_what_is_left(self):
        self.active.discard('agent-bot.service')
        out = self.ok('limit', 'bot', '--kind', 'openclaw')
        self.assertEqual(self.inside, []); self.assertIn('Once it runs:  sudo nobby network limit bot', out)

    def test_the_kind_is_stored_so_limit_again_gives_the_settings_again(self):
        self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear()
        self.ok('limit', 'bot', 'example.com')
        self.assertEqual(len(self.inside), 2); self.assertEqual(hosts_cli.state('bot')['kind'], 'openclaw')

    def test_a_command_of_its_own_that_fails_is_reported_and_is_a_failure_and_the_limit_stays(self):
        self.fails.add('set')
        status, out, err = self.hosts('limit', 'bot', '--kind', 'openclaw')
        self.assertEqual(status, 1); self.assertIn('were not configured for the egress proxy, and reach no other machine', out); self.assertIn('Its output: no such setting', out)
        self.assertEqual(len(self.inside), hosts_cli.RETRY[0], 'tried as often as an agent that is restarting needs')
        self.assertTrue(os.path.exists(hosts_cli.dropin('bot')))

    def test_a_command_that_fails_at_first_is_tried_again_and_one_that_keeps_failing_is_reported_with_its_output(self):
        # The command runs in a transient unit (nobby_harness/own_command.py): the agent need not be running for it.
        real, tries = keys_cli._own_command, []
        def not_yet(agent, argv, text):
            tries.append(argv)
            if len(tries) < 3: return 1, 'its settings are in use'
            return real(agent, argv, text)
        keys_cli._own_command = not_yet
        self.assertIn('own components were configured for the egress proxy', self.ok('limit', 'bot', '--kind', 'openclaw'))
        self.assertEqual((len(tries), len(self.inside)), (4, 2))
        keys_cli._own_command = lambda *a: (2, 'nobby run: no unit agent-bot.service')
        status, out, _ = self.hosts('limit', 'bot', '--kind', 'openclaw')
        self.assertEqual(status, 1); self.assertIn('reach no other machine', out); self.assertIn('failed with status 2', out); self.assertIn('Its output: nobby run: no unit agent-bot.service', out)

    def test_a_kind_with_nothing_of_its_own_to_tell_runs_nothing_inside(self):
        self.assertNotIn('own parts', self.ok('limit', 'bot', '--kind', 'hermes')); self.assertEqual(self.inside, [])
        self.assertEqual(self.did('restart'), [('restart', 'agent-bot.service')])

    def test_a_kind_the_harness_does_not_know_writes_nothing(self):
        self.assertIn('does not support the agent kind "nobody"', self.no('limit', 'bot', '--kind', 'nobody'))
        self.assertFalse(os.path.exists(host_proxy.file_of('bot')))

    def test_open_reverts_its_own_settings_first_and_needs_it_running(self):
        self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear()
        self.active.discard('agent-bot.service')
        self.assertIn('Start it, then open it', self.no('open', 'bot')); self.assertTrue(os.path.exists(hosts_cli.dropin('bot')))
        self.active.add('agent-bot.service'); self.fails.add('unset')          # a setting that no longer exists does not stop it
        self.ok('open', 'bot')
        self.assertEqual([argv[2:] for _, argv in self.inside], [['config', 'unset', 'browser.extraArgs'], ['config', 'unset', 'browser.ssrfPolicy.dangerouslyAllowPrivateNetwork']])
        self.assertFalse(os.path.exists(hosts_cli.dropin('bot')))

    EXEC = ['  sudo nobby exec bot -- /usr/bin/node /opt/oc/openclaw.mjs config unset browser.extraArgs',
            '  sudo nobby exec bot -- /usr/bin/node /opt/oc/openclaw.mjs config unset browser.ssrfPolicy.dangerouslyAllowPrivateNetwork']

    def test_open_stopped_removes_the_limit_of_one_that_is_not_running_runs_none_of_its_commands_and_prints_them(self):
        self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear(); self.calls.clear()
        for state in ('inactive', 'failed'):
            self.active.discard('agent-bot.service'); self.restarted, self.state_after_restart = {'agent-bot.service'}, state
            self.assertIn('sudo nobby network open bot --stopped', self.no('open', 'bot')); self.assertTrue(os.path.exists(hosts_cli.dropin('bot')))
            out = self.ok('open', 'bot', '--stopped')
            self.assertEqual((os.path.exists(hosts_cli.dropin('bot')), os.path.exists(host_proxy.file_of('bot')), self.inside, self.did('restart')), (False, False, [], []), state)
            self.assertIn('is not limited any more', out); self.assertIn('It is not running', out)
            self.assertIn("OpenClaw's own settings still name the egress proxy", out)
            self.assertEqual([l for l in out.splitlines() if l.startswith('  sudo nobby exec')], self.EXEC)
            self.restarted, self.state_after_restart = set(), None; self.active.add('agent-bot.service')
            self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear(); self.calls.clear()

    def test_no_answer_from_systemd_and_any_other_state_are_refused_with_and_without_stopped_and_nothing_is_removed(self):
        self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear()
        for fault in ('no answer', 'activating'):
            if fault == 'no answer': self.says_nothing_of.add('ActiveState')
            else: self.says_nothing_of.clear(); self.active.discard('agent-bot.service'); self.under_way.add('agent-bot.service')
            for more in ((), ('--stopped',)):
                said = self.no('open', 'bot', *more)
                self.assertIn('did not report whether agent-bot.service is running' if fault == 'no answer' else 'reports agent-bot.service as activating', said)
                self.assertEqual((os.path.exists(hosts_cli.dropin('bot')), os.path.exists(host_proxy.file_of('bot')), self.inside), (True, True, []), (fault, more))

    def test_stopped_changes_nothing_for_one_that_is_running_and_an_agent_with_no_settings_of_its_own_needs_no_option(self):
        self.ok('limit', 'bot', '--kind', 'openclaw'); self.inside.clear()
        out = self.ok('open', 'bot', '--stopped')
        self.assertEqual(len(self.inside), 2); self.assertNotIn('sudo nobby exec', out); self.assertIn('It was restarted.', out)
        self.ok('limit', 'other'); self.assertNotIn('sudo nobby exec', self.ok('open', 'other'))             # not running, and of no kind

if __name__ == '__main__': unittest.main()
