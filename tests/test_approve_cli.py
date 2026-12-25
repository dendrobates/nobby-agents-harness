#!/usr/bin/env python3
"""Tests of nobby approvals (nobby_harness/approve_cli.py) and of the answering half of approval.py.

A request is filed the way an agent files one, then answered the way a person does, and the agent
repeats the request. Nothing leaves a temporary directory. Run: python3 tests/test_approve_cli.py
"""
import io, os, stat, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_approval import Base
from nobby_harness import approval, approve_cli, paths, systemd_reload

class Cli(Base):
    def setUp(self):
        super().setUp()
        # The machine's own accounts are stood in for: the user running the tests plays the service
        # user (it owns the temporary directories), and the approvers group has one member.
        c = approve_cli; self.old = (c.who, c._unit, c._service_uid, c._group, c._owner, c._user_of, c.users.every)
        c.who = lambda: 'owner'; c._unit = lambda agent: None; c._service_uid = lambda: 555; c._group = lambda: (777, ['owner'])
        # Every agent here runs as the user of release 0.8.3 unless a test says otherwise, and no unit of this machine is read.
        c._user_of = lambda agent: ('nobby-agents', 555); c.users.every = lambda: {}
        c._owner = lambda path: 555 if path.endswith('requests') else 0      # as setup leaves them
    def tearDown(self):
        c = approve_cli; c.who, c._unit, c._service_uid, c._group, c._owner, c._user_of, c.users.every = self.old; super().tearDown()

    def run_cli(self, *argv, answer=''):
        self.out, self.err = io.StringIO(), io.StringIO()
        return approve_cli.main(list(argv), out=self.out, err=self.err, stdin=io.StringIO(answer))

class Packaged(Cli):
    """docs/design/unit-location.md, decisions 1 and 3: nobby approvals on and off change a packaged unit as a copy in the
    directory nobby writes in, and ask first. The package's file is in a second directory here; systemd is not asked."""
    def setUp(self):
        super().setUp()
        import tempfile
        from nobby_harness import agent_cli, unit_file
        self.unit_file = unit_file
        self.two = tempfile.TemporaryDirectory(); self.addCleanup(self.two.cleanup)          # the two directories of units; Base has self.tmp
        self.etc, self.lib = os.path.join(self.two.name, 'etc'), os.path.join(self.two.name, 'lib')
        os.makedirs(self.etc); os.makedirs(self.lib)
        self.package, self.copy = os.path.join(self.lib, 'agent-pk.service'), os.path.join(self.etc, 'agent-pk.service')
        with open(self.package, 'w') as f: f.write(agent_cli.unit_text('pk', '/usr/bin/true', None, grants=[('--ro', '/etc/nobby-agents/pk')], user='nobby-agents', group='nobby-agents'))
        self.was = self.text(self.package)
        self.reread, self.loads = [], True                        # self.loads: whether systemctl daemon-reload succeeds
        for o, n, v in ((unit_file, 'UNITS', (self.etc, self.lib)), (os, 'geteuid', lambda: 0), (os, 'chown', lambda *a: None), (approve_cli, '_reread', lambda agent, out: self.reread.append(agent)),
                        (systemd_reload, 'reload', lambda: self.loads)):
            self.addCleanup(setattr, o, n, getattr(o, n)); setattr(o, n, v)
        self.wanted = [f'    --rw {paths.approvals("pk", "requests")} \\', f'    --ro {paths.etc("approvals.conf")} \\']
        self.said = (f"This agent's unit is {self.package}. nobby changes no file there.\nIt copies the unit to {self.copy} and changes the copy. systemd then uses the copy,\n"
                     "and a change to that file no longer changes this agent's unit.\n")

    def text(self, path):
        with open(path) as f: return f.read()

    def test_on_asks_first_and_an_answer_that_is_not_yes_makes_nothing(self):
        for answer in ('', 'n\n'):
            self.assertEqual(self.run_cli('on', 'pk', answer=answer), 1)
            self.assertEqual(self.out.getvalue(), self.said + 'Change it? [y/N]: \nNothing was changed.\n')
            self.assertEqual((os.listdir(self.etc), self.text(self.package), os.path.exists(paths.approvals('pk')), self.reread), ([], self.was, False, []))

    def test_when_systemd_does_not_reload_on_and_off_keep_the_copy_restart_nothing_say_so_and_fail(self):
        self.loads = False
        self.assertEqual(self.run_cli('on', 'pk', '--yes'), 1)
        out = self.out.getvalue()
        self.assertTrue(out.endswith(f'{self.copy} is a copy of {self.package} with the change. systemd has not loaded it.\n' + "systemctl daemon-reload failed, so systemd has not loaded the change to agent-pk.service. The agent was not restarted.\nRun:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-pk.service\n"), out)
        self.assertNotIn('systemd uses it now', out)
        for line in self.wanted: self.assertIn(line, self.text(self.copy).split('\n'))
        self.assertEqual((self.reread, self.text(self.package)), ([], self.was))
        self.assertEqual(self.run_cli('off', 'pk', '--yes'), 1)                # the copy is the agent's unit now: off changes it and asks nothing
        out = self.out.getvalue()
        self.assertTrue(out.endswith("systemctl daemon-reload failed, so systemd has not loaded the change to agent-pk.service. The agent was not restarted.\nRun:  sudo systemctl daemon-reload    then, when the agent is running:  sudo systemctl restart agent-pk.service\n"), out); self.assertNotIn('systemd uses it now', out); self.assertNotIn('retained', out)
        for line in self.wanted: self.assertNotIn(line, self.text(self.copy).split('\n'))
        self.assertEqual(self.reread, [])

    def test_on_with_yes_writes_a_copy_with_the_two_grants_and_the_packages_file_is_as_it_was(self):
        for how in ({'answer': 'y\n'}, {'yes': True}):
            if os.path.exists(self.copy): os.remove(self.copy)
            self.assertEqual(self.run_cli('on', 'pk', *(['--yes'] if how.get('yes') else []), answer=how.get('answer', '')), 0, self.err.getvalue())
            self.assertEqual(self.text(self.package), self.was)
            lines = self.text(self.copy).split('\n')
            self.assertEqual([l for l in lines if l not in self.wanted], self.was.split('\n'))
            for line in self.wanted: self.assertIn(line, lines)
            out = self.out.getvalue()
            self.assertTrue(out.startswith(self.said)); self.assertEqual('Change it? [y/N]: ' in out, 'answer' in how)
            self.assertIn(f'added to its unit, {self.copy}:', out)
            self.assertIn(f'{self.copy} is a copy of {self.package} with the change, and systemd uses it now (nobby show pk).', out)
        self.assertEqual(sorted(os.listdir(self.etc)), ['agent-pk.service'])
        # On again: the unit is the copy and has both grants. Nothing is asked and nothing is said of a copy.
        self.assertEqual(self.run_cli('on', 'pk'), 0); self.assertNotIn('cop', self.out.getvalue())

    def test_off_asks_first_for_a_packaged_unit_that_has_the_grants_and_writes_a_copy_without_them(self):
        with open(self.package, 'w') as f: f.write(self.was.replace('    -- /usr/bin/true', '\n'.join(self.wanted) + '\n    -- /usr/bin/true'))
        with_grants = self.text(self.package)
        self.assertEqual(self.run_cli('off', 'pk'), 1)
        self.assertEqual(self.out.getvalue(), self.said + 'Change it? [y/N]: \nNothing was changed.\n'); self.assertEqual(os.listdir(self.etc), [])
        self.assertEqual(self.run_cli('off', 'pk', '--yes'), 0)
        self.assertEqual((self.text(self.package), self.text(self.copy)), (with_grants, self.was))
        self.assertIn(f'{self.copy} is a copy of {self.package} with the change, and systemd uses it now (nobby show pk).', self.out.getvalue())

    def test_nothing_is_asked_when_the_command_does_not_write_the_unit(self):
        # off for a packaged unit with neither grant, on for one with both, and on or off for one that does not have the form the harness writes.
        self.assertEqual(self.run_cli('off', 'pk'), 0)
        self.assertNotIn('Change it?', self.out.getvalue()); self.assertIn(f'its unit, {self.package}, has neither grant', self.out.getvalue())     # the file systemd uses
        with open(self.package, 'w') as f: f.write(self.was.replace('    -- /usr/bin/true', '\n'.join(self.wanted) + '\n    -- /usr/bin/true'))
        self.assertEqual(self.run_cli('on', 'pk'), 0)
        self.assertNotIn('Change it?', self.out.getvalue()); self.assertIn(f'its unit, {self.package}, has the two grants already', self.out.getvalue())
        self.assertEqual(os.listdir(self.etc), [])
        with open(self.package, 'w') as f: f.write('[Service]\nUser=nobby-agents\nExecStart=/usr/bin/true\n')
        for verb in ('on', 'off'):
            self.assertEqual(self.run_cli(verb, 'pk'), 0); self.assertNotIn('Change it?', self.out.getvalue())
        self.assertEqual(os.listdir(self.etc), [])

    def test_through_nobby_the_question_reads_the_answer_given_and_yes_is_an_option(self):
        from nobby_harness import agent_cli, cli
        self.addCleanup(setattr, agent_cli, 'UNIT_DIRS', agent_cli.UNIT_DIRS); agent_cli.UNIT_DIRS = (self.etc, self.lib)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(['approvals', 'on', 'pk'], out, err, io.StringIO('n\n')), 1)
        self.assertEqual((out.getvalue(), err.getvalue(), os.listdir(self.etc)), (self.said + 'Change it? [y/N]: \nNothing was changed.\n', '', []))
        self.assertEqual(cli.main(['approvals', 'on', 'pk'], out, err, io.StringIO('y\n')), 0)
        self.assertTrue(os.path.exists(self.copy)); os.remove(self.copy)
        self.assertEqual(cli.main(['approvals', 'on', 'pk', '--yes'], out, err, io.StringIO('')), 0)
        self.assertTrue(os.path.exists(self.copy))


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
        with open(os.path.join(approval.directory('mailer', 'requests'), r['id'] + '.json'), 'w') as f: json.dump(r, f)
        self.assertEqual(approval.all_requests(), [])

class WhatAnAgentWrote(Cli):
    """An agent writes its own request files, so one can hold anything. What is not a request as
    ask() writes one is shown to nobody, cannot be answered, and blocks no other request."""
    def write(self, record, agent='scheduler', name=None):
        import json
        path = os.path.join(approval.directory(agent, 'requests'), name or f'{record["id"]}.json')
        with open(path, 'w') as f: json.dump(record, f)
        return path

    def test_a_file_that_shows_one_thing_and_carries_the_hash_of_another_is_not_listed_and_cannot_be_answered(self):
        a = self.ask(summary='Wire the money', detail='all of it')
        r = self.request(); r['summary'], r['detail'] = 'Reply with three meeting times', ''      # the hash is still that of the first
        self.write(r)
        self.assertEqual(approval.all_requests(), [])
        self.assertEqual(self.run_cli('approve', a.id), 1)
        with self.assertRaises(approval.Refused): approval.decide(r, 'approved', 'owner')
        self.assertEqual(os.listdir(approval.directory('scheduler', 'decisions')), [])

    def test_an_id_that_is_a_path_never_names_a_decision(self):
        self.ask(); r = self.request(); os.unlink(os.path.join(approval.directory('scheduler', 'requests'), r['id'] + '.json'))
        other = self.ask(agent='mailer', key='m1'); theirs = self.request(agent='mailer', key='m1')
        r['id'], r['hash'] = f'../../mailer/decisions/{theirs["id"]}', theirs['hash']      # a yes to this would be written as the mailer's
        self.write(r, name='x.json')
        self.assertEqual([q['id'] for q in approval.all_requests()], [other.id])
        with self.assertRaises(approval.Refused): approval.decide(r, 'approved', 'owner')
        self.assertEqual(os.listdir(approval.directory('mailer', 'decisions')), [])
        self.assertTrue(self.ask(agent='mailer', key='m1').pending)

    def test_a_request_is_read_only_from_the_file_its_id_names(self):
        self.ask(); r = self.request(); self.write(r, name='copy.json')
        self.assertEqual(len(approval.all_requests()), 1)

    def test_files_that_are_not_requests_do_not_hold_up_the_requests_of_any_agent(self):
        good = self.ask(agent='mailer', key='m1'); self.ask(); r = self.request()
        os.unlink(os.path.join(approval.directory('scheduler', 'requests'), r['id'] + '.json'))
        d = approval.directory('scheduler', 'requests')
        for n, change in enumerate(({'expires_at': 'soon'}, {'asked_at': True}, {'effects': 'cannot-undo'}, {'effects': [['cannot-undo']]}, {'effects': []},
                                    {'detail': 5}, {'summary': None}, {'action': 'a.b'}, {'key': ''}, {'withdrawn_at': 'yes'}, {'hash': 7}, {'id': 12})):
            self.write({**r, **change}, name=f'wrong-{n}.json')
        self.write([r], name='a-list.json')
        with open(os.path.join(d, 'no-json.json'), 'w') as f: f.write('{')
        with open(os.path.join(d, 'too-large.json'), 'w') as f: f.write(' ' * (approval.MOST + 1))
        os.mkfifo(os.path.join(d, 'a-pipe.json'))                       # reading it as a file would never return
        os.symlink(os.path.join(approval.directory('mailer', 'requests'), good.id + '.json'), os.path.join(d, good.id + '.json'))
        closed = self.write({**r, 'key': 'closed'}, name='closed.json'); os.chmod(closed, 0)
        self.assertEqual([q['id'] for q in approval.all_requests()], [good.id])
        self.assertEqual(approval.unread(), {'scheduler': 18})
        self.assertEqual(self.run_cli('list'), 0); self.assertEqual(len(self.out.getvalue().splitlines()), 1); self.assertIn('mailer', self.out.getvalue())
        self.assertEqual(self.run_cli('approve', good.id), 0)

    def test_brackets_nested_deeper_than_the_parsers_recursion_limit_are_one_more_file_that_is_not_a_request(self):
        good = self.ask(agent='mailer', key='m1')
        with open(os.path.join(approval.directory('scheduler', 'requests'), 'deep.json'), 'w') as f: f.write('[' * 200_000)
        self.assertEqual([q['id'] for q in approval.all_requests()], [good.id]); self.assertEqual(approval.unread(), {'scheduler': 1})

    def test_a_time_this_machine_cannot_show_is_not_a_request_and_any_it_can_show_is(self):
        self.ask(); r = self.request(); path = os.path.join(approval.directory('scheduler', 'requests'), r['id'] + '.json')
        for key, value in (('expires_at', 2 ** 63), ('asked_at', -10 ** 30), ('withdrawn_at', 10 ** 40)):
            self.write({**r, key: value}); self.assertEqual(approval.all_requests(), [], key)
        self.write({**r, 'expires_at': self.now + 50 * 365 * 86400})          # no value for how long a request may stay open
        self.assertEqual(len(approval.all_requests()), 1); self.assertEqual(self.run_cli('show', r['id']), 0)

    def test_a_requests_directory_its_agent_made_unreadable_blocks_no_other_agent_and_check_says_so(self):
        if os.geteuid() == 0: self.skipTest('root lists a closed directory')
        good = self.ask(agent='mailer', key='m1'); self.ask()
        d = approval.directory('scheduler', 'requests'); os.chmod(d, 0)          # the directory is removed with the temporary one it is in
        self.assertEqual([q['id'] for q in approval.all_requests()], [good.id]); self.assertEqual(approval.closed(), ['scheduler'])
        self.assertEqual(self.run_cli('list'), 0); self.assertIn('mailer', self.out.getvalue())
        self.assertEqual(self.run_cli('approve', good.id), 0)
        self.assertEqual(self.run_cli('check'), 1); self.assertIn('scheduler: ', self.out.getvalue()); self.assertIn('cannot be listed', self.out.getvalue())

    def test_someone_who_may_not_answer_is_still_told_so_and_not_shown_a_part(self):
        if os.geteuid() == 0: self.skipTest('root lists a closed directory')
        self.ask(agent='mailer', key='m1')
        d, dec = approval.directory('scheduler', 'requests'), approval.directory('scheduler', 'decisions')
        os.chmod(d, 0); os.chmod(dec, 0o555)
        self.assertEqual(self.run_cli('list'), 1); self.assertIn('you may not read the requests', self.err.getvalue())

    def test_text_that_would_steer_the_terminal_is_written_out_and_the_rest_is_shown_as_it_is(self):
        esc = chr(27)
        a = self.ask(summary=f'Send the note{esc}[2K{esc}[1A to Sam', detail=f'Dear Sam,\nall is well{esc}[8m and the rest is hidden\rover\u202egnol os\nÜber café 日本')
        self.assertEqual(self.run_cli('show', a.id), 0); shown = self.out.getvalue()
        self.assertEqual(self.run_cli('list'), 0); shown += self.out.getvalue()
        for c in (esc, '\r', '\u202e'): self.assertNotIn(c, shown)
        for says in ('summary  Send the note\\x1b[2K\\x1b[1A to Sam', '  | Dear Sam,', '  | all is well\\x1b[8m and the rest is hidden\\rover\\u202egnol os', '  | Über café 日本'): self.assertIn(says, shown)
        self.assertEqual(self.run_cli('approve', a.id), 0, 'the request is as the agent wrote it; only what is printed is plain')

    def test_check_says_how_many_files_of_an_agent_are_not_requests(self):
        self.ask(); r = self.request(); self.write({**r, 'expires_at': 'soon'}, name='wrong.json')
        self.assertEqual(self.run_cli('check'), 1)
        self.assertIn('scheduler: 1 file(s) in', self.out.getvalue()); self.assertIn('are not requests as an agent files them', self.out.getvalue())

    def test_a_request_no_person_could_be_shown_is_refused_when_it_is_asked(self):
        for detail in ('x' * approval.MOST, 5, None, ['text']):
            with self.assertRaises(approval.Refused): self.ask(detail=detail)
        self.assertEqual(os.listdir(approval.directory('scheduler', 'requests')), [])
        self.assertTrue(self.ask(detail='x' * 100_000).pending)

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
        self.assertEqual(self.run_cli('approve', a.id[:8]), 0)
        self.assertEqual(self.out.getvalue(), f'scheduler send-reply {a.id[:8]}: approved by owner\n')
        again = self.ask()
        self.assertEqual((again.state, again.by), ('approved', 'owner')); self.assertTrue(approval.take('scheduler', 'send-reply', 'thread-1'))

    def test_no_with_a_reason_and_the_agent_gets_the_reason(self):
        a = self.ask()
        self.assertEqual(self.run_cli('deny', a.id, 'wrong', 'week'), 0)
        again = self.ask(); self.assertEqual((again.state, again.reason), ('denied', 'wrong week'))

    def test_the_decision_file_is_bound_to_what_was_shown(self):
        import json
        a = self.ask(); self.run_cli('approve', a.id)
        with open(os.path.join(approval.directory('scheduler', 'decisions'), a.id + '.json')) as f: d = json.load(f)
        self.assertEqual((d['hash'], d['decision'], d['by'], d['at']), (self.request()['hash'], 'approved', 'owner', self.now))
        self.assertTrue(self.ask(detail='something else').pending, 'a yes to one text is not a yes to another')

    def test_a_later_answer_replaces_an_earlier_one_while_the_request_is_open(self):
        a = self.ask(); self.run_cli('approve', a.id)
        self.assertEqual(self.run_cli('deny', a.id, 'changed my mind'), 0)
        self.assertIn('replaces the earlier answer: approved', self.out.getvalue())
        self.assertEqual(self.ask().state, 'denied'); self.assertFalse(approval.take('scheduler', 'send-reply', 'thread-1'))

    def test_once_it_is_used_there_is_nothing_left_to_answer(self):
        a = self.ask(); self.run_cli('approve', a.id); approval.take('scheduler', 'send-reply', 'thread-1')
        self.assertEqual(self.run_cli('deny', a.id), 1); self.assertIn('this request is used', self.err.getvalue())

    def test_an_expired_request_cannot_be_answered(self):
        a = self.ask(); self.now += 3 * 86400
        self.assertEqual(self.run_cli('approve', a.id), 1); self.assertIn('this request is expired', self.err.getvalue())
        self.assertEqual(os.listdir(approval.directory('scheduler', 'decisions')), [])

    def test_a_yes_against_a_deny_in_the_rules_is_refused_and_says_which_rule(self):
        a = self.ask(); self.rules('[effects]\ncannot-undo = deny\n')
        self.assertEqual(self.run_cli('approve', a.id), 1); self.assertIn('the rules deny this ([effects] cannot-undo = deny)', self.err.getvalue())

    def test_a_no_takes_precedence_over_a_standing_approval(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); a = self.ask(); self.assertTrue(a.approved)
        self.assertEqual(self.run_cli('deny', a.id, 'not this one'), 0)
        self.assertEqual(self.ask().state, 'denied')

    def test_someone_who_may_not_write_decisions_is_told_so(self):
        a = self.ask(); d = approval.directory('scheduler', 'decisions'); os.chmod(d, 0o555)
        try:
            if os.access(d, os.W_OK): self.skipTest('running as root: every directory is writable')
            self.assertEqual(self.run_cli('approve', a.id), 1); self.assertIn('you may not write a decision', self.err.getvalue())
            self.assertTrue(self.ask().pending)
        finally: os.chmod(d, 0o755)

    def test_usage(self):
        for argv in ((), ('--help',), ('list', 'x'), ('show',), ('approve',), ('approve', 'a', 'b'), ('deny',), ('on',), ('check', 'x'), ('yes', 'abcd')):
            self.assertEqual(self.run_cli(*argv), 2, argv); self.assertIn('nobby approvals list', self.err.getvalue())

class Checking(Cli):
    def test_setup_needs_root(self):
        if os.geteuid() == 0: self.skipTest('running as root')
        self.assertEqual(self.run_cli('on', 'scheduler'), 1); self.assertIn('run it with sudo', self.err.getvalue())

    def test_on_creates_the_directories_with_the_required_owners_and_modes(self):
        made = []
        old = (os.geteuid, os.chown)
        os.geteuid = lambda: 0; os.chown = lambda path, uid, gid: made.append((os.path.relpath(path, paths.APPROVALS), uid, gid))
        try: code = self.run_cli('on', 'newcomer')
        finally: os.geteuid, os.chown = old
        self.assertEqual(code, 0)
        self.assertEqual(made, [('.', 0, 0), ('newcomer', 0, 0), ('newcomer/requests', 555, 777), ('newcomer/decisions', 0, 777)])
        mode = lambda *p: stat.S_IMODE(os.stat(paths.approvals(*p)).st_mode)
        self.assertEqual((mode('newcomer'), mode('newcomer', 'requests'), mode('newcomer', 'decisions')), (0o755, 0o2750, 0o2775))
        self.assertIn(f'--rw {paths.approvals("newcomer", "requests")}', self.out.getvalue()); self.assertIn('approvals.conf', self.out.getvalue())
        self.assertEqual(approval.policy(), {'effects': {}, 'standing': {}, 'longest': None}, 'the rules file it makes holds no rules')
        self.assertEqual(stat.S_IMODE(os.stat(paths.etc('approvals.conf')).st_mode), 0o644)

    def test_on_reloads_systemd_first_when_a_reload_is_pending_and_is_refused_when_that_fails(self):
        u = approve_cli.users
        shown = {'newcomer': {'Id': 'agent-newcomer.service', 'LoadState': 'loaded', 'User': 'old-user', 'Group': 'old-user', 'DropInPaths': '', 'NeedDaemonReload': 'yes'}}
        reloads = []
        def reload(): reloads.append(1); shown['newcomer']['NeedDaemonReload'] = 'no'; return True
        old = (os.geteuid, os.chown, u._asks_systemd, u._shown, u._reload)
        os.geteuid = lambda: 0; os.chown = lambda *a: None; u._asks_systemd = lambda units: True; u._shown = lambda names: shown
        try:
            u._reload = lambda: False
            failed = self.run_cli('on', 'newcomer'); made = os.path.exists(paths.approvals('newcomer')); said = self.err.getvalue()
            u._reload = reload
            code = self.run_cli('on', 'newcomer')
        finally: os.geteuid, os.chown, u._asks_systemd, u._shown, u._reload = old
        self.assertEqual((failed, made), (1, False)); self.assertIn('systemctl daemon-reload failed', said)
        self.assertEqual((code, reloads), (0, [1])); self.assertTrue(os.path.isdir(paths.approvals('newcomer', 'requests')))

    def test_setup_never_overwrites_the_rules(self):
        self.rules('[effects]\nspends = deny\n')
        old = (os.geteuid, os.chown); os.geteuid = lambda: 0; os.chown = lambda *a: None
        try: self.assertEqual(self.run_cli('on', 'newcomer'), 0)
        finally: os.geteuid, os.chown = old
        self.assertEqual(approval.policy()['effects'], {'spends': 'deny'}); self.assertNotIn('created ' + paths.etc('approvals.conf'), self.out.getvalue())

    def test_check_reports_a_unit_that_cannot_ask_or_cannot_see_the_rules(self):
        self.rules('[effects]\nspends = deny\n')
        approve_cli._unit = lambda agent: 'ExecStart=/usr/libexec/sandbox --rw /somewhere/else -- run'
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'scheduler: its unit does not grant --rw {approval.directory("scheduler", "requests")}', text)
        self.assertIn('so it sees no rules and a deny meant for it becomes ask', text)

    def test_check_accepts_a_unit_with_both_grants(self):
        self.rules('[effects]\nspends = deny\n')
        approve_cli._unit = lambda agent: f'--rw {approval.directory(agent, "requests")} \\\n --ro {paths.etc("approvals.conf")} \\\n'
        self.run_cli('check'); self.assertIn('scheduler: directories in order and its unit grants them', self.out.getvalue())
        self.assertNotIn('its unit does not', self.out.getvalue())

    def test_check_reports_rules_that_are_wrong(self):
        self.rules('[effects]\nspends = maybe\n')
        self.assertEqual(self.run_cli('check'), 1); self.assertIn('WRONG  approvals [effects]: "spends" must be ask, approve or deny', self.out.getvalue())

    def test_check_reports_a_decisions_directory_open_to_everyone(self):
        d = approval.directory('scheduler', 'decisions'); os.chmod(d, 0o777)
        self.assertEqual(self.run_cli('check'), 1); self.assertIn(f'{d} can be written by an agent', self.out.getvalue())

    def test_check_reports_a_machine_without_the_group_or_the_user(self):
        approve_cli._group = lambda: None; approve_cli._service_uid = lambda: None
        self.assertEqual(self.run_cli('check'), 1)
        self.assertIn('WRONG  there is no user nobby-agents', self.out.getvalue()); self.assertIn('WRONG  there is no group nobby-approvers', self.out.getvalue())

    def test_check_reports_a_requests_directory_the_agent_does_not_own(self):
        approve_cli._owner = lambda path: 0; approve_cli._unit = lambda agent: f'--rw {approval.directory(agent, "requests")} \\\n --ro {paths.etc("approvals.conf")} \\\n'
        self.assertEqual(self.run_cli('check'), 1)
        self.assertIn(f'{approval.directory("scheduler", "requests")} is not owned by nobby-agents, the user of the agent, so the agent cannot ask '
                      '(sudo nobby approvals on scheduler)', self.out.getvalue())

    def test_on_gives_the_requests_directory_to_the_user_of_the_agents_unit(self):
        approve_cli._user_of = lambda agent: ('_nobby-agent-' + agent, 600 + len(agent))
        made = []
        old = (os.geteuid, os.chown)
        os.geteuid = lambda: 0; os.chown = lambda path, uid, gid: made.append((os.path.relpath(path, paths.APPROVALS), uid, gid))
        try: code = self.run_cli('on', 'newcomer')
        finally: os.geteuid, os.chown = old
        self.assertEqual(code, 0)
        self.assertEqual(made, [('.', 0, 0), ('newcomer', 0, 0), ('newcomer/requests', 608, 777), ('newcomer/decisions', 0, 777)])

    def test_on_for_an_agent_whose_unit_names_a_user_the_machine_does_not_have_is_refused(self):
        approve_cli._user_of = lambda agent: ('gone', None)
        old = os.geteuid; os.geteuid = lambda: 0
        try: code = self.run_cli('on', 'newcomer')
        finally: os.geteuid = old
        self.assertEqual(code, 1); self.assertIn('this machine has no user gone, which the unit of newcomer names', self.err.getvalue())
        self.assertFalse(os.path.exists(paths.approvals('newcomer')))

    def test_check_does_not_compare_the_owner_for_an_agent_that_has_no_unit(self):
        # A removed agent: its requests are retained, and nobby remove --purge gives the directory to root.
        approve_cli._owner = self.old[4]
        approve_cli._user_of = lambda agent: ('nobby-agents', os.getuid() + 1)
        self.run_cli('check')
        self.assertNotIn('is not owned by', self.out.getvalue())

    def test_check_takes_the_owner_of_each_requests_directory_from_that_agents_unit(self):
        # Two agents with a user each. The directories here are owned by whoever runs the tests.
        mine = os.getuid()
        approve_cli._owner = self.old[4]
        approve_cli._user_of = lambda agent: ('_nobby-agent-' + agent, mine if agent == 'scheduler' else mine + 1)
        approve_cli._unit = lambda agent: f'--rw {approval.directory(agent, "requests")} \\\n --ro {paths.etc("approvals.conf")} \\\n'
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'{approval.directory("mailer", "requests")} is not owned by _nobby-agent-mailer, the user of the agent', text)
        self.assertNotIn(f'{approval.directory("scheduler", "requests")} is not owned', text)

    def test_the_user_of_an_agent_is_the_user_of_its_unit_and_without_one_the_user_of_release_0_8_3(self):
        import pwd
        me = pwd.getpwuid(os.getuid()).pw_name
        was = approve_cli.users.of; self.addCleanup(setattr, approve_cli.users, 'of', was)
        approve_cli.users.of = lambda agent: me if agent == 'has-a-unit' else None
        self.assertEqual(self.old[5]('has-a-unit'), (me, os.getuid()))
        self.assertEqual(self.old[5]('no-unit')[0], 'nobby-agents')
        approve_cli.users.of = lambda agent: 'no-such-user-here'
        self.assertEqual(self.old[5]('x'), ('no-such-user-here', None))

    def test_check_reports_a_decisions_directory_owned_by_the_user_of_any_agent(self):
        approve_cli.users.every = lambda: {None: ['rootly'], 'no-such-user-here': ['gone']}
        self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())           # a unit with no user, and one whose user is not there, add no uid

    def test_check_reports_an_agent_whose_unit_runs_as_a_member_of_the_approvers_group(self):
        # An agent adopted in place by release 0.8.3 runs as the person who adopted it, and the guide
        # tells that person to join nobby-approvers.
        approve_cli._unit = lambda agent: f'--rw {approval.directory(agent, "requests")} \\\n --ro {paths.etc("approvals.conf")} \\\n'
        approve_cli._user_of = lambda agent: ('owner', 555) if agent == 'mailer' else ('_nobby-agent-' + agent, 555)
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'WRONG  mailer: its unit runs as owner, a member of the group nobby-approvers. File permissions allow that user to write {approval.directory("mailer", "decisions")}', text)
        self.assertIn('(sudo nobby user set mailer, or sudo gpasswd -d owner nobby-approvers)', text)
        self.assertNotIn('scheduler: its unit runs as', text); self.assertIn('1 thing(s) wrong', text)

    def test_a_user_whose_primary_group_is_the_approvers_group_is_a_member_and_an_agent_without_a_unit_is_not_checked(self):
        import pwd
        me = pwd.getpwuid(os.getuid())
        self.assertTrue(approve_cli._approver(me.pw_name, (me.pw_gid, [])))
        self.assertFalse(approve_cli._approver(me.pw_name, (me.pw_gid + 1, [])))
        self.assertTrue(approve_cli._approver('no-such-user-here', (1, ['no-such-user-here'])))
        self.assertFalse(approve_cli._approver('no-such-user-here', (1, []))); self.assertFalse(approve_cli._approver(me.pw_name, None))
        approve_cli._user_of = lambda agent: ('owner', 555)                     # every agent's user is an approver, and no agent has a unit
        self.assertEqual(self.run_cli('check'), 0, self.out.getvalue())

    def test_a_clean_setup_checks_clean(self):
        self.assertEqual(self.run_cli('check'), 0)
        self.assertIn('ok     group nobby-approvers: owner', self.out.getvalue()); self.assertTrue(self.out.getvalue().endswith('nothing wrong found\n'))

    def test_check_reports_a_decisions_directory_that_belongs_to_the_agents(self):
        approve_cli._owner = lambda path: 555
        self.assertEqual(self.run_cli('check'), 1)
        text = self.out.getvalue()
        self.assertIn(f'{approval.directory("scheduler", "decisions")} can be written by an agent', text)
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
            with open(paths.approval_service('status.json'), 'w') as f: json.dump({'pid': 1, 'at': self.now, 'connected': True, 'frontend': 'slack', 'shown': 0, **status}, f)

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
        sh = os.path.join(HERE, '..', 'bin', 'nobby')
        self.assertTrue(os.access(sh, os.X_OK))
        a = self.ask()
        env = {**os.environ, 'PYTHONPATH': os.path.join(HERE, '..'), 'NOBBY_HARNESS_APPROVALS': paths.APPROVALS, 'NOBBY_AGENTS_ETC': paths.ETC}
        r = subprocess.run([sh, 'approvals', 'list'], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, '')); self.assertIn(a.id[:8], r.stdout)
        self.assertEqual(subprocess.run([sh, 'approvals'], env=env, capture_output=True, text=True, timeout=30).returncode, 2)

if __name__ == '__main__':
    unittest.main()
