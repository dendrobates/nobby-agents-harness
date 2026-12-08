#!/usr/bin/env python3
"""Tests of libexec/run-agent, which nobby run starts: which settings and sandbox options it takes from a unit and its
drop-ins (docs/design/measured-baseline.md, change 1).

systemctl and systemd-run are mocks here, first on the path. The mock for systemctl
prints a text the test wrote, in the form `systemctl cat` prints a unit and its drop-ins. The
mock for systemd-run writes down the arguments it was given and runs nothing. So these prove
what the command would ask systemd to run. They do not prove that systemd prints a unit's files
in the order it applies them, or that a transient unit accepts every setting: no systemd runs
here. Nothing leaves this machine.
Run: python3 tests/test_run_agent.py
"""
import os, stat, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.abspath(os.path.join(HERE, '..', 'libexec', 'run-agent'))
ROOT = os.geteuid() == 0
SANDBOX = '/usr/libexec/nobby-agents-harness/sandbox'

UNIT = f"""# /etc/systemd/system/agent-mail.service
[Unit]
Description=An agent
After=network-online.target

[Service]
Type=oneshot
User=nobby-agents
WorkingDirectory=/usr/share/nobby-agents/mail
Environment=NOBBY_AGENTS_STATE=/var/lib/nobby-agents
LoadCredential=mail:/etc/nobby-agents/private/mail
MemoryMax=1G
TimeoutStartSec=600
Restart=no
ExecStart={SANDBOX} \\
    --ro /etc/nobby-agents/mail \\
    --rw /var/lib/nobby-agents/mail \\
    -- /usr/bin/python3 triage.py

[Install]
WantedBy=multi-user.target
"""

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.bin = os.path.join(self.tmp.name, 'bin'); os.mkdir(self.bin)
        self.cat = os.path.join(self.tmp.name, 'cat'); self.asked = os.path.join(self.tmp.name, 'asked')
        self.ran = os.path.join(self.tmp.name, 'ran')
        # systemctl: writes down what it was asked, prints the text when there is one, fails when not.
        self.script('systemctl', f'printf "%s\\n" "$@" > "{self.asked}"\n[ -f "{self.cat}" ] || {{ echo "No files found" >&2; exit 1; }}\ncat "{self.cat}"\n')
        # systemd-run: writes down its arguments, one to a line, and runs nothing.
        self.script('systemd-run', f'printf "%s\\n" "$@" > "{self.ran}"\n')

    def script(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, 'w') as f: f.write('#!/bin/sh\n' + body)
        os.chmod(path, 0o755)

    def run_agent(self, *argv, unit=None):
        if unit is not None:
            with open(self.cat, 'w') as f: f.write(unit)
        env = {**os.environ, 'PATH': self.bin + os.pathsep + os.environ['PATH'], 'HOME': '/home/someone'}
        return subprocess.run([RUN, *argv], env=env, capture_output=True, text=True, timeout=30)

    def would_run(self, unit, *command):
        """What systemd-run was given -> (the settings, in order; the words after " -- ")."""
        r = self.run_agent('mail', '--', *(command or ('/bin/true',)), unit=unit)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        cut = words.index('--')
        head, after = words[:cut], words[cut + 1:]
        props = [head[i + 1] for i, w in enumerate(head) if w == '-p']
        self.assertEqual(props.pop(), 'Environment=NOBBY_RUN_SPAN=0')       # another command than the unit's own: no run span is sent for it
        self.assertEqual(after[:4], ['/bin/sh', '-c', 'exec "$@"', 'sh'])
        return props, after[4:]

class TheUnitAlone(Base):
    def test_it_is_executable(self):
        self.assertTrue(os.stat(RUN).st_mode & stat.S_IXUSR)

    def test_it_asks_systemd_for_the_unit_with_its_drop_ins(self):
        self.would_run(UNIT)
        with open(self.asked) as f: asked = f.read().split()
        self.assertEqual(asked, ['--system' if ROOT else '--user', 'cat', '--no-pager', 'agent-mail.service'])

    def test_the_settings_of_service_are_passed_in_order_and_how_it_starts_is_not(self):
        props, _ = self.would_run(UNIT)
        self.assertEqual(props, ['User=nobby-agents', 'WorkingDirectory=/usr/share/nobby-agents/mail',
                                 'Environment=NOBBY_AGENTS_STATE=/var/lib/nobby-agents',
                                 'LoadCredential=mail:/etc/nobby-agents/private/mail', 'MemoryMax=1G'])

    def test_the_sandbox_and_its_options_come_before_the_command_and_the_units_own_command_is_left_out(self):
        _, words = self.would_run(UNIT, '/usr/bin/python3', 'triage.py', '--dry-run')
        self.assertEqual(words, [SANDBOX, '--ro', '/etc/nobby-agents/mail', '--rw', '/var/lib/nobby-agents/mail', '--',
                                 '/usr/bin/python3', 'triage.py', '--dry-run'])

    def test_a_model_service_the_unit_names_to_the_sandbox_is_named_in_a_manual_run_too(self):
        unit = UNIT.replace('    --ro /etc/nobby-agents/mail \\\n', '    --model hosted \\\n    --ro /etc/nobby-agents/mail \\\n')
        self.assertIn('--model hosted', unit)
        _, words = self.would_run(unit, '/bin/true')
        self.assertEqual(words[:3], [SANDBOX, '--model', 'hosted'])

    def test_nothing_from_unit_or_install_is_passed(self):
        props, _ = self.would_run(UNIT)
        for p in props:
            for key in ('Description', 'After', 'WantedBy'): self.assertFalse(p.startswith(key + '='), p)

    def test_a_unit_that_does_not_use_the_sandbox_is_run_without_it(self):
        _, words = self.would_run('[Service]\nUser=nobby-agents\nExecStart=/usr/bin/browser --flag\n')
        self.assertEqual(words, ['/bin/true'])

    def test_the_home_and_runtime_folder_stand_ins_are_filled_in(self):
        props, words = self.would_run(f'[Service]\nEnvironment=A=%h/x\nExecStart={SANDBOX} --ro %t/y -- /bin/true\n')
        home, rt = ('/root', '/run') if ROOT else ('/home/someone', f'/run/user/{os.getuid()}')
        self.assertEqual(props, [f'Environment=A={home}/x']); self.assertEqual(words[:3], [SANDBOX, '--ro', f'{rt}/y'])

    def test_a_comment_does_not_end_the_section_or_count_as_a_setting(self):
        props, _ = self.would_run('[Service]\n# /etc/somewhere is a comment, not a file\n; so is this\n# [Unit]\nUser=nobby-agents\n')
        self.assertEqual(props, ['User=nobby-agents'])

class DropIns(Base):
    def test_a_setting_that_is_only_in_a_drop_in_is_passed(self):
        props, _ = self.would_run(UNIT + '\n# /etc/systemd/system/agent-mail.service.d/more.conf\n[Service]\n'
                                  'LoadCredential=extra:/etc/nobby-agents/private/extra\nIPAddressDeny=127.0.0.2\n')
        self.assertEqual(props[-2:], ['LoadCredential=extra:/etc/nobby-agents/private/extra', 'IPAddressDeny=127.0.0.2'])
        self.assertIn('LoadCredential=mail:/etc/nobby-agents/private/mail', props, 'a list keeps what the unit file gave it')

    def test_a_drop_in_for_every_agent_is_read_like_any_other(self):
        props, _ = self.would_run(UNIT + '\n# /usr/lib/systemd/system/agent-.service.d/10-baseline.conf\n[Service]\nIPAddressDeny=localhost\n')
        self.assertEqual(props[-1], 'IPAddressDeny=localhost')

    def test_a_drop_in_that_replaces_execstart_replaces_the_sandbox_options(self):
        dropin = (f'\n# /etc/systemd/system/agent-mail.service.d/grant.conf\n[Service]\nExecStart=\n'
                  f'ExecStart={SANDBOX} \\\n    --ro /etc/nobby-agents/mail \\\n    --ro-try /run/nobby-agents-harness/services/echo/mail \\\n    -- /usr/bin/python3 triage.py\n')
        _, words = self.would_run(UNIT + dropin)
        self.assertEqual(words, [SANDBOX, '--ro', '/etc/nobby-agents/mail', '--ro-try', '/run/nobby-agents-harness/services/echo/mail', '--', '/bin/true'])

    def test_a_drop_in_that_takes_the_sandbox_away_leaves_none(self):
        _, words = self.would_run(UNIT + '\n[Service]\nExecStart=\nExecStart=/usr/bin/python3 triage.py\n')
        self.assertEqual(words, ['/bin/true'])

    def test_an_empty_assignment_clears_what_came_before_it_and_only_that_setting(self):
        props, _ = self.would_run(UNIT + '\n[Service]\nLoadCredential=\nLoadCredential=other:/etc/nobby-agents/private/other\nEnvironment=\n')
        self.assertEqual(props, ['User=nobby-agents', 'WorkingDirectory=/usr/share/nobby-agents/mail', 'MemoryMax=1G',
                                 'LoadCredential=other:/etc/nobby-agents/private/other'])

    def test_a_setting_given_twice_is_passed_twice_in_order_so_the_later_one_wins(self):
        props, _ = self.would_run(UNIT + '\n[Service]\nMemoryMax=2G\n')
        self.assertEqual([p for p in props if p.startswith('MemoryMax=')], ['MemoryMax=1G', 'MemoryMax=2G'])

    def test_what_a_drop_in_says_outside_service_is_not_passed(self):
        props, _ = self.would_run(UNIT + '\n[Unit]\nAfter=nobby-service@echo.service\n[Service]\nMemoryMax=2G\n[Install]\nAlias=x.service\n')
        self.assertEqual(props[-1], 'MemoryMax=2G')
        for p in props: self.assertFalse(p.startswith(('After=', 'Alias=')), p)

class TheUnitsOwnCommand(Base):
    def own(self, unit):
        r = self.run_agent('mail', unit=unit)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        return words[words.index('--') + 5:]

    def test_with_no_command_given_the_units_own_is_run_in_its_sandbox(self):
        self.assertEqual(self.own(UNIT), [SANDBOX, '--ro', '/etc/nobby-agents/mail', '--rw', '/var/lib/nobby-agents/mail', '--',
                                          '/usr/bin/python3', 'triage.py'])

    def test_a_unit_without_the_sandbox_runs_its_own_command_without_it(self):
        self.assertEqual(self.own('[Service]\nUser=nobby-agents\nExecStart=/usr/bin/python3 triage.py --once\n'),
                         ['/usr/bin/python3', 'triage.py', '--once'])

    def test_the_command_of_a_drop_in_that_replaces_execstart_is_the_one_run(self):
        unit = UNIT + f'\n# /etc/systemd/system/agent-mail.service.d/x.conf\n[Service]\nExecStart=\nExecStart={SANDBOX} --ro /srv/x -- /bin/other now\n'
        self.assertEqual(self.own(unit), [SANDBOX, '--ro', '/srv/x', '--', '/bin/other', 'now'])

    def test_only_the_units_own_command_run_by_root_gets_onsuccess_and_onfailure_for_the_run_span(self):
        def passed():
            with open(self.ran) as f: lines = f.read().splitlines()
            said.append([l for l in lines if l.startswith('Environment=NOBBY_RUN_SPAN=')])
            return [l for l in lines if l.startswith(('OnSuccess=', 'OnFailure=', 'ExecStopPost='))]
        said = []
        self.run_agent('mail', unit=UNIT); own = passed()
        self.run_agent('mail', '--', '/bin/true', unit=UNIT); other = passed()
        self.run_agent('mail', unit=UNIT); again = passed()
        self.assertEqual(other, [])
        # NOBBY_RUN_SPAN is 1 exactly where OnSuccess= and OnFailure= are passed
        self.assertEqual(said, [['Environment=NOBBY_RUN_SPAN=1' if ROOT else 'Environment=NOBBY_RUN_SPAN=0'], ['Environment=NOBBY_RUN_SPAN=0'],
                                ['Environment=NOBBY_RUN_SPAN=1' if ROOT else 'Environment=NOBBY_RUN_SPAN=0']])
        if ROOT:                                                  # an instance name for this run, never the one the agent's unit names (issue #58)
            import re
            ids = [re.fullmatch(r'On(Success|Failure)=nobby-run-span-(success|failure)@agent-mail\.service\.run-([0-9a-f]{16})\.service', p) for p in own + again]
            self.assertTrue(all(ids), own + again)
            self.assertEqual([(m.group(1).lower(), m.group(2)) for m in ids], [('success', 'success'), ('failure', 'failure')] * 2)
            self.assertEqual(ids[0].group(3), ids[1].group(3)); self.assertNotEqual(ids[0].group(3), ids[2].group(3))
        else: self.assertEqual(own, [])
        with open(RUN) as f: text = f.read()
        self.assertIn('props+=(-p "OnSuccess=nobby-run-span-success@$name.run-$run.service" -p "OnFailure=nobby-run-span-failure@$name.run-$run.service")', text)
        self.assertNotIn('@$name.service"', text)
        self.assertNotIn('ExecStopPost', text)                    # no command is started in the transient unit's environment as root (issue #47)

    def test_a_unit_with_no_command_is_exit_2_and_nothing_is_run(self):
        r = self.run_agent('mail', unit='[Service]\nUser=nobby-agents\n')
        self.assertEqual((r.returncode, r.stderr), (2, 'nobby run: agent-mail.service has no command to run\n'))
        self.assertFalse(os.path.exists(self.ran))

class Refused(Base):
    def test_a_unit_that_is_not_there_is_exit_2_and_nothing_is_run(self):
        r = self.run_agent('mail', '--', '/bin/true')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (2, '', 'nobby run: no unit agent-mail.service\n'))
        self.assertFalse(os.path.exists(self.ran))

    def test_wrong_arguments_are_exit_2_with_the_usage_and_nothing_is_asked(self):
        for argv in ((), ('--',), ('',), ('mail', '--'), ('mail', 'x', '/bin/true'), ('mail', 'x')):
            r = self.run_agent(*argv, unit=UNIT)
            self.assertEqual(r.returncode, 2, argv); self.assertIn('nobby run AGENT [-- COMMAND', r.stdout)
            self.assertIn('together with its drop-ins', r.stdout)
        self.assertFalse(os.path.exists(self.ran)); self.assertFalse(os.path.exists(self.asked))

if __name__ == '__main__':
    unittest.main()
