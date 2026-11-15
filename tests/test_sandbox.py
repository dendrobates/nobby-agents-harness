#!/usr/bin/env python3
"""Tests of libexec/sandbox: what an agent can reach under /run (docs/confinement-baseline.md).

These run the real sandbox, with bwrap, on this machine, and look from inside with
libexec/sandbox-probe. Where bwrap cannot run, every test is skipped and nothing is proven. A
test that needs something this machine does not have is skipped and says what was not proven.
Nothing leaves this machine. Run: python3 tests/test_sandbox.py
"""
import os, re, shutil, subprocess, tempfile, unittest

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
    """A folder under /run this user may make things in, or None."""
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
    the folders that lead to the name server file."""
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
            self.skipTest('no readable folder under /run on this machine: adding one back is not proven')
        one = f'/run/{there[0]}'
        got = self.under_run('--ro', one)
        self.assertIn(one, got)
        self.assertEqual([p for p in got if not (p == one or p.startswith(one + '/'))], kept())

    def test_private_items_kept_under_run_stay_visible(self):
        top = writable_under_run()
        if not top:
            self.skipTest('this user can make nothing under /run: private items under /run are not proven')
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
            self.skipTest('/etc/resolv.conf is not a link to a file under /run on this machine: the name server file is not proven')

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

class Usage(Base):
    def test_an_unknown_option_is_exit_2(self):
        r = self.sandbox('--nonsense', '--', '/bin/true')
        self.assertEqual((r.returncode, r.stderr), (2, 'sandbox: unknown option --nonsense\n'))

    def test_no_command_is_exit_2(self):
        r = self.sandbox('--')
        self.assertEqual((r.returncode, r.stderr), (2, 'sandbox: no command\n'))

if __name__ == '__main__':
    unittest.main()
