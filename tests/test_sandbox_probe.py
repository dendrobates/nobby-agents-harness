#!/usr/bin/env python3
"""Tests of libexec/sandbox-probe: the lines docs/confinement-baseline.md adds.

The probe is run as it is, outside any sandbox, against folders made for the test. So these
prove what the probe prints. They prove nothing about the sandbox. Nothing leaves this machine.
Run: python3 tests/test_sandbox_probe.py
"""
import glob, os, re, stat, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..'))
PROBE = os.path.join(REPO, 'libexec', 'sandbox-probe')
ROOT = os.geteuid() == 0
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
        """So the temporary folder can be removed after a test took write access away."""
        for d, _, files in os.walk(self.tmp.name):
            os.chmod(d, 0o700)
            for f in files:
                os.chmod(os.path.join(d, f), 0o600)

    def probe(self, **more):
        env = {k: v for k, v in os.environ.items() if k not in ('CLAUDE_CONFIG_DIR', 'NOBBY_AGENTS_STATE', 'NOBBY_AGENTS_ETC', 'CREDENTIALS_DIRECTORY')}
        env.update({'HOME': self.home, 'NOBBY_AGENTS_CODE': self.code, 'PYTHONPATH': REPO,
                    'XDG_RUNTIME_DIR': self.make('runtime')}, **more)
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

if __name__ == '__main__':
    unittest.main()
