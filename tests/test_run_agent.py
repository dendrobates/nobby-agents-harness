#!/usr/bin/env python3
"""Tests of libexec/run-agent, which nobby run starts: which settings and sandbox options it takes from a unit and its
drop-ins (docs/design/measured-baseline.md, change 1).

systemctl and systemd-run are mocks here, first on the path. The mock for systemctl
prints a text the test wrote, in the form `systemctl cat` prints a unit and its drop-ins. The
mock for systemd-run writes down the arguments it was given and runs nothing. So these prove
what the command would ask systemd to run. For a mount that does not start, the mock fails the
call without --pipe with a line in the form systemd-run has; that systemd-run fails that call, and
exits 0 from the call with --pipe, is not proven here. They do not prove that systemd prints a unit's files
in the order it applies them, or that a transient unit accepts every setting: no systemd runs
here. Nothing leaves this machine.
Run: python3 tests/test_run_agent.py
"""
import os, stat, subprocess, sys, tempfile, unittest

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
        # Issue 157: the last setting of every transient unit, so that its end does not remove the runtime directory of a running agent.
        self.assertEqual(props[-1], 'RuntimeDirectoryPreserve=yes'); props = props[:-1]
        # another command than the unit's own: no run span is sent for it, and the shell sets NOBBY_RUN_SPAN to 0
        self.assertEqual(after[:4], ['/bin/sh', '-c', 'export NOBBY_RUN_SPAN="$0"; exec "$@"', '0'])
        return props, after[4:]

class MaxSeconds(Base):
    """run-agent --max-seconds N AGENT -- COMMAND: the bound systemd enforces on the transient unit of a command the
    harness runs for its own purpose (nobby_harness/own_command.py)."""
    def props(self, *argv, unit=UNIT):
        r = self.run_agent(*argv, unit=unit)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        head = words[:words.index('--')]
        return [head[i + 1] for i, w in enumerate(head) if w == '-p'], words[words.index('--') + 1:]

    def test_the_two_settings_follow_the_units_own_and_the_command_is_as_without_the_option(self):
        without, command = self.props('mail', '--', '/bin/echo', 'hi')
        self.assertFalse([p for p in without if p.startswith(('RuntimeMaxSec=', 'TimeoutStopSec='))])
        for n in ('1', '300', '86400'):
            with_it, same = self.props('--max-seconds', n, 'mail', '--', '/bin/echo', 'hi')
            self.assertEqual(with_it, without[:-1] + [f'RuntimeMaxSec={n}', 'TimeoutStopSec=10', 'RuntimeDirectoryPreserve=yes'])
            self.assertEqual(same, command)

    def test_it_replaces_a_runtime_limit_of_the_unit_because_it_comes_after(self):
        got, _ = self.props('--max-seconds', '300', 'mail', '--', '/bin/true', unit=UNIT.replace('[Service]\n', '[Service]\nRuntimeMaxSec=7200\n', 1))
        self.assertLess(got.index('RuntimeMaxSec=7200'), got.index('RuntimeMaxSec=300'))

    def test_a_value_that_is_not_1_to_86400_or_a_call_with_no_command_runs_nothing_and_exits_2(self):
        with open(self.cat, 'w') as f: f.write(UNIT)
        for argv in (('--max-seconds', '0', 'mail', '--', '/bin/true'), ('--max-seconds', '86401', 'mail', '--', '/bin/true'), ('--max-seconds', '100000', 'mail', '--', '/bin/true'),
                     ('--max-seconds', '5s', 'mail', '--', '/bin/true'), ('--max-seconds', '-5', 'mail', '--', '/bin/true'), ('--max-seconds', '', 'mail', '--', '/bin/true'),
                     ('--max-seconds', '05', 'mail', '--', '/bin/true'), ('--max-seconds', '5', 'mail'), ('--max-seconds', '5', 'mail', '--'), ('--max-seconds', '5', 'mail', '/bin/true', 'x'),
                     ('--max-seconds',), ('--max-seconds', '5'), ('mail', '--max-seconds', '5', '--', '/bin/true')):
            r = self.run_agent(*argv)
            self.assertEqual(r.returncode, 2, argv); self.assertIn('run-agent --max-seconds N AGENT -- COMMAND', r.stdout)
            self.assertFalse(os.path.exists(self.ran), argv); self.assertFalse(os.path.exists(self.asked), argv)

    def test_the_usage_is_the_whole_comment_and_nothing_after_it(self):
        out = self.run_agent().stdout
        self.assertTrue(out.startswith('nobby run AGENT [-- COMMAND [ARGS...]]\n')); self.assertTrue(out.endswith('applied to the manual run.\n'), out[-200:])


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

    def test_the_mounts_the_unit_requires_are_passed_so_that_systemd_starts_them_for_the_run(self):
        # An agent adopted in place: its directories are ID-mapped mounts that BindPaths= names (nobby_harness/idmap.py).
        unit = UNIT.replace('After=network-online.target\n', 'After=network-online.target\nRequiresMountsFor=/run/m/mail/1 /run/m/mail/2\n') \
                   .replace('User=nobby-agents\n', 'User=_nobby-agent-mail\nTemporaryFileSystem=/home/p:mode=0755\nBindPaths=/run/m/mail/1:/home/p/a /run/m/mail/2:/home/p/b\n')
        props, _ = self.would_run(unit)
        self.assertEqual(props[:3], ['User=_nobby-agent-mail', 'TemporaryFileSystem=/home/p:mode=0755', 'BindPaths=/run/m/mail/1:/home/p/a /run/m/mail/2:/home/p/b'])
        self.assertEqual(props[-1], 'RequiresMountsFor=/run/m/mail/1 /run/m/mail/2')

    MOUNTS = UNIT.replace('After=network-online.target\n', 'After=network-online.target\nRequiresMountsFor=/run/m/mail/1 /run/m/mail/2\n')

    def calls(self, fails):
        """A mock of systemd-run that writes down each call on one line. With fails, a call without
        --pipe prints a line in the form systemd-run has for a start job with the result "dependency", exit 1."""
        said = "echo \"A dependency job for run-r0.service failed. See 'journalctl -xe' for details.\" >&2; exit 1"
        self.script('systemd-run', f'echo "$*" >> "{self.ran}"\ncase " $* " in *" --pipe "*) exit 0;; esac\n{said if fails else "exit 0"}\n')

    def test_the_mounts_are_started_in_a_transient_unit_of_their_own_before_the_run(self):
        self.calls(fails=False)
        r = self.run_agent('mail', unit=self.MOUNTS)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        with open(self.ran) as f: first, second = f.read().splitlines()
        self.assertRegex(first, r'\A--(system|user) --collect -p RequiresMountsFor=/run/m/mail/1 /run/m/mail/2 -- /bin/true\Z')
        self.assertIn(' --wait --pipe ', second); self.assertTrue(second.endswith('/usr/bin/python3 triage.py'))

    def test_a_mount_that_does_not_start_is_exit_1_with_what_systemd_run_printed_and_the_command_is_not_run(self):
        self.calls(fails=True)
        for argv in (('mail',), ('mail', '--', '/bin/true')):
            r = self.run_agent(*argv, unit=self.MOUNTS)
            self.assertEqual((r.returncode, r.stdout), (1, ''))
            self.assertEqual(r.stderr, 'nobby run: agent-mail.service was not started: systemd did not start a transient unit with RequiresMountsFor=/run/m/mail/1 /run/m/mail/2\n'
                                       "A dependency job for run-r0.service failed. See 'journalctl -xe' for details.\n")
            with open(self.ran) as f: self.assertFalse([c for c in f.read().splitlines() if '--pipe' in c])

    def test_a_unit_that_requires_no_mount_is_run_with_one_call_of_systemd_run(self):
        self.calls(fails=True)
        r = self.run_agent('mail', unit=UNIT)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        with open(self.ran) as f: self.assertEqual(len(f.read().splitlines()), 1)

    def test_an_empty_assignment_in_a_drop_in_clears_the_mounts_the_unit_requires(self):
        unit = UNIT.replace('After=network-online.target\n', 'After=network-online.target\nRequiresMountsFor=/run/m/mail/1\n') + '\n# /etc/systemd/system/agent-mail.service.d/x.conf\n[Unit]\nRequiresMountsFor=\n'
        props, _ = self.would_run(unit)
        self.assertFalse([p for p in props if p.startswith('RequiresMountsFor')])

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

    def test_the_runtime_directory_is_kept_when_the_transient_unit_ends_whatever_the_unit_says_and_for_the_units_own_command_too(self):
        # Issue 157: the transient unit has the unit's RuntimeDirectory=, and its end removed that directory of a running agent.
        self.run_agent('mail', '--', '/bin/true', unit=UNIT + '\n[Service]\nRuntimeDirectory=nobby-agents/mail\nRuntimeDirectoryPreserve=no\n')
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        props = [words[i + 1] for i, w in enumerate(words[:words.index('--')]) if w == '-p']
        self.assertEqual(props[-3:], ['RuntimeDirectory=nobby-agents/mail', 'RuntimeDirectoryPreserve=no', 'RuntimeDirectoryPreserve=yes'], 'last, so that it is the one in effect')
        self.run_agent('mail', unit=UNIT)
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        self.assertEqual(words[words.index('--') - 2:words.index('--')], ['-p', 'RuntimeDirectoryPreserve=yes'])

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

    def named(self, *argv):
        """One run -> (the name given to systemd-run with --unit, or None; the value the shell gives NOBBY_RUN_SPAN; every word)."""
        self.run_agent(*argv, unit=UNIT)
        with open(self.ran) as f: words = f.read().split('\n')[:-1]
        cut = words.index('--')
        unit = words[words.index('--unit') + 1] if '--unit' in words[:cut] else None
        self.assertEqual(words[cut + 1:cut + 4], ['/bin/sh', '-c', 'export NOBBY_RUN_SPAN="$0"; exec "$@"'])
        return unit, words[cut + 4], words

    def test_run_by_root_the_units_own_command_is_in_a_unit_named_for_a_run_of_the_agent(self):
        unit, span, _ = self.named('mail')
        if not ROOT: return self.assertEqual((unit, span), (None, '0'))
        self.assertRegex(unit, r'\Aagent-mail\.run-[0-9a-f]{16}\.service\Z'); self.assertEqual(span, '1')
        again, _, _ = self.named('mail')
        self.assertNotEqual(unit, again)                          # an ID for each run

    def test_run_by_root_another_command_is_in_a_unit_named_for_the_agent_and_not_for_a_run_of_it(self):
        unit, span, _ = self.named('mail', '--', '/bin/true')
        if not ROOT: return self.assertEqual((unit, span), (None, '0'))
        self.assertRegex(unit, r'\Aagent-mail\.cmd-[0-9a-f]{16}\.service\Z'); self.assertEqual(span, '0')

    def test_the_names_of_both_transient_units_are_the_agent_to_a_harness_service(self):
        if not ROOT: self.skipTest('a transient unit is named for the agent only when root runs it')
        sys.path.insert(0, os.path.abspath(os.path.join(HERE, '..')))
        from nobby_harness import peer
        own, _, _ = self.named('mail'); other, _, _ = self.named('mail', '--', '/bin/true')
        self.assertEqual((peer.agent_of(own), peer.manual(own)), ('mail', ('agent-mail.service', 'run')))
        self.assertEqual((peer.agent_of(other), peer.manual(other)), ('mail', ('agent-mail.service', 'cmd')))

    def test_no_handler_is_passed_and_no_command_is_started_in_the_transient_units_environment_as_root(self):
        for argv in (('mail',), ('mail', '--', '/bin/true')):
            _, _, words = self.named(*argv)
            self.assertFalse([w for w in words if w.startswith(('OnSuccess=', 'OnFailure=', 'ExecStopPost=', 'Environment=NOBBY_RUN_SPAN='))], words)
        with open(RUN) as f: code = '\n'.join(l for l in f.read().splitlines() if not l.lstrip().startswith('#'))
        self.assertNotIn('nobby-run-span-', code)                 # the package's drop-in names the handler (issue #58)
        self.assertNotIn('ExecStopPost', code)                    # issue #47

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
