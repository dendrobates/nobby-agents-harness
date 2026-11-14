#!/usr/bin/env python3
"""Tests of nobby-approve (nobby_harness/approve_cli.py) and of the answering half of approval.py.

A request is filed the way an agent files one, then answered the way a person does, and the agent
asks again. Nothing leaves a temporary folder. Run: python3 tests/test_approve_cli.py
"""
import io, os, stat, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_approval import Base
from nobby_harness import approval, approve_cli, paths

class Cli(Base):
    def setUp(self):
        super().setUp()
        # The machine's own accounts are stood in for: the user running the tests plays the service
        # user (it owns the temporary folders), and the approvers group has one member.
        c = approve_cli; self.old = (c.who, c._unit, c._service_uid, c._group, c._owner)
        c.who = lambda: 'owner'; c._unit = lambda agent: None; c._service_uid = lambda: 555; c._group = lambda: (777, ['owner'])
        c._owner = lambda path: 555 if path.endswith('requests') else 0      # as setup leaves them
    def tearDown(self):
        c = approve_cli; c.who, c._unit, c._service_uid, c._group, c._owner = self.old; super().tearDown()

    def run_cli(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        return approve_cli.main(list(argv), out=self.out, err=self.err)

class Listing(Cli):
    def test_nothing_waiting(self):
        self.assertEqual(self.run_cli('list'), 0); self.assertEqual(self.out.getvalue(), 'nothing is waiting for an answer\n')

    def test_what_is_waiting_from_every_agent(self):
        a, b = self.ask(), self.ask(agent='mailer', action='send-mail', key='m1', summary='Send the weekly note', expires='12h')
        self.assertEqual(self.run_cli('list'), 0)
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn(a.id[:8], self.out.getvalue()); self.assertIn(b.id[:8], self.out.getvalue())
        row = next(l for l in lines if 'mailer' in l)
        self.assertIn('send-mail', row); self.assertIn('closes in 12h 0m', row); self.assertTrue(row.endswith('Send the weekly note'))

    def test_settled_requests_show_only_with_all(self):
        self.ask(); self.decide('approved')
        self.run_cli('list'); self.assertEqual(self.out.getvalue(), 'nothing is waiting for an answer\n')
        self.run_cli('list', '--all'); self.assertIn('approved by owner', self.out.getvalue())

    def test_a_file_that_claims_to_be_from_another_agent_is_not_listed(self):
        self.ask(agent='mailer')
        r = self.request(agent='mailer'); r['agent'] = 'scheduler'
        import json
        with open(os.path.join(approval.folder('mailer', 'requests'), r['id'] + '.json'), 'w') as f: json.dump(r, f)
        self.assertEqual(approval.all_requests(), [])

class Showing(Cli):
    def test_everything_the_owner_needs_to_decide(self):
        a = self.ask(detail='Dear Sam,\nTuesday at 10?')
        self.assertEqual(self.run_cli('show', a.id[:6]), 0)
        text = self.out.getvalue()
        for says in (f'id       {a.id}', 'agent    scheduler', 'action   send-reply', 'effects  reaches-outside, cannot-undo',
                     'rules    ask (no rule for reaches-outside)', 'stands   pending', 'summary  Reply with three meeting times',
                     '  | Dear Sam,', '  | Tuesday at 10?'):
            self.assertIn(says, text)

    def test_the_rule_that_applies_is_shown(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); a = self.ask()
        self.run_cli('show', a.id)
        self.assertIn('rules    approve ([standing] scheduler.send-reply = approve)', self.out.getvalue())
        self.assertIn('stands   approved by policy', self.out.getvalue())

    def test_an_id_must_be_enough_to_pick_one_request(self):
        a = self.ask()
        self.assertEqual(self.run_cli('show', a.id[:3]), 1); self.assertIn('at least 4 characters', self.err.getvalue())
        self.assertEqual(self.run_cli('show', 'zzzz'), 1); self.assertIn('no request has an id starting "zzzz"', self.err.getvalue())

class Answering(Cli):
    def test_yes_and_the_agent_finds_it_approved(self):
        a = self.ask()
        self.assertEqual(self.run_cli('yes', a.id[:8]), 0)
        self.assertEqual(self.out.getvalue(), f'scheduler send-reply {a.id[:8]}: approved by owner\n')
        again = self.ask()
        self.assertEqual((again.state, again.by), ('approved', 'owner')); self.assertTrue(approval.take('scheduler', 'send-reply', 'thread-1'))

    def test_no_with_a_reason_and_the_agent_gets_the_reason(self):
        a = self.ask()
        self.assertEqual(self.run_cli('no', a.id, 'wrong', 'week'), 0)
        again = self.ask(); self.assertEqual((again.state, again.reason), ('denied', 'wrong week'))

    def test_the_decision_file_is_bound_to_what_was_shown(self):
        import json
        a = self.ask(); self.run_cli('yes', a.id)
        with open(os.path.join(approval.folder('scheduler', 'decisions'), a.id + '.json')) as f: d = json.load(f)
        self.assertEqual((d['hash'], d['decision'], d['by'], d['at']), (self.request()['hash'], 'approved', 'owner', self.now))
        self.assertTrue(self.ask(detail='something else').pending, 'a yes to one text is not a yes to another')

    def test_a_later_answer_replaces_an_earlier_one_while_the_request_is_open(self):
        a = self.ask(); self.run_cli('yes', a.id)
        self.assertEqual(self.run_cli('no', a.id, 'changed my mind'), 0)
        self.assertIn('replaces the earlier answer: approved', self.out.getvalue())
        self.assertEqual(self.ask().state, 'denied'); self.assertFalse(approval.take('scheduler', 'send-reply', 'thread-1'))

    def test_once_it_is_used_there_is_nothing_left_to_answer(self):
        a = self.ask(); self.run_cli('yes', a.id); approval.take('scheduler', 'send-reply', 'thread-1')
        self.assertEqual(self.run_cli('no', a.id), 1); self.assertIn('this request is used', self.err.getvalue())

    def test_an_expired_request_cannot_be_answered(self):
        a = self.ask(); self.now += 3 * 86400
        self.assertEqual(self.run_cli('yes', a.id), 1); self.assertIn('this request is expired', self.err.getvalue())
        self.assertEqual(os.listdir(approval.folder('scheduler', 'decisions')), [])

    def test_a_yes_against_a_deny_in_the_rules_is_refused_and_says_which_rule(self):
        a = self.ask(); self.rules('[effects]\ncannot-undo = deny\n')
        self.assertEqual(self.run_cli('yes', a.id), 1); self.assertIn('the rules deny this ([effects] cannot-undo = deny)', self.err.getvalue())

    def test_a_no_stands_over_a_standing_approval(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); a = self.ask(); self.assertTrue(a.approved)
        self.assertEqual(self.run_cli('no', a.id, 'not this one'), 0)
        self.assertEqual(self.ask().state, 'denied')

    def test_someone_who_may_not_write_decisions_is_told_so(self):
        a = self.ask(); d = approval.folder('scheduler', 'decisions'); os.chmod(d, 0o555)
        try:
            if os.access(d, os.W_OK): self.skipTest('running as root: every folder is writable')
            self.assertEqual(self.run_cli('yes', a.id), 1); self.assertIn('you may not write a decision', self.err.getvalue())
            self.assertTrue(self.ask().pending)
        finally: os.chmod(d, 0o755)

    def test_usage(self):
        for argv in ((), ('--help',), ('list', 'x'), ('show',), ('yes',), ('yes', 'a', 'b'), ('no',), ('setup',), ('check', 'x'), ('approve', 'abcd')):
            self.assertEqual(self.run_cli(*argv), 2, argv); self.assertIn('nobby-approve list', self.err.getvalue())

class Checking(Cli):
    def test_setup_needs_root(self):
        if os.geteuid() == 0: self.skipTest('running as root')
        self.assertEqual(self.run_cli('setup', 'scheduler'), 1); self.assertIn('run it with sudo', self.err.getvalue())

    def test_setup_makes_the_folders_with_the_right_owners_and_modes(self):
        made = []
        old = (os.geteuid, os.chown)
        os.geteuid = lambda: 0; os.chown = lambda path, uid, gid: made.append((os.path.relpath(path, paths.APPROVALS), uid, gid))
        try: code = self.run_cli('setup', 'newcomer')
        finally: os.geteuid, os.chown = old
        self.assertEqual(code, 0)
        self.assertEqual(made, [('.', 0, 0), ('newcomer', 0, 0), ('newcomer/requests', 555, 777), ('newcomer/decisions', 0, 777)])
        mode = lambda *p: stat.S_IMODE(os.stat(paths.approvals(*p)).st_mode)
        self.assertEqual((mode('newcomer'), mode('newcomer', 'requests'), mode('newcomer', 'decisions')), (0o755, 0o2750, 0o2775))
        self.assertIn(f'--rw {paths.approvals("newcomer", "requests")}', self.out.getvalue()); self.assertIn('approvals.conf', self.out.getvalue())
        self.assertEqual(approval.policy(), {'effects': {}, 'standing': {}, 'longest': None}, 'the rules file it makes holds no rules')
        self.assertEqual(stat.S_IMODE(os.stat(paths.etc('approvals.conf')).st_mode), 0o644)

    def test_setup_never_overwrites_the_rules(self):
        self.rules('[effects]\nspends = deny\n')
        old = (os.geteuid, os.chown); os.geteuid = lambda: 0; os.chown = lambda *a: None
        try: self.assertEqual(self.run_cli('setup', 'newcomer'), 0)
        finally: os.geteuid, os.chown = old
        self.assertEqual(approval.policy()['effects'], {'spends': 'deny'}); self.assertNotIn('made ' + paths.etc('approvals.conf'), self.out.getvalue())

    def test_check_reports_a_unit_that_cannot_ask_or_cannot_see_the_rules(self):
        self.rules('[effects]\nspends = deny\n')
        approve_cli._unit = lambda agent: 'ExecStart=/usr/libexec/sandbox --rw /somewhere/else -- run'
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'scheduler: its unit does not grant --rw {approval.folder("scheduler", "requests")}', text)
        self.assertIn('so it sees no rules and a deny meant for it becomes ask', text)

    def test_check_accepts_a_unit_with_both_grants(self):
        self.rules('[effects]\nspends = deny\n')
        approve_cli._unit = lambda agent: f'--rw {approval.folder(agent, "requests")} \\\n --ro {paths.etc("approvals.conf")} \\\n'
        self.run_cli('check'); self.assertIn('scheduler: folders in order and its unit grants them', self.out.getvalue())
        self.assertNotIn('its unit does not', self.out.getvalue())

    def test_check_reports_rules_that_are_wrong(self):
        self.rules('[effects]\nspends = maybe\n')
        self.assertEqual(self.run_cli('check'), 1); self.assertIn('WRONG  approvals [effects]: "spends" must be ask, approve or deny', self.out.getvalue())

    def test_check_reports_a_decisions_folder_open_to_everyone(self):
        d = approval.folder('scheduler', 'decisions'); os.chmod(d, 0o777)
        self.assertEqual(self.run_cli('check'), 1); self.assertIn(f'{d} can be written by an agent', self.out.getvalue())

    def test_check_reports_a_machine_without_the_group_or_the_user(self):
        approve_cli._group = lambda: None; approve_cli._service_uid = lambda: None
        self.assertEqual(self.run_cli('check'), 1)
        self.assertIn('WRONG  there is no user nobby-agents', self.out.getvalue()); self.assertIn('WRONG  there is no group nobby-approvers', self.out.getvalue())

    def test_check_reports_a_requests_folder_the_agent_does_not_own(self):
        approve_cli._owner = lambda path: 0
        self.assertEqual(self.run_cli('check'), 1); self.assertIn('does not belong to nobby-agents, so the agent cannot ask', self.out.getvalue())

    def test_a_clean_setup_checks_clean(self):
        self.assertEqual(self.run_cli('check'), 0)
        self.assertIn('ok     group nobby-approvers: owner', self.out.getvalue()); self.assertTrue(self.out.getvalue().endswith('nothing wrong found\n'))

    def test_check_reports_a_decisions_folder_that_belongs_to_the_agents(self):
        approve_cli._owner = lambda path: 555
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'{approval.folder("scheduler", "decisions")} can be written by an agent', text)
        self.assertEqual(text.count(f'{paths.APPROVALS} can be written'), 1, 'the root is reported once, not once per agent')

class ServiceStatus(Cli):
    def setUp(self):
        super().setUp()
        self.old_env = os.environ.get('NOBBY_HARNESS_APPROVAL_SERVICE'); os.environ['NOBBY_HARNESS_APPROVAL_SERVICE'] = os.path.join(self.tmp.name, 'service')
        os.makedirs(paths.approval_service())
    def tearDown(self):
        os.environ.pop('NOBBY_HARNESS_APPROVAL_SERVICE', None)
        if self.old_env is not None: os.environ['NOBBY_HARNESS_APPROVAL_SERVICE'] = self.old_env
        super().tearDown()
    def setup_service(self, **status):
        import json
        with open(os.path.join(paths.ETC, 'approval-service.conf'), 'w') as f: f.write('[slack]\nchannel = C1\n')
        if status:
            with open(paths.approval_service('status.json'), 'w') as f: json.dump({'pid': 1, 'at': self.now, 'connected': True, 'surface': 'slack', 'shown': 0, **status}, f)

    def test_no_service_set_up_is_not_a_fault(self):
        self.assertEqual(self.run_cli('check'), 0); self.assertIn('the approval service is not set up; answers come from this command', self.out.getvalue())

    def test_running_and_connected(self):
        self.ask(); self.setup_service(shown=1)
        self.assertEqual(self.run_cli('check'), 0); self.assertIn('running and connected to slack; 1 request(s) shown', self.out.getvalue())

    def test_set_up_but_no_sign_of_life(self):
        self.setup_service(); self.assertEqual(self.run_cli('check'), 1); self.assertIn('set up but not running', self.out.getvalue())
        self.setup_service(at=self.now - 151); self.assertEqual(self.run_cli('check'), 1); self.assertIn('set up but not running', self.out.getvalue())

    def test_running_but_not_connected(self):
        self.setup_service(connected=False); self.assertEqual(self.run_cli('check'), 1); self.assertIn('running but not connected to slack', self.out.getvalue())

    def test_a_waiting_request_that_was_not_shown(self):
        self.ask(); self.ask(key='thread-2'); self.setup_service(shown=1)
        self.assertEqual(self.run_cli('check'), 1); self.assertIn('1 waiting request(s) not shown on slack yet', self.out.getvalue())

class Script(Cli):
    def test_the_command_itself_runs_and_is_executable(self):
        sh = os.path.join(HERE, '..', 'bin', 'nobby-approve')
        self.assertTrue(os.access(sh, os.X_OK))
        a = self.ask()
        env = {**os.environ, 'PYTHONPATH': os.path.join(HERE, '..'), 'NOBBY_HARNESS_APPROVALS': paths.APPROVALS, 'NOBBY_AGENTS_ETC': paths.ETC}
        r = subprocess.run([sh, 'list'], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, '')); self.assertIn(a.id[:8], r.stdout)
        self.assertEqual(subprocess.run([sh], env=env, capture_output=True, text=True, timeout=30).returncode, 2)

if __name__ == '__main__':
    unittest.main()
