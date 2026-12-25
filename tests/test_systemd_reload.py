# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby_harness/systemd_reload.py: systemctl daemon-reload after a command changed a unit. systemctl is a script
in a temporary directory; systemd is not asked. The commands that use it are tested in test_unit_file.py and
test_approve_cli.py (nobby approvals), test_telemetry_cli.py (nobby telemetry) and test_agent_cli.py (nobby remove)."""
import os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import systemd_reload as sr


class Reload(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory(); self.addCleanup(self.top.cleanup)
        self.program, self.ran = os.path.join(self.top.name, 'systemctl'), os.path.join(self.top.name, 'ran')
        self.addCleanup(setattr, sr, 'SYSTEMCTL', sr.SYSTEMCTL); self.addCleanup(setattr, sr, 'WAIT', sr.WAIT)
        sr.SYSTEMCTL = self.program

    def systemctl(self, body):
        with open(self.program, 'w') as f: f.write(f'#!/bin/sh\necho "$*" >> "{self.ran}"\n{body}\n')
        os.chmod(self.program, 0o755)

    def test_it_runs_systemctl_daemon_reload_and_is_true_only_for_exit_status_0(self):
        for body, want in (('exit 0', True), ('exit 1', False), ('echo "Failed to reload daemon" >&2; exit 1', False), ('kill -9 $$', False)):
            self.systemctl(body); self.assertIs(sr.reload(), want, body)
        with open(self.ran) as f: self.assertEqual(f.read(), 'daemon-reload\n' * 4)

    def test_a_program_that_cannot_be_run_or_does_not_end_is_false_and_nothing_is_raised(self):
        self.assertIs(sr.reload(), False)                         # no such program
        self.systemctl('exec /bin/sleep 30'); sr.WAIT = 0.3
        self.assertIs(sr.reload(), False)

    def test_the_lines_name_the_unit_what_was_not_done_and_the_two_commands(self):
        self.assertEqual(sr.failed('mail'), ['systemctl daemon-reload failed, so systemd has not loaded the change to agent-mail.service. The agent was not restarted.',
                                             'Run:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-mail.service'])


if __name__ == '__main__': unittest.main()
