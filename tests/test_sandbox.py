#!/usr/bin/env python3
"""Tests of libexec/sandbox: what an agent can reach under /run, which processes and
namespaces it has (docs/design/confinement-baseline.md), and which roots are hidden whether or not a
unit names them (docs/design/measured-baseline.md).

These run the real sandbox, with bwrap, on this machine, and look from inside with
libexec/sandbox-probe. Where bwrap cannot run, every test is skipped and nothing is proven. A
test that needs something this machine does not have is skipped and prints what was not proven.
Nothing leaves this machine. Run: python3 tests/test_sandbox.py
"""
import os, re, shutil, signal, socket, subprocess, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..'))
SANDBOX = os.path.join(REPO, 'libexec', 'sandbox')
PROBE = os.path.join(REPO, 'libexec', 'sandbox-probe')
NS = os.path.realpath('/etc/resolv.conf')
NS_IN_RUN = NS.startswith('/run/') and os.path.isfile(NS)

def bwrap_runs():
    try:
        return subprocess.run(['/usr/bin/bwrap', '--ro-bind', '/', '/', 'true'], capture_output=True, timeout=30).returncode == 0
    except OSError:
        return False

def writable_under_run():
    """A directory under /run this user may make things in, or None."""
    for d in ('/run', f'/run/user/{os.getuid()}'):
        if os.path.isdir(d) and os.access(d, os.W_OK):
            return d

@unittest.skipUnless(bwrap_runs(), 'bwrap cannot run here: nothing about the sandbox is proven')
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env = {k: v for k, v in os.environ.items() if k not in ('NOBBY_AGENTS_STATE', 'NOBBY_AGENTS_ETC', 'CREDENTIALS_DIRECTORY')}
        self.env.update({'XDG_RUNTIME_DIR': os.path.join(self.tmp.name, 'runtime'), 'PYTHONPATH': REPO})
        os.mkdir(self.env['XDG_RUNTIME_DIR'])

    def sandbox(self, *args):
        """Runs the sandbox with the repository added back, so the probe can be found inside."""
        return subprocess.run([SANDBOX, '--ro', REPO, *args], env=self.env, capture_output=True, text=True, timeout=120)

    def probe(self, *options):
        r = self.sandbox(*options, '--', PROBE)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def under_run(self, *options):
        return [l.split(' ', 2)[2] for l in self.probe(*options) if re.fullmatch(r'[dfls] [-rw]+ /run(/.*)?', l)]

def kept():
    """What is under /run inside with nothing asked for, to the probe's depth: /run itself and
    the directories that lead to the resolver configuration file."""
    paths, p = {'/run'}, os.path.dirname(NS) if NS_IN_RUN else '/run'
    while p != '/run':
        if p.count('/') <= 3:
            paths.add(p)
        p = os.path.dirname(p)
    if NS_IN_RUN and NS.count('/') <= 3:
        paths.add(NS)
    return sorted(paths)

class Run(Base):
    def test_run_is_empty_but_for_what_leads_to_the_name_server_file(self):
        self.assertEqual(self.under_run(), kept())

    def test_run_is_read_only(self):
        self.assertIn('d r /run', self.probe())
        r = self.sandbox('--', '/bin/sh', '-c', 'touch /run/made-by-the-agent')
        self.assertNotEqual(r.returncode, 0); self.assertIn('Read-only', r.stderr)

    def test_the_system_bus_is_not_reachable(self):
        self.assertIn('system-bus not reachable', self.probe())

    def test_a_folder_under_run_that_the_unit_adds_back_is_visible_and_only_that_one(self):
        there = sorted(d for d in os.listdir('/run') if os.path.isdir(f'/run/{d}') and os.access(f'/run/{d}', os.R_OK | os.X_OK))
        there = [d for d in there if f'/run/{d}' not in kept()]
        if not there:
            self.skipTest('no readable directory under /run on this machine: adding one back is not proven')
        one = f'/run/{there[0]}'
        got = self.under_run('--ro', one)
        self.assertIn(one, got)
        self.assertEqual([p for p in got if not (p == one or p.startswith(one + '/'))], kept())

    def test_a_grant_that_names_a_path_that_is_not_there_stops_the_agent_from_starting(self):
        r = self.sandbox('--ro', '/run/no-such-directory-for-this-test', '--', '/bin/echo', 'started')
        self.assertNotEqual(r.returncode, 0); self.assertEqual(r.stdout, '')

    def test_ro_try_adds_nothing_when_the_path_is_not_there_and_the_agent_still_runs(self):
        r = self.sandbox('--ro-try', '/run/no-such-directory-for-this-test', '--', '/bin/echo', 'started')
        self.assertEqual((r.returncode, r.stdout), (0, 'started\n'))
        self.assertEqual(self.under_run('--ro-try', '/run/no-such-directory-for-this-test'), kept())

    def test_ro_try_adds_back_a_path_that_is_there_read_only(self):
        there = sorted(d for d in os.listdir('/run') if os.path.isdir(f'/run/{d}') and os.access(f'/run/{d}', os.R_OK | os.X_OK))
        there = [d for d in there if f'/run/{d}' not in kept()]
        if not there:
            self.skipTest('no readable directory under /run on this machine: --ro-try on a path that exists is not proven')
        one = f'/run/{there[0]}'
        self.assertIn(one, self.under_run('--ro-try', one))
        r = self.sandbox('--ro-try', one, '--', '/bin/sh', '-c', f'touch {one}/made-by-the-agent')
        self.assertNotEqual(r.returncode, 0)

    def test_private_items_kept_under_run_stay_visible(self):
        top = writable_under_run()
        if not top:
            self.skipTest('this user can make nothing under /run: secrets under /run are not proven')
        d = tempfile.mkdtemp(prefix='nobby-test-', dir=top); self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, 'item'), 'w') as f:
            f.write('made-up\n')
        self.env['CREDENTIALS_DIRECTORY'] = d
        self.assertIn('credentials item ', self.probe())
        r = self.sandbox('--', '/bin/cat', os.path.join(d, 'item'))
        self.assertEqual((r.returncode, r.stdout), (0, 'made-up\n'))

class NameServer(Base):
    def setUp(self):
        super().setUp()
        if not NS_IN_RUN:
            self.skipTest('/etc/resolv.conf is not a link to a file under /run on this machine: the resolver configuration file is not proven')

    def test_the_file_reads_the_same_inside(self):
        r = self.sandbox('--', '/bin/cat', '/etc/resolv.conf')
        with open(NS) as f:
            self.assertEqual((r.returncode, r.stdout), (0, f.read()))

    def test_only_the_file_is_added_back_not_the_folder_it_is_in(self):
        r = self.sandbox('--', '/bin/ls', '-A', os.path.dirname(NS))
        self.assertEqual((r.returncode, r.stdout), (0, os.path.basename(NS) + '\n'))

    def test_the_file_cannot_be_written(self):
        r = self.sandbox('--', '/bin/sh', '-c', f'echo x >> {NS}')
        self.assertNotEqual(r.returncode, 0)

def ns(kind):
    return os.readlink(f'/proc/self/ns/{kind}')

class Namespaces(Base):
    def inside(self, kind, *options):
        r = self.sandbox(*options, '--', '/usr/bin/readlink', f'/proc/self/ns/{kind}')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def processes(self, *options):
        (line,) = [l for l in self.probe(*options) if l.startswith('processes ')]
        m = re.fullmatch(r'processes (\d+) pid1 (.+)', line)
        return int(m.group(1)), m.group(2)

    def host_pid1(self):
        with open('/proc/1/comm') as f:
            return f.read().strip()

    def user_systemd(self):
        """Mocks for the user systemd sockets, so --systemd has something to add back."""
        r = self.env['XDG_RUNTIME_DIR']; os.mkdir(os.path.join(r, 'systemd'))
        for name in ('bus', 'systemd/private'):
            open(os.path.join(r, name), 'w').close()

    def test_the_agent_sees_only_the_processes_in_its_own_sandbox(self):
        n, first = self.processes()
        self.assertEqual(first, 'bwrap'); self.assertLessEqual(n, 3)
        self.assertNotEqual(self.inside('pid'), ns('pid'))

    def test_the_agent_cannot_signal_a_process_outside(self):
        r = self.sandbox('--', '/bin/sh', '-c', f'kill -0 {os.getpid()}')
        self.assertNotEqual(r.returncode, 0)

    def test_ipc_and_uts_are_the_agents_own(self):
        for kind in ('ipc', 'uts'):
            self.assertNotEqual(self.inside(kind), ns(kind), kind)

    def test_the_cgroup_namespace_is_the_agents_own(self):
        if self.inside('cgroup') == ns('cgroup'):
            self.skipTest('bwrap could not make a cgroup namespace here: not proven')

    def test_the_network_namespace_is_shared(self):
        self.assertEqual(self.inside('net'), ns('net'))

    def test_host_pids_keeps_the_machines_process_view_and_nothing_else(self):
        n, first = self.processes('--host-pids')
        self.assertEqual(first, self.host_pid1()); self.assertEqual(self.inside('pid', '--host-pids'), ns('pid'))
        self.assertEqual(self.sandbox('--host-pids', '--', '/bin/sh', '-c', f'kill -0 {os.getpid()}').returncode, 0)
        self.assertNotEqual(self.inside('ipc', '--host-pids'), ns('ipc'))
        self.assertEqual(self.under_run('--host-pids'), kept())

    def test_systemd_implies_the_machines_process_view(self):
        self.user_systemd()
        self.assertEqual(self.processes('--systemd')[1], self.host_pid1())
        self.assertEqual(self.inside('pid', '--systemd'), ns('pid'))

class Usage(Base):
    def test_an_unknown_option_is_exit_2(self):
        r = self.sandbox('--nonsense', '--', '/bin/true')
        self.assertEqual((r.returncode, r.stderr), (2, 'sandbox: unknown option --nonsense\n'))

    def test_no_command_is_exit_2(self):
        r = self.sandbox('--')
        self.assertEqual((r.returncode, r.stderr), (2, 'sandbox: no command\n'))

def started_under(pid):
    """The process and everything started under it, as this machine sees them, parents first."""
    children = {}
    for p in os.listdir('/proc'):
        if p.isdigit():
            try:
                with open(f'/proc/{p}/stat') as f: parent = int(f.read().rsplit(')', 1)[1].split()[1])
            except (OSError, ValueError, IndexError): continue
            children.setdefault(parent, []).append(int(p))
    found, todo = [], [pid]
    while todo:
        p = todo.pop(0); found.append(p); todo += children.get(p, [])
    return found

class Stop(Base):
    """docs/daemon-agents.md: what a stop does to an agent that takes a moment to shut
    down. Every process is signalled at once, as systemd does with a unit by default. That is
    imitated here with signals; it is not a run under systemd."""
    def finishes(self, *options):
        """Starts an agent that, told to stop, takes a second and then leaves a file; signals
        every process -> whether the file was left."""
        out = os.path.join(self.tmp.name, 'out'); os.mkdir(out)
        script = f"trap 'sleep 1; echo done > {out}/finished; exit 0' TERM; echo up > {out}/ready; while :; do sleep 0.1; done"
        p = subprocess.Popen([SANDBOX, '--rw', out, *options, '--', '/bin/sh', '-c', script], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pids = [p.pid]
        def end():
            for pid in pids:
                try: os.kill(pid, signal.SIGKILL)
                except OSError: pass
            p.wait()
        self.addCleanup(end)
        for _ in range(100):
            if os.path.exists(os.path.join(out, 'ready')): break
            time.sleep(0.1)
        else: self.fail('the agent did not start')
        pids[:] = started_under(p.pid)
        for pid in pids:
            try: os.kill(pid, signal.SIGTERM)
            except OSError: pass
        for _ in range(50):
            if os.path.exists(os.path.join(out, 'finished')): return True
            time.sleep(0.1)
        return False

    def test_without_the_option_a_stop_kills_the_agent_before_it_has_shut_down(self):
        self.assertFalse(self.finishes())

    def test_with_daemon_the_agent_shuts_down_and_nothing_is_left_running(self):
        self.assertTrue(self.finishes('--daemon'))
        time.sleep(0.3)
        self.assertEqual([l for l in subprocess.run(['pgrep', '-f', os.path.join(self.tmp.name, 'out')], capture_output=True, text=True).stdout.split()], [])

    def test_stays_up_the_name_of_the_option_before_0_8_3_is_still_accepted(self):
        self.assertTrue(self.finishes('--stays-up'))

    def test_long_running_the_name_of_the_option_in_0_8_3_to_0_8_4_1_is_still_accepted(self):
        self.assertTrue(self.finishes('--long-running'))

PACKAGED = ('/var/lib/nobby-agents', '/etc/nobby-agents')
HERE_PACKAGED = [d for d in PACKAGED if os.path.isdir(d)]
NO_PACKAGED = 'neither packaged root is on this machine: that it is hidden is not proven here'

def seen_from_outside(root):
    """Whether this user can see something in the directory, so that its absence inside means something."""
    try: return bool(os.listdir(root))
    except OSError: return False

class HandedToBwrap(unittest.TestCase):
    """What the sandbox asks bwrap for. The script that runs is a copy in which only bwrap's path
    is replaced, by a mock that prints what it was given: the two packaged paths are fixed,
    and no test may write to the real ones. So these prove what the sandbox asks for, not that
    bwrap does it."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        with open(SANDBOX) as f: text = f.read()
        self.assertEqual(text.count('/usr/bin/bwrap'), 1, 'the copy replaces one path')
        stand, self.copy = os.path.join(self.tmp.name, 'bwrap'), os.path.join(self.tmp.name, 'sandbox')
        with open(stand, 'w') as f: f.write('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        with open(self.copy, 'w') as f: f.write(text.replace('/usr/bin/bwrap', stand))
        os.chmod(stand, 0o755); os.chmod(self.copy, 0o755)
        self.env = {k: v for k, v in os.environ.items() if k not in ('NOBBY_AGENTS_STATE', 'NOBBY_AGENTS_ETC', 'CREDENTIALS_DIRECTORY')}
        self.env['XDG_RUNTIME_DIR'] = self.make('runtime')

    def make(self, name):
        d = os.path.join(self.tmp.name, name); os.mkdir(d); return d

    def given(self, *options, **env):
        """-> the words bwrap was given."""
        r = subprocess.run([self.copy, *options, '--', '/bin/true'], env={**self.env, **env}, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return r.stdout.split('\n')

class TiedHandedToBwrap(HandedToBwrap):
    """docs/daemon-agents.md: whether the agent is tied to the sandbox. Stop proves what
    that does, where bwrap runs."""
    def test_without_the_option_bwrap_is_asked_to_kill_the_agent_when_the_sandbox_ends(self):
        self.assertEqual(self.given().count('--die-with-parent'), 1)

    def test_stays_up_leaves_out_that_one_option_and_changes_nothing_else(self):
        tied, free = self.given(), self.given('--daemon')
        self.assertNotIn('--die-with-parent', free)
        self.assertEqual([w for w in tied if w != '--die-with-parent'], free)

class MoreHandedToBwrap(HandedToBwrap):
    def after(self, words, first, *rest):
        i = words.index(first); return tuple(words[i + 1:i + 1 + len(rest)]) == rest

    def test_tmp_asks_for_an_empty_folder_in_memory_at_that_path_in_the_order_given(self):
        home, inner = self.make('home'), self.make('home/inner')
        w = self.given('--tmp', home, '--rw', inner)
        text = '\n'.join(w)
        self.assertIn(f'--tmpfs\n{home}\n--bind\n{inner}\n{inner}\n', text)

    def test_without_groups_the_agent_gets_a_group_namespace_of_its_own(self):
        w = self.given()
        self.assertIn('--unshare-cgroup-try', w)
        self.assertFalse(any(x.startswith('/sys/fs/cgroup') for x in w))

    def test_groups_adds_back_the_units_own_group_folder_and_only_under_a_unit(self):
        import re
        with open('/proc/self/cgroup') as f: path = ''.join(l[3:].strip() for l in f if l.startswith('0::'))
        m = re.match(r'(/.*\.service)(/.*)?$', path)
        w = self.given('--cgroup')
        own = [x for x in w if x.startswith('/sys/fs/cgroup')]
        if m and os.path.isdir('/sys/fs/cgroup' + m.group(1)):
            self.assertEqual(own, ['/sys/fs/cgroup' + m.group(1)] * 2)
            self.assertNotIn('--unshare-cgroup-try', w)
        else:
            self.assertEqual(own, []); self.assertIn('--unshare-cgroup-try', w)

class RootsHandedToBwrap(HandedToBwrap):
    """Which directories the sandbox asks bwrap to hide. RootsInside proves that bwrap hides them,
    where bwrap runs."""
    def asked(self, **env):
        """-> (the directories bwrap is asked to hide, the ones it is asked to make read-only after)."""
        words = self.given(**env)
        return [words[i + 1] for i, w in enumerate(words) if w == '--tmpfs'], [words[i + 1] for i, w in enumerate(words) if w == '--remount-ro']

    @unittest.skipUnless(HERE_PACKAGED, NO_PACKAGED)
    def test_with_neither_variable_set_the_packaged_roots_are_hidden(self):
        hidden, read_only = self.asked()
        for root in HERE_PACKAGED: self.assertIn(root, hidden); self.assertIn(root, read_only)

    def test_a_root_a_variable_names_is_hidden(self):
        state, etc = self.make('state'), self.make('etc')
        hidden, read_only = self.asked(NOBBY_AGENTS_STATE=state, NOBBY_AGENTS_ETC=etc)
        for root in (state, etc): self.assertIn(root, hidden); self.assertIn(root, read_only)

    @unittest.skipUnless(HERE_PACKAGED, NO_PACKAGED)
    def test_naming_another_root_does_not_open_the_packaged_one(self):
        hidden, _ = self.asked(NOBBY_AGENTS_STATE=self.make('state'), NOBBY_AGENTS_ETC=self.make('etc'))
        for root in HERE_PACKAGED: self.assertIn(root, hidden)

    def test_a_folder_named_twice_is_hidden_once(self):
        both = self.make('both')
        hidden, _ = self.asked(NOBBY_AGENTS_STATE=both, NOBBY_AGENTS_ETC=both + '/')
        self.assertEqual(hidden.count(both), 1); self.assertNotIn(both + '/', hidden)

    @unittest.skipUnless(HERE_PACKAGED, NO_PACKAGED)
    def test_a_variable_that_names_the_packaged_root_hides_it_once(self):
        hidden, _ = self.asked(NOBBY_AGENTS_STATE=HERE_PACKAGED[0])
        self.assertEqual(hidden.count(HERE_PACKAGED[0]), 1)

    def test_a_named_root_that_is_not_there_is_not_asked_for(self):
        gone = os.path.join(self.tmp.name, 'gone')
        self.assertNotIn(gone, self.asked(NOBBY_AGENTS_STATE=gone)[0])

class RootsInside(Base):
    """The same, through the real sandbox."""
    def below(self, root, *options):
        return [l.split(' ', 2)[2] for l in self.probe(*options) if l.split(' ', 2)[2:] and l.split(' ', 2)[2].startswith(root + '/') and l[:2] in ('d ', 'f ', 'l ', 's ')]

    def test_a_unit_that_names_neither_root_sees_nothing_in_the_packaged_ones(self):
        roots = [d for d in HERE_PACKAGED if seen_from_outside(d)]
        if not roots: self.skipTest('no packaged root this user can see into is on this machine: that it is empty inside is not proven here')
        for root in roots: self.assertEqual(self.below(root), [], root)

    def test_a_root_a_variable_names_is_empty_inside_but_for_what_is_added_back(self):
        state = os.path.join(self.tmp.name, 'state')
        for agent in ('mine', 'theirs'):
            os.makedirs(os.path.join(state, agent))
            with open(os.path.join(state, agent, 'token'), 'w') as f: f.write('x')
        self.env['NOBBY_AGENTS_STATE'] = state
        self.assertEqual(self.below(state), [])
        self.assertEqual(self.below(state, '--ro', os.path.join(state, 'mine')), [os.path.join(state, 'mine'), os.path.join(state, 'mine', 'token')])

class LocalListeners(Base):
    """docs/design/measured-baseline.md: what the probe reports about the network from inside."""
    def test_a_listener_outside_the_sandbox_is_reachable_from_inside_and_the_probe_says_so(self):
        s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(4); self.addCleanup(s.close); port = s.getsockname()[1]
        a = socket.socket(socket.AF_UNIX); a.bind('\0nobby-sandbox-test-' + str(os.getpid())); a.listen(1); self.addCleanup(a.close)
        out = self.probe()
        self.assertIn(f'listen 127.0.0.1 {port} reachable', out, 'the network namespace is shared: nothing stops this')
        self.assertIn(f'abstract @nobby-sandbox-test-{os.getpid()}', out)

    def test_the_folder_lines_show_only_what_was_added_back(self):
        state = os.path.join(self.tmp.name, 'state'); os.makedirs(os.path.join(state, 'mine')); os.makedirs(os.path.join(state, 'theirs'))
        self.env['NOBBY_AGENTS_STATE'] = state
        out = self.probe('--ro', os.path.join(state, 'mine'))
        self.assertIn('state-directories 1: mine', out)

class TraceParent(Base):
    """TRACEPARENT for an agent's own OpenTelemetry SDK (docs/design/run-span.md)."""
    RUN = '0123456789abcdef0123456789abcdef'
    def traceparent(self, *options, **env):
        for v in ('INVOCATION_ID', 'NOBBY_RUN_SPAN', 'NOBBY_OTEL', 'TRACEPARENT'): self.env.pop(v, None)
        self.env.update(env)
        r = self.sandbox(*options, '--', '/bin/sh', '-c', 'echo "${TRACEPARENT:-none}"')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_it_is_the_invocation_id_and_the_run_spans_id_where_the_harness_sends_a_run_span(self):
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='1'), f'00-{self.RUN}-{self.RUN[:16]}-01')

    def test_it_is_not_set_without_nobby_run_span_without_an_invocation_id_or_with_nobby_otel_off(self):
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN), 'none')
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='0'), 'none')
        self.assertEqual(self.traceparent(NOBBY_RUN_SPAN='1'), 'none')
        self.assertEqual(self.traceparent(INVOCATION_ID='not-an-id', NOBBY_RUN_SPAN='1'), 'none')
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='1', NOBBY_OTEL='off'), 'none')

    def test_it_is_set_with_nobby_otel_harness(self):
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='1', NOBBY_OTEL='harness'), f'00-{self.RUN}-{self.RUN[:16]}-01')

    def test_it_is_not_set_for_a_daemon_agent(self):
        self.assertEqual(self.traceparent('--daemon', INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='1'), 'none')

    def test_one_that_is_already_set_is_kept(self):
        mine = '00-' + 'a' * 32 + '-' + 'b' * 16 + '-01'
        self.assertEqual(self.traceparent(INVOCATION_ID=self.RUN, NOBBY_RUN_SPAN='1', TRACEPARENT=mine), mine)

if __name__ == '__main__':
    unittest.main()
