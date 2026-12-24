# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby run AGENT, which starts the agent's own unit (nobby_harness/run_unit.py, docs/design/agent-configuration.md).
systemctl and journalctl are scripts in a temporary directory that write down their arguments and print what the
test prepared. No unit is started and the journal of this machine is not read. So these prove which programs are
run, in which order, which entries are printed and which exit status is returned. They do not prove what
systemd and journald write for an invocation: "Test coverage" of the design note has the runs on both targets."""
import io, json, os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import run_unit as ru

UNIT, A, B = 'agent-mail.service', 'a' * 32, 'b' * 32


def pid1(cursor, invocation=A, **more): return json.dumps({'__CURSOR': cursor, '_PID': '1', 'INVOCATION_ID': invocation, 'MESSAGE': 'of systemd', **more})
def wrote(cursor, message, invocation=A): return json.dumps({'__CURSOR': cursor, '_PID': '4242', '_SYSTEMD_INVOCATION_ID': invocation, 'MESSAGE': message})
SUCCESS, FAILED = {'MESSAGE_ID': ru.SUCCESS}, {'MESSAGE_ID': ru.FAILED}


class Base(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory(prefix='nobby-run-unit-test-'); self.addCleanup(self.top.cleanup)
        d = self.dir = self.top.name
        with open(os.path.join(d, 'journalctl'), 'w') as f:
            f.write(f'#!/bin/sh\necho "journalctl $*" >> "{d}/ran"\ncase " $* " in\n'
                    f'  *" --show-cursor "*) [ -f "{d}/no-journal" ] || echo "-- cursor: s=before";;\n  *" --sync "*) ;;\n'
                    f'  *" -f "*) /bin/cat "{d}/follow" 2>/dev/null; exec /bin/sleep 30;;\n'
                    # every other read: the entries of the journal, `follow` then `rest`, after the cursor it is given
                    f'  *) c=$(echo " $* " | /bin/sed -n "s/.* --after-cursor \\([^ ]*\\) .*/\\1/p")\n'
                    f'     /bin/cat "{d}/follow" "{d}/rest" 2>/dev/null | /usr/bin/awk -v c="$c" \'BEGIN {{ p = (c == "s=before") }} p {{ print }} index($0, "\\"__CURSOR\\": \\"" c "\\"") {{ p = 1 }}\';;\nesac\n')
        with open(os.path.join(d, 'systemctl'), 'w') as f:
            f.write(f'#!/bin/sh\necho "systemctl $*" >> "{d}/ran"\ncase "$1" in show) /bin/cat "{d}/show" 2>/dev/null;;\n'
                    f'  start) /bin/sleep 0.2; /bin/cat "{d}/start-says" >&2 2>/dev/null; exit "$(/bin/cat "{d}/start-exit" 2>/dev/null || echo 0)";;\nesac\n')
        for name in ('journalctl', 'systemctl'): os.chmod(os.path.join(d, name), 0o755)
        was = (ru.SYSTEMCTL, ru.JOURNALCTL); self.addCleanup(lambda: (setattr(ru, 'SYSTEMCTL', was[0]), setattr(ru, 'JOURNALCTL', was[1])))
        ru.SYSTEMCTL, ru.JOURNALCTL = os.path.join(d, 'systemctl'), os.path.join(d, 'journalctl')
        self.put('show', 'ActiveState=inactive\nInvocationID=\n')

    def put(self, name, *lines):
        with open(os.path.join(self.dir, name), 'w') as f: f.write(''.join(l if l.endswith('\n') else l + '\n' for l in lines))

    def ran(self):
        try:
            with open(os.path.join(self.dir, 'ran')) as f: return f.read().splitlines()
        except OSError: return []

    def run_it(self):
        out, err = io.StringIO(), io.StringIO()
        return ru.run('mail', out, err), out.getvalue(), err.getvalue()


class Run(Base):
    def test_it_starts_the_unit_and_prints_what_that_invocation_wrote_and_its_exit_status_is_0(self):
        self.put('follow', pid1('c1', JOB_TYPE='start'), wrote('c2', 'first'), wrote('c3', 'of another invocation', B), wrote('c4', 'second'))
        self.put('rest', wrote('c5', 'third, written after the unit ended'), pid1('c6', **SUCCESS))
        self.assertEqual(self.run_it(), (0, 'first\nsecond\nthird, written after the unit ended\n', ''))
        ran = self.ran()
        self.assertEqual(ran[:3], ['journalctl --sync', 'journalctl -n 0 --show-cursor', f'systemctl show {UNIT} -p ActiveState -p InvocationID'])
        self.assertIn(f'journalctl -q -o json --output-fields={ru.FIELDS} -f --after-cursor s=before -u {UNIT}', ran)
        self.assertIn(f'systemctl start --wait {UNIT}', ran)
        self.assertEqual(ran[-2], 'journalctl --sync')
        last = ran[-1].split()                                                                   # the rest: after the last entry the follower gave, which the load of the machine decides
        self.assertEqual((last[:4], last[5:7], last[7:]), (['journalctl', '-q', '-o', 'json'], ['--after-cursor', last[6]], ['-u', UNIT]))
        self.assertIn(last[6], ('s=before', 'c1', 'c2', 'c3', 'c4'))

    def test_the_rest_is_read_after_the_last_entry_the_follower_gave_so_no_line_is_printed_twice_or_left_out(self):
        self.put('follow', pid1('c1'), wrote('c2', 'first'), wrote('c3', 'second')); self.put('rest', wrote('c4', 'third'), pid1('c5', **SUCCESS))
        for _ in range(5): self.assertEqual(self.run_it(), (0, 'first\nsecond\nthird\n', ''))
        seen = ru.Invocation(io.StringIO())
        for line in (pid1('c1'), wrote('c2', 'first')): seen.feed(line)
        self.assertEqual(seen.cursor, 'c2')

    def test_the_exit_status_is_the_main_processes(self):
        self.put('start-exit', '1'); self.put('start-says', 'Job for agent-mail.service failed.')
        self.put('rest', pid1('c1'), wrote('c2', 'before'), pid1('c3', EXIT_CODE='exited', EXIT_STATUS='3'), pid1('c4', UNIT_RESULT='exit-code', **FAILED))
        self.assertEqual(self.run_it(), (3, 'before\n', ''))

    def test_a_unit_that_ended_by_a_signal_or_a_limit_is_status_1_and_its_result_is_printed(self):
        for code, status, result in (('killed', 'KILL', 'signal'), ('killed', 'KILL', 'oom-kill'), (None, None, 'timeout')):
            more = {'EXIT_CODE': code, 'EXIT_STATUS': status} if code else {}
            self.put('rest', pid1('c1'), wrote('c2', 'before'), pid1('c3', **more), pid1('c4', UNIT_RESULT=result, **FAILED))
            self.assertEqual(self.run_it(), (1, f'before\n{UNIT}: {result}\n', ''), result)

    def test_a_unit_that_is_running_already_is_joined_and_nothing_states_a_new_start(self):
        self.put('show', f'ActiveState=active\nInvocationID={A}\n')
        self.put('follow', wrote('c1', 'from now'), wrote('c2', 'of another invocation', B)); self.put('rest', pid1('c3', **SUCCESS))
        status, out, err = self.run_it()
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(out, f'{UNIT} is running already (invocation {A}). Nothing new was started: what it writes from now follows, until it ends.\nfrom now\n')

    def test_when_systemd_does_not_start_the_unit_its_message_and_its_status_are_given(self):
        self.put('start-exit', '5'); self.put('start-says', 'Failed to start agent-mail.service: Unit agent-mail.service not found.')
        self.assertEqual(self.run_it(), (5, '', 'Failed to start agent-mail.service: Unit agent-mail.service not found.\n'))
        self.put('start-exit', '0'); self.put('start-says')
        self.assertEqual(self.run_it(), (1, '', f'nobby run: systemd reported no result for {UNIT}.\n'))

    def test_entries_of_an_earlier_invocation_before_the_first_entry_of_this_one_are_not_printed(self):
        self.put('rest', wrote('c0', 'left from before', B), pid1('c1'), wrote('c2', 'this one'), pid1('c3', B, **FAILED), pid1('c4', **SUCCESS))
        self.assertEqual(self.run_it(), (0, 'this one\n', ''))

    def test_an_entry_of_the_unit_with_no_invocation_id_is_this_invocations_until_a_later_one_begins(self):
        def bare(cursor, message): return json.dumps({'__CURSOR': cursor, '_PID': '4242', 'MESSAGE': message})
        self.put('rest', bare('c0', 'before the first entry of this invocation'), pid1('c1'), bare('c2', 'printed by a process that ended at once'), pid1('c3', **SUCCESS),
                 bare('c4', 'written after the unit ended'), pid1('c5', B, JOB_TYPE='start'), bare('c6', 'of the invocation that began then'), wrote('c7', 'late, with its ID'))
        self.assertEqual(self.run_it(), (0, 'printed by a process that ended at once\nwritten after the unit ended\nlate, with its ID\n', ''))

    def test_without_the_journal_nothing_is_started(self):
        self.put('no-journal')
        status, out, err = self.run_it()
        self.assertEqual((status, out), (1, '')); self.assertIn('Nothing was started', err)
        self.assertFalse([l for l in self.ran() if l.startswith('systemctl')])

    def test_a_message_that_is_not_text_and_a_line_that_is_not_an_entry(self):
        raw = json.dumps({'__CURSOR': 'c2', '_PID': '7', '_SYSTEMD_INVOCATION_ID': A, 'MESSAGE': [104, 105, 255]})
        none = json.dumps({'__CURSOR': 'c3', '_PID': '7', '_SYSTEMD_INVOCATION_ID': A})
        self.put('rest', pid1('c1'), raw, 'not json', '[]', none, pid1('c9', **SUCCESS))
        self.assertEqual(self.run_it(), (0, 'hi\ufffd\n\n', ''))

    def test_the_exit_status_of_an_invocation(self):
        def of(*lines):
            seen = ru.Invocation(io.StringIO())
            for l in lines: seen.feed(l)
            return seen.exit_status()
        self.assertIsNone(of()); self.assertIsNone(of(pid1('c1')))
        self.assertEqual(of(pid1('c1', **SUCCESS)), 0)
        self.assertEqual(of(pid1('c1', EXIT_CODE='exited', EXIT_STATUS='203'), pid1('c2', UNIT_RESULT='exit-code', **FAILED)), 203)
        self.assertEqual(of(pid1('c1', EXIT_CODE='exited', EXIT_STATUS='0'), pid1('c2', **SUCCESS)), 0)
        self.assertEqual(of(pid1('c1', EXIT_CODE='exited', EXIT_STATUS='0'), pid1('c2', UNIT_RESULT='protocol', **FAILED)), 1)
        self.assertEqual(of(pid1('c1'), pid1('c2', B, EXIT_CODE='exited', EXIT_STATUS='9'), pid1('c3', B, **FAILED)), None)       # another invocation's result


class Wiring(unittest.TestCase):
    def test_nobby_run_starts_the_unit_as_root_on_a_machine_and_the_helper_otherwise(self):
        from nobby_harness import agent_cli, agent_config
        started, helped = [], []
        for part, name, to in ((ru, 'run', lambda agent, *a: started.append(agent) or 7), (agent_cli, 'RUN_AGENT', '/bin/true'),
                               (agent_cli, '_root', lambda: True), (agent_config, 'asks_systemd', lambda units=None: True)):
            self.addCleanup(setattr, part, name, getattr(part, name)); setattr(part, name, to)
        self.assertEqual(agent_cli._run_agent('mail')[0], 7); self.assertEqual(started, ['mail'])
        self.assertEqual(agent_cli._run_agent('mail', '/bin/echo')[0], 0)                        # a command: the helper, in a transient unit
        self.assertEqual(agent_cli._run_agent('mail', '/bin/echo', capture=True), (0, ''))
        agent_cli._root = lambda: False
        self.assertEqual(agent_cli._run_agent('mail')[0], 0)                                     # a user who is not root: the helper
        agent_cli._root, agent_config.asks_systemd = (lambda: True), (lambda units=None: False)
        self.assertEqual(agent_cli._run_agent('mail')[0], 0)                                     # the directories of a test: systemd is not asked to start a unit
        self.assertEqual(started, ['mail'])


if __name__ == '__main__':
    unittest.main()
