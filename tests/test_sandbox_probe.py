#!/usr/bin/env python3
"""Tests of libexec/sandbox-probe: the lines docs/design/confinement-baseline.md and
docs/design/measured-baseline.md add.

The probe is run as it is, outside any sandbox, against directories made for the test. So these
prove what the probe prints. They prove nothing about the sandbox. The listeners the probe
connects to are ones a test opened on a loopback address, and what the kernel lists is a file
the test wrote; one test reads the kernel's own list, and then the probe connects to whatever
listens on this machine. Each listener accepts every connection made to it: tests/test_sandbox.py,
run at the same time, runs the probe on the kernel's own list, and that probe connects to these
listeners too. A table that cannot be read is a directory put where the file would be.
No "no-answer" result is produced here: nothing offline drops a connection without answering.
Nothing leaves this machine.
Run: python3 tests/test_sandbox_probe.py
"""
import glob, os, re, socket, stat, subprocess, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..'))
PROBE = os.path.join(REPO, 'libexec', 'sandbox-probe')
ROOT = os.geteuid() == 0
TABLES = ('tcp', 'tcp6', 'unix', 'fib_trie', 'if_inet6')      # what the probe reads under /proc/net
AS_ROOT = 'run as root: root can write everywhere, so read-only is not proven here'

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.unlock)
        self.home = self.make('home'); self.code = self.make('code')

    def make(self, *p):
        d = os.path.join(self.tmp.name, *p); os.makedirs(d, exist_ok=True); return d

    def put(self, folder, name, text=''):
        with open(os.path.join(folder, name), 'w') as f:
            f.write(text)
        return os.path.join(folder, name)

    def unlock(self):
        """So the temporary directory can be removed after a test took write access away."""
        for d, _, files in os.walk(self.tmp.name):
            os.chmod(d, 0o700)
            for f in files:
                os.chmod(os.path.join(d, f), 0o600)

    def probe(self, **more):
        env = {k: v for k, v in os.environ.items() if k not in ('CLAUDE_CONFIG_DIR', 'NOBBY_AGENTS_STATE', 'NOBBY_AGENTS_ETC', 'CREDENTIALS_DIRECTORY')}
        # A directory of empty tables replaces /proc/net, so no test but the one that says so
        # connects to what happens to listen on this machine. Empty and read is "none"; a table
        # that is not there is "not-measured", so every table is made unless a test removed it.
        net = os.path.join(self.tmp.name, 'net')
        if not os.path.isdir(net):
            os.mkdir(net)
            for table in TABLES: self.put(net, table)
        env.update({'HOME': self.home, 'NOBBY_AGENTS_CODE': self.code, 'PYTHONPATH': REPO, 'NOBBY_PROBE_NET': net,
                    'NOBBY_AGENTS_STATE': self.make('state'), 'NOBBY_HARNESS_APPROVALS': self.make('approvals'),
                    'XDG_RUNTIME_DIR': self.make('runtime')}, **more)
        env = {k: v for k, v in env.items() if v is not None}
        r = subprocess.run([PROBE], env=env, cwd=self.tmp.name, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def lines(self, word, **more):
        return [l for l in self.probe(**more) if l.startswith(word + ' ')]

class Kept(Base):
    def test_it_is_executable(self):
        self.assertTrue(os.access(PROBE, os.X_OK))

    def test_the_lines_it_printed_before_are_still_printed(self):
        out = self.probe()
        for start in ('user ', 'label', 'credentials', 'tmp ', 'var-tmp '):
            self.assertEqual(len([l for l in out if l.startswith(start)]), 1, start)
        self.assertEqual(len([l for l in out if l in ('system read-only', 'SYSTEM WRITABLE')]), 1)

class Run(Base):
    def test_run_and_what_is_in_it_are_listed_with_type_and_access(self):
        out = self.probe()
        self.assertEqual(len([l for l in out if re.fullmatch(r'd [-rw]+ /run', l)]), 1)
        for name in os.listdir('/run')[:5]:
            self.assertEqual(len([l for l in out if re.fullmatch(r'[dfls] [-rw]+ /run/' + re.escape(name), l)]), 1, name)

    def test_run_is_listed_to_depth_2_and_no_deeper(self):
        self.assertEqual([l for l in self.probe() if re.fullmatch(r'[dfls] [-rw]+ /run(/[^/]+){3,}', l)], [])

    def test_the_system_bus_line_says_what_is_true_on_this_machine(self):
        b = '/run/dbus/system_bus_socket'
        there = os.path.exists(b) and stat.S_ISSOCK(os.stat(b).st_mode) and os.access(b, os.W_OK)
        self.assertEqual([l for l in self.probe() if l.startswith('system-bus')],
                         ['system-bus reachable' if there else 'system-bus not reachable'])

class Processes(Base):
    def test_the_count_and_the_name_of_process_1(self):
        (line,) = self.lines('processes')
        m = re.fullmatch(r'processes (\d+) pid1 (.+)', line)
        self.assertTrue(m, line); self.assertGreaterEqual(int(m.group(1)), 1)
        with open('/proc/1/comm') as f:
            self.assertEqual(m.group(2), f.read().strip())

class SignIn(Base):
    def test_this_users_sign_in_is_reported_with_its_access_and_that_it_is_not_under_home(self):
        os.mkdir(os.path.join(self.home, '.claude')); self.put(self.home, '.claude.json', '{}')
        mine = [l for l in self.lines('signin') if self.home in l]
        self.assertEqual(mine, [f'signin {self.home}/.claude rw not-home', f'signin {self.home}/.claude.json rw not-home'])

    @unittest.skipIf(ROOT, AS_ROOT)
    def test_a_sign_in_that_can_only_be_read_says_r(self):
        d = os.path.join(self.home, '.claude'); os.mkdir(d); os.chmod(d, 0o500)
        self.assertIn(f'signin {d} r not-home', self.lines('signin'))

    def test_the_folder_claude_config_dir_names_is_reported(self):
        d = self.make('elsewhere')
        self.assertIn(f'signin {d} rw not-home', self.lines('signin', CLAUDE_CONFIG_DIR=d))

    def test_with_no_sign_in_in_this_users_home_none_of_its_paths_is_reported(self):
        out = self.lines('signin')
        self.assertEqual([l for l in out if self.home in l], [])
        if not [p for p in glob.glob('/home/*/.claude') + glob.glob('/home/*/.claude.json') if os.access(p, os.R_OK)]:
            self.assertEqual(out, ['signin none'])

class Code(Base):
    def code_line(self, **more):
        return [l for l in self.probe(**more) if l.endswith(' ' + self.code)]

    def test_a_code_root_that_can_be_written_is_said_loudly(self):
        self.assertEqual(self.code_line(), [f'CODE WRITABLE {self.code}'])

    def test_a_code_root_that_is_not_there(self):
        os.rmdir(self.code)
        self.assertEqual(self.code_line(), [f'code absent {self.code}'])

    @unittest.skipIf(ROOT, AS_ROOT)
    def test_a_code_root_nothing_in_which_can_be_written_is_read_only(self):
        sub = os.path.join(self.code, 'agent'); os.mkdir(sub); f = self.put(sub, 'run.py')
        os.chmod(f, 0o400); os.chmod(sub, 0o500); os.chmod(self.code, 0o500)
        self.assertEqual(self.code_line(), [f'code read-only {self.code}'])

    @unittest.skipIf(ROOT, AS_ROOT)
    def test_one_writable_file_deep_inside_makes_the_code_root_writable(self):
        sub = os.path.join(self.code, 'agent'); os.mkdir(sub); self.put(sub, 'run.py')
        os.chmod(sub, 0o500); os.chmod(self.code, 0o500)
        self.assertEqual(self.code_line(), [f'CODE WRITABLE {self.code}'])

    def test_the_harness_library_is_reported_from_where_it_is_imported(self):
        lib = os.path.join(REPO, 'nobby_harness')
        self.assertEqual(len([l for l in self.probe() if re.fullmatch(r'(code read-only|CODE WRITABLE) ' + re.escape(lib), l)]), 1)

    def test_a_file_in_the_current_folder_cannot_stand_in_for_the_library(self):
        self.put(self.tmp.name, 'nobby_harness.py', 'raise SystemExit("the wrong module was imported")\n')
        lib = os.path.join(REPO, 'nobby_harness')
        self.assertEqual(len([l for l in self.probe() if re.fullmatch(r'(code read-only|CODE WRITABLE) ' + re.escape(lib), l)]), 1)

def kernel_line(address, port, state='0A', six=False):
    """One line as /proc/net/tcp or tcp6 prints a socket: its address, port and state."""
    if six:
        b = socket.inet_pton(socket.AF_INET6, address); h = b''.join(b[i:i + 4][::-1] for i in range(0, 16, 4)).hex().upper()
        return f'   0: {h}:{port:04X} 00000000000000000000000000000000:0000 {state} 00000000:00000000 00:00000000 00000000     0        0 1 1 0000000000000000 100 0 0 10 0'
    h = socket.inet_aton(address)[::-1].hex().upper()
    return f'   0: {h}:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000     0        0 1 1 0000000000000000 100 0 0 10 0'

def ipv6_here():
    try:
        s = socket.socket(socket.AF_INET6); s.bind(('::1', 0)); s.close(); return True
    except OSError: return False

class Net(Base):
    """What the tests below share: tables a test writes, and listeners it opens."""
    HEAD = '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode'

    def setUp(self):
        super().setUp(); self.net = self.make('net')
        for table in TABLES: self.put(self.net, table)

    def unreadable(self, table):
        """A directory where the table would be: opening it fails, whoever runs the test."""
        os.unlink(os.path.join(self.net, table)); os.mkdir(os.path.join(self.net, table))

    def listener(self, address='127.0.0.1', family=socket.AF_INET, got=None):
        """A listener that accepts every connection and closes it. One that never calls accept()
        holds 5 connections in its accept queue (listen(4)); the kernel then drops each SYN, and
        the probe reports no-answer after its 1 s. A probe that another test file runs on the
        kernel's own list connects to this listener too, so the queue fills when test files run
        at the same time. With got, what each connection sent before it closed is appended."""
        s = socket.socket(family); s.bind((address, 0)); s.listen(4)
        def accept():
            while True:
                try: conn, _ = s.accept()
                except OSError: return                 # the listener was closed
                try:
                    if got is not None: conn.settimeout(30); got.append(conn.recv(100))
                except OSError: pass
                finally: conn.close()
        t = threading.Thread(target=accept, daemon=True); t.start()
        def close():
            try: s.shutdown(socket.SHUT_RDWR)          # ends the accept() the thread is blocked in
            except OSError: pass
            s.close(); t.join(30)
        self.addCleanup(close)
        return s, s.getsockname()[1]

    def closed_port(self):
        s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close(); return port

    def listed(self, *lines, name='tcp'):
        self.put(self.net, name, '\n'.join((self.HEAD,) + lines) + '\n')

    def own(self, *addresses):
        self.put(self.net, 'fib_trie', 'Local:\n' + ''.join(f'           |-- {a}\n              /32 host LOCAL\n' for a in addresses)
                 + '           |-- 127.0.0.0\n              /8 host LOCAL\n           |-- 127.255.255.255\n              /32 link BROADCAST\n')

class Listeners(Net):
    def test_with_nothing_listed_it_says_none(self):
        self.assertEqual(self.lines('listen'), ['listen none']); self.assertEqual(self.lines('abstract'), ['abstract none'])

    def test_a_listener_on_a_loopback_address_is_reachable(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port))
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    def test_a_listed_port_nothing_answers_on_is_refused(self):
        port = self.closed_port(); self.listed(kernel_line('127.0.0.1', port))
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} refused'])

    def test_a_socket_that_is_not_listening_is_not_reported(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port, state='01'))
        self.assertEqual(self.lines('listen'), ['listen none'])

    def test_every_listener_is_reported_in_order(self):
        (_, a), (_, b), c = self.listener(), self.listener('127.0.0.2'), self.closed_port()
        self.listed(kernel_line('127.0.0.2', b), kernel_line('127.0.0.1', c), kernel_line('127.0.0.1', a))
        self.assertEqual(self.lines('listen'), sorted([f'listen 127.0.0.1 {a} reachable', f'listen 127.0.0.1 {c} refused'], key=lambda l: int(l.split()[2]))
                         + [f'listen 127.0.0.2 {b} reachable'])

    def test_a_listener_on_the_wildcard_address_is_tried_on_each_of_the_machines_own_addresses(self):
        _, port = self.listener('0.0.0.0'); self.listed(kernel_line('0.0.0.0', port)); self.own('127.0.0.1', '127.0.0.2')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable', f'listen 127.0.0.2 {port} reachable'])

    def test_each_address_gets_its_own_answer(self):
        """The kernel table lists the wildcard address; what listens is one address."""
        _, port = self.listener('127.0.0.2'); self.listed(kernel_line('0.0.0.0', port)); self.own('127.0.0.1', '127.0.0.2')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} refused', f'listen 127.0.0.2 {port} reachable'])

    def test_with_no_list_of_the_machines_addresses_the_wildcard_is_tried_on_loopback(self):
        _, port = self.listener('0.0.0.0'); self.listed(kernel_line('0.0.0.0', port))
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    @unittest.skipUnless(ipv6_here(), 'no IPv6 on this machine: IPv6 listeners are not proven here')
    def test_an_ipv6_listener_is_reported_with_its_address(self):
        _, port = self.listener('::1', socket.AF_INET6); self.listed(kernel_line('::1', port, six=True), name='tcp6')
        self.assertEqual(self.lines('listen'), [f'listen ::1 {port} reachable'])

    def test_an_ipv4_address_listed_in_ipv6_form_is_tried_as_ipv4(self):
        _, port = self.listener(); self.listed(kernel_line('::ffff:127.0.0.1', port, six=True), name='tcp6')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    def test_the_probe_sends_nothing_to_a_listener(self):
        got = []; _, port = self.listener(got=got); self.listed(kernel_line('127.0.0.1', port))
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])
        end = time.monotonic() + 30
        while not got and time.monotonic() < end: time.sleep(0.01)
        # Run alone, got is [b'']. A probe another test file runs may have connected as well.
        self.assertEqual(set(got), {b''}, 'each connection was opened and closed with nothing in it')

    def test_lines_it_cannot_read_are_passed_over(self):
        _, port = self.listener(); self.listed('nonsense', '   1: XYZ:12 0:0 0A', kernel_line('127.0.0.1', port), '')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    def test_abstract_sockets_are_listed_by_name_and_sockets_with_a_path_are_not(self):
        self.put(self.net, 'unix', 'Num       RefCount Protocol Flags    Type St Inode Path\n'
                 '0000000000000000: 00000002 00000000 00010000 0001 01 100 @zebra\n'
                 '0000000000000000: 00000002 00000000 00010000 0001 01 101 /run/some/socket\n'
                 '0000000000000000: 00000002 00000000 00010000 0001 01 102 @alpha with a space\n'
                 '0000000000000000: 00000003 00000000 00000000 0001 03 103\n'
                 '0000000000000000: 00000002 00000000 00010000 0001 01 104 @zebra\n')
        self.assertEqual(self.lines('abstract'), ['abstract @alpha with a space', 'abstract @zebra'])

    def test_with_nothing_standing_in_it_reads_what_the_kernel_lists(self):
        """The one test in which the probe connects to whatever listens on this machine."""
        _, port = self.listener()
        a = socket.socket(socket.AF_UNIX); a.bind('\0nobby-probe-test-' + str(os.getpid())); a.listen(1); self.addCleanup(a.close)
        out = self.probe(NOBBY_PROBE_NET=None)
        self.assertIn(f'listen 127.0.0.1 {port} reachable', out); self.assertIn(f'abstract @nobby-probe-test-{os.getpid()}', out)
        self.assertEqual([l for l in out if 'SUBSTITUTED' in l], [], 'a run that reads the kernel does not say its data is substituted')

class NotMeasured(Net):
    """A table that could not be read is not an empty table: what it holds is not known."""
    def test_tables_that_were_read_and_are_empty_are_none(self):
        self.listed(); self.put(self.net, 'unix', 'Num       RefCount Protocol Flags    Type St Inode Path\n')
        self.assertEqual(self.lines('listen'), ['listen none']); self.assertEqual(self.lines('abstract'), ['abstract none'])

    def test_a_tcp_table_that_cannot_be_read_is_not_measured_and_none_is_not_said(self):
        self.unreadable('tcp')
        self.assertEqual(self.lines('listen'), ['listen not-measured tcp']); self.assertEqual(self.lines('abstract'), ['abstract none'])

    def test_what_one_table_holds_is_still_reported_when_the_other_cannot_be_read(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port)); self.unreadable('tcp6')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable', 'listen not-measured tcp6'])
        self.unreadable('tcp'); os.rmdir(os.path.join(self.net, 'tcp6'))
        self.listed(kernel_line('::ffff:127.0.0.1', port, six=True), name='tcp6')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable', 'listen not-measured tcp'])

    def test_neither_tcp_table_can_be_read(self):
        self.unreadable('tcp'); self.unreadable('tcp6')
        self.assertEqual(self.lines('listen'), ['listen not-measured tcp', 'listen not-measured tcp6'])

    def test_the_abstract_table_fails_on_its_own(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port)); self.unreadable('unix')
        self.assertEqual(self.lines('abstract'), ['abstract not-measured'])
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    def test_abstract_sockets_are_still_listed_when_a_tcp_table_cannot_be_read(self):
        self.put(self.net, 'unix', '0000000000000000: 00000002 00000000 00010000 0001 01 100 @zebra\n'); self.unreadable('tcp')
        self.assertEqual(self.lines('abstract'), ['abstract @zebra']); self.assertEqual(self.lines('listen'), ['listen not-measured tcp'])

    def test_a_wildcard_listener_with_no_list_of_the_machines_addresses_is_tried_on_loopback_and_the_gap_is_said(self):
        _, port = self.listener('0.0.0.0'); self.listed(kernel_line('0.0.0.0', port)); self.unreadable('fib_trie')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable', 'listen not-measured fib_trie'])

    def test_the_list_of_addresses_is_not_missed_when_no_listener_needs_it(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port)); self.unreadable('fib_trie'); self.unreadable('if_inet6')
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable'])

    def test_an_ipv6_wildcard_listener_with_no_list_of_ipv6_addresses(self):
        self.listed(kernel_line('::', self.closed_port(), six=True), name='tcp6'); self.unreadable('if_inet6')
        self.assertIn('listen not-measured if_inet6', self.lines('listen')); self.assertNotIn('listen none', self.lines('listen'))

    def test_a_table_that_is_not_there_is_not_measured(self):
        os.unlink(os.path.join(self.net, 'tcp')); os.unlink(os.path.join(self.net, 'unix'))
        self.assertEqual(self.lines('listen'), ['listen not-measured tcp']); self.assertEqual(self.lines('abstract'), ['abstract not-measured'])

    @unittest.skipUnless(ipv6_here(), 'no IPv6 on this machine: that a missing IPv6 table is not measured where IPv6 exists is not proven here')
    def test_where_the_kernel_has_ipv6_a_missing_ipv6_table_is_not_measured(self):
        os.unlink(os.path.join(self.net, 'tcp6'))
        self.assertEqual(self.lines('listen'), ['listen not-measured tcp6'])

    @unittest.skipIf(ipv6_here(), 'this machine has IPv6: that a kernel without it is known to have no IPv6 listener is not proven here')
    def test_where_the_kernel_has_no_ipv6_a_missing_ipv6_table_means_none(self):
        os.unlink(os.path.join(self.net, 'tcp6')); os.unlink(os.path.join(self.net, 'if_inet6'))
        self.assertEqual(self.lines('listen'), ['listen none'])

class Substituted(Net):
    """A run on data a test supplied must never be mistaken for a measurement of the kernel."""
    def test_a_run_on_substituted_data_says_so_once_before_what_it_reports_and_names_the_folder(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port))
        out = self.probe(); said = [l for l in out if l.startswith('NETWORK DATA SUBSTITUTED')]
        self.assertEqual(said, [f'NETWORK DATA SUBSTITUTED: the listen and abstract lines are read from {self.net}, not from the kernel'])
        self.assertLess(out.index(said[0]), out.index(f'listen 127.0.0.1 {port} reachable'))

    def test_the_lines_it_printed_before_are_the_same_words(self):
        _, port = self.listener(); self.listed(kernel_line('127.0.0.1', port))
        self.assertEqual(self.lines('listen'), [f'listen 127.0.0.1 {port} reachable']); self.assertEqual(self.lines('abstract'), ['abstract none'])

class Roots(Base):
    """docs/design/measured-baseline.md: the probe walks the roots the sandbox hides."""
    def paths(self, **more):
        return [l.split(' ', 2)[2] for l in self.probe(**more) if l[:2] in ('d ', 'f ', 'l ', 's ')]

    def test_a_root_a_variable_names_is_walked(self):
        etc = self.make('etc'); self.put(etc, 'settings.conf')
        out = self.paths(NOBBY_AGENTS_ETC=etc)
        self.assertIn(etc, out); self.assertIn(os.path.join(etc, 'settings.conf'), out)

    def test_a_folder_named_twice_is_walked_once(self):
        both = self.make('both')
        self.assertEqual(self.paths(NOBBY_AGENTS_STATE=both, NOBBY_AGENTS_ETC=both + '/').count(both), 1)

    def test_the_packaged_roots_are_walked_whether_or_not_a_variable_names_them(self):
        here = [d for d in ('/var/lib/nobby-agents', '/etc/nobby-agents') if os.path.isdir(d)]
        if not here: self.skipTest('neither packaged root is on this machine: that the probe walks it is not proven here')
        for more in ({'NOBBY_AGENTS_STATE': None}, {}):
            out = self.paths(**more)
            for root in here: self.assertEqual(out.count(root), 1, root)

class Folders(Base):
    def test_the_folders_under_the_state_root_are_counted_and_named_in_order(self):
        state = self.make('state')
        for name in ('mail', 'harness', 'watcher'): os.mkdir(os.path.join(state, name))
        self.put(state, 'a-file')
        self.assertEqual(self.lines('state-directories'), ['state-directories 3: harness mail watcher'])

    def test_an_empty_state_root_and_one_that_is_not_there(self):
        self.assertEqual(self.lines('state-directories'), ['state-directories 0'])
        self.assertEqual(self.lines('state-directories', NOBBY_AGENTS_STATE=os.path.join(self.tmp.name, 'absent')), ['state-directories 0'])

    @unittest.skipIf(ROOT, 'run as root: root can read every directory, so an unreadable one is not proven here')
    def test_a_folder_that_cannot_be_read_is_not_counted(self):
        state = self.make('state')
        for name in ('mine', 'theirs'): os.mkdir(os.path.join(state, name))
        os.chmod(os.path.join(state, 'theirs'), 0)
        self.assertEqual(self.lines('state-directories'), ['state-directories 1: mine'])

    def test_each_agents_requests_folder_that_can_be_read_is_counted(self):
        for agent in ('mail', 'watcher'): self.make('approvals', agent, 'requests'); self.make('approvals', agent, 'decisions')
        self.make('approvals', 'no-requests-directory')
        self.assertEqual(self.lines('approval-requests'), ['approval-requests 2'])

    def test_no_approvals_root_is_none(self):
        self.assertEqual(self.lines('approval-requests', NOBBY_HARNESS_APPROVALS=os.path.join(self.tmp.name, 'absent')), ['approval-requests 0'])

    @unittest.skipIf(ROOT, 'run as root: root can read every directory, so an unreadable one is not proven here')
    def test_a_requests_folder_that_cannot_be_read_is_not_counted(self):
        self.make('approvals', 'mine', 'requests'); os.chmod(self.make('approvals', 'theirs', 'requests'), 0)
        self.assertEqual(self.lines('approval-requests'), ['approval-requests 1'])

if __name__ == '__main__':
    unittest.main()
