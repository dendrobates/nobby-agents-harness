#!/usr/bin/env python3
"""Tests of tests/run-all: the command that runs the test files in parallel.

Each test writes test files to a temporary directory and runs tests/run-all on them. No test
runs the test files of this repository.
Run: python3 tests/test_run_all.py
"""
import os, subprocess, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUN_ALL = os.path.join(HERE, 'run-all')

class RunAll(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def put(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w') as f: f.write(text)
        return path

    def run_all(self, *files, jobs='2'):
        env = dict(os.environ); env.pop('JOBS', None)
        if jobs is not None: env['JOBS'] = jobs
        return subprocess.run([RUN_ALL, *files], env=env, capture_output=True, text=True, timeout=120)

    def test_it_is_executable(self):
        self.assertTrue(os.access(RUN_ALL, os.X_OK))

    def test_every_file_passes_is_exit_0_and_one_line_and_no_output_of_a_file(self):
        a = self.put('test_a.py', 'print("output of a")\n'); b = self.put('test_b.py', 'print("output of b")\n')
        r = self.run_all(a, b)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'ok every test file passes\n', ''))

    def test_a_file_that_fails_is_named_with_its_output_and_the_exit_status_is_1(self):
        good = self.put('test_good.py', 'print("output of the file that passes")\n')
        bad = self.put('test_bad.py', 'import sys\nprint("on stdout")\nprint("on stderr", file=sys.stderr)\nsys.exit(3)\n')
        r = self.run_all(good, bad)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.splitlines()[0], f'FAILED {bad}')
        self.assertIn('on stdout', r.stdout); self.assertIn('on stderr', r.stdout)
        self.assertEqual(r.stdout.splitlines()[-1], 'FAILED 1 of 2 test files')
        self.assertNotIn(good, r.stdout); self.assertNotIn('output of the file that passes', r.stdout)
        self.assertNotIn('ok every test file passes', r.stdout)

    def test_the_last_25_lines_of_a_failing_files_output_are_printed(self):
        bad = self.put('test_long.py', 'for i in range(40): print("line", i)\nraise SystemExit(1)\n')
        r = self.run_all(bad)
        self.assertEqual(r.stdout.splitlines(), [f'FAILED {bad}'] + [f'line {i}' for i in range(15, 40)] + ['FAILED 1 of 1 test files'])

    def test_every_failing_file_is_named_in_the_order_of_the_arguments(self):
        slow = self.put('test_slow.py', 'import time\ntime.sleep(0.5)\nraise SystemExit(1)\n')
        fast = self.put('test_fast.py', 'raise SystemExit(1)\n')
        r = self.run_all(slow, fast)
        self.assertEqual(r.stdout.splitlines(), [f'FAILED {slow}', f'FAILED {fast}', 'FAILED 2 of 2 test files'])

    def test_a_file_that_is_not_there_fails(self):
        r = self.run_all(os.path.join(self.tmp.name, 'test_absent.py'))
        self.assertEqual(r.returncode, 1); self.assertIn('FAILED 1 of 1 test files', r.stdout)

    def test_with_no_argument_it_runs_every_test_file_in_its_own_directory_and_no_other_file(self):
        with open(RUN_ALL) as f: copy = self.put('run-all', f.read())
        os.chmod(copy, 0o755)
        self.put('test_one.py', 'open(__file__ + ".ran", "w").close()\n')
        self.put('test_two.py', 'open(__file__ + ".ran", "w").close()\n')
        self.put('helper.py', 'open(__file__ + ".ran", "w").close()\n')
        r = subprocess.run([copy], capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout), (0, 'ok every test file passes\n'))
        self.assertEqual(sorted(n for n in os.listdir(self.tmp.name) if n.endswith('.ran')), ['test_one.py.ran', 'test_two.py.ran'])

    def files_that_record_how_many_run_at_once(self, count):
        """Each file adds a line to a shared file when it starts and when it ends."""
        log = os.path.join(self.tmp.name, 'events')
        text = f'import os, time\nfd = os.open({log!r}, os.O_WRONLY | os.O_APPEND | os.O_CREAT)\nos.write(fd, b"start\\n"); time.sleep(0.4); os.write(fd, b"end\\n")\n'
        return log, [self.put(f'test_{i}.py', text) for i in range(count)]

    def most_at_once(self, log):
        now = most = 0
        with open(log) as f:
            for line in f:
                now += 1 if line == 'start\n' else -1; most = max(most, now)
        return most

    def test_jobs_is_the_most_processes_at_a_time(self):
        log, files = self.files_that_record_how_many_run_at_once(4)
        self.assertEqual(self.run_all(*files, jobs='1').returncode, 0)
        self.assertEqual(self.most_at_once(log), 1)
        os.unlink(log)
        started = time.monotonic(); self.assertEqual(self.run_all(*files, jobs='4').returncode, 0)
        self.assertGreater(self.most_at_once(log), 1, f'4 files of 0.4 s with JOBS=4 took {time.monotonic() - started:.1f} s')

    def test_without_jobs_the_number_of_processors_is_the_most_at_a_time(self):
        n = int(subprocess.run(['nproc'], capture_output=True, text=True, check=True).stdout)
        log, files = self.files_that_record_how_many_run_at_once(n + 2)
        self.assertEqual(self.run_all(*files, jobs=None).returncode, 0)
        self.assertLessEqual(self.most_at_once(log), n)

    def test_jobs_that_is_not_a_positive_integer_is_exit_2_and_no_file_runs(self):
        ran = os.path.join(self.tmp.name, 'ran')
        f = self.put('test_a.py', f'open({ran!r}, "w").close()\n')
        for jobs in ('0', 'many', '-1', '2x'):
            r = self.run_all(f, jobs=jobs)
            self.assertEqual(r.returncode, 2, jobs); self.assertIn('JOBS must be a positive integer', r.stderr)
        self.assertFalse(os.path.exists(ran))

if __name__ == '__main__':
    unittest.main()
