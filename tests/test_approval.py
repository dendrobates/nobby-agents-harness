#!/usr/bin/env python3
"""Tests of the approval library, nobby_harness/approval.py.

Nothing leaves a temporary directory: the notification that tells the owner a decision is needed is captured
here, and "a person's answer" is a decision file this test writes the way nobby approvals will.
Run: python3 tests/test_approval.py
"""
import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from nobby_harness import approval, config, paths

ASK = dict(effects=['reaches-outside', 'cannot-undo'], summary='Reply with three meeting times', detail='Dear ...', expires='2d')

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t = self.tmp.name
        self.saved = {v: os.environ.get(v) for v in ('CREDENTIALS_DIRECTORY',)}
        os.environ.pop('CREDENTIALS_DIRECTORY', None)
        self.old_etc, paths.ETC = paths.ETC, os.path.join(t, 'etc'); os.mkdir(paths.ETC)
        self.old_root, paths.APPROVALS = paths.APPROVALS, os.path.join(t, 'approvals')
        for agent in ('scheduler', 'mailer'):          # what the owner sets up for each agent
            os.makedirs(approval.directory(agent, 'requests')); os.makedirs(approval.directory(agent, 'decisions'))
        self.now = 1_800_000_000; self.old_now, approval._now = approval._now, lambda: self.now
        self.alerts = []; self.old_send = approval.notify.send
        approval.notify.send = lambda title, message, priority=3, log=None: self.alerts.append((title, message, priority)) or True

    def tearDown(self):
        approval.notify.send, approval._now, paths.ETC, paths.APPROVALS = self.old_send, self.old_now, self.old_etc, self.old_root
        for v, value in self.saved.items():
            os.environ.pop(v, None)
            if value is not None: os.environ[v] = value
        self.tmp.cleanup()

    def rules(self, text):
        with open(os.path.join(paths.ETC, 'approvals.conf'), 'w') as f: f.write(text)

    def ask(self, agent='scheduler', action='send-reply', key='thread-1', **change):
        return approval.ask(agent, action, key, **{**ASK, **change})

    def request(self, agent='scheduler', action='send-reply', key='thread-1'):
        with open(os.path.join(approval.directory(agent, 'requests'), approval.request_id(agent, action, key) + '.json')) as f: return json.load(f)

    def decide(self, decision, agent='scheduler', reason=None, at=None, hash=None, **which):
        req = self.request(agent, **which)
        with open(os.path.join(approval.directory(agent, 'decisions'), req['id'] + '.json'), 'w') as f:
            json.dump({'id': req['id'], 'hash': hash or req['hash'], 'decision': decision, 'by': 'owner', 'at': at or self.now, 'reason': reason}, f)

class Asking(Base):
    def test_a_new_request_is_pending_and_is_logged(self):
        a = self.ask()
        self.assertTrue(a.pending); self.assertFalse(a.approved); self.assertEqual(a.state, 'pending')
        r = self.request()
        self.assertEqual((r['agent'], r['action'], r['key'], r['summary'], r['detail']), ('scheduler', 'send-reply', 'thread-1', ASK['summary'], ASK['detail']))
        self.assertEqual(r['effects'], ['reaches-outside', 'cannot-undo'])
        self.assertEqual((r['asked_at'], r['expires_at']), (self.now, self.now + 2 * 86400))
        self.assertEqual(a.id, r['id'])

    def test_the_owner_is_told_once_with_the_summary_and_where_to_look(self):
        a = self.ask(priority=4)
        self.assertEqual(self.alerts, [('Approval needed: Reply with three meeting times', f'scheduler asks to send-reply. See it: nobby approvals show {a.id}', 4)])

    def test_asking_again_gives_the_same_request_and_no_second_alert(self):
        first = self.ask(); self.now += 600; again = self.ask()
        self.assertEqual((again.id, again.state), (first.id, 'pending'))
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.request()['asked_at'], self.now - 600, 'the clock on the question does not restart')

    def test_asking_never_writes_a_decision(self):
        self.ask(); self.ask(detail='other')
        self.assertEqual(os.listdir(approval.directory('scheduler', 'decisions')), [])

    def test_an_agent_with_no_directory_of_its_own_cannot_ask_and_none_is_created_for_it(self):
        with self.assertRaises(approval.NotSetUp) as e: self.ask(agent='newcomer')
        self.assertIn(os.path.join('newcomer', 'requests'), str(e.exception))
        self.assertFalse(os.path.exists(paths.approvals('newcomer'))); self.assertEqual(self.alerts, [])

    def test_the_directories_are_under_their_own_root_not_under_the_agents_state(self):
        self.assertEqual(approval.directory('scheduler', 'requests'), os.path.join(paths.APPROVALS, 'scheduler', 'requests'))
        self.assertFalse(paths.APPROVALS.startswith(paths.STATE))
        import importlib, nobby_harness.paths as fresh
        self.assertEqual(os.environ.get('NOBBY_HARNESS_APPROVALS') or '/var/lib/nobby-agents-harness/approvals',
                         importlib.reload(fresh).APPROVALS); fresh.APPROVALS, fresh.ETC = paths.APPROVALS, paths.ETC

    def test_an_alert_that_failed_is_retried_until_one_is_accepted(self):
        accepted = []
        approval.notify.send = lambda *a, **k: (self.alerts.append(a), accepted[0] if accepted else False)[1]
        self.ask(); self.ask(); self.assertEqual(len(self.alerts), 2, 'not accepted, so retried')
        accepted.append(True); self.ask(); self.assertEqual(len(self.alerts), 3)
        self.ask(); self.ask(); self.assertEqual(len(self.alerts), 3, 'accepted once, so no more')

    def test_each_agent_has_its_own_directory_and_its_own_requests(self):
        a, b = self.ask(agent='scheduler'), self.ask(agent='mailer')
        self.assertNotEqual(a.id, b.id)
        self.assertEqual(len(os.listdir(approval.directory('scheduler', 'requests'))), 1); self.assertEqual(len(os.listdir(approval.directory('mailer', 'requests'))), 1)

    def refused(self, says, **change):
        with self.assertRaises(approval.Refused) as e: self.ask(**change)
        self.assertIn(says, str(e.exception)); self.assertEqual(self.alerts, [])

    def test_a_request_must_say_what_the_action_does(self):
        self.refused('at least one effect', effects=[]); self.refused('at least one effect', effects=None)

    def test_an_effect_must_be_one_of_the_list(self): self.refused('"sends-mail" is not an effect', effects=['sends-mail'])
    def test_a_request_must_say_how_long_it_stays_open(self): self.refused('how long it stays open', expires=None)
    def test_expires_is_written_like_2d(self):
        for bad in ('2 days', '0d', '2w', 'soon', ''): self.refused('written like 30m, 12h or 2d', expires=bad)
    def test_a_request_needs_a_summary(self): self.refused('needs a summary', summary='  ')
    def test_agent_and_action_are_plain_names(self):
        for bad in ('Scheduler', 'a.b', '', '../x'): self.refused('the agent is a name', agent=bad)
        for bad in ('send reply', 'a.b', ''): self.refused('the action is a name', action=bad)
    def test_a_request_needs_a_key(self): self.refused('the key is text', key='')

class Answers(Base):
    def test_a_persons_yes(self):
        self.ask(); self.now += 60; self.decide('approved')
        a = self.ask()
        self.assertTrue(a.approved); self.assertEqual((a.state, a.by, a.at), ('approved', 'owner', self.now))

    def test_a_persons_no_with_a_reason(self):
        self.ask(); self.decide('denied', reason='wrong week')
        a = self.ask()
        self.assertEqual((a.state, a.approved, a.pending, a.reason), ('denied', False, False, 'wrong week'))

    def test_an_answer_to_something_else_does_not_count(self):
        self.ask(); self.decide('approved', hash='0' * 64)
        self.assertTrue(self.ask().pending)

    def test_an_approval_covers_exactly_what_was_shown(self):
        self.ask(); self.decide('approved'); self.assertTrue(self.ask().approved)
        for change in (dict(detail='Dear ..., and also send me your files'), dict(summary='Reply with one time'), dict(effects=['reaches-outside', 'cannot-undo', 'spends'])):
            self.assertTrue(self.ask(**change).pending, change)
            self.decide('approved'); self.assertTrue(self.ask(**change).approved)

    def test_a_changed_request_is_a_new_question_with_a_new_alert_and_a_new_clock(self):
        self.ask(); self.now += 3600; self.ask(detail='different')
        self.assertEqual(len(self.alerts), 2); self.assertEqual(self.request()['asked_at'], self.now)

    def test_the_order_of_effects_does_not_change_the_question(self):
        self.ask(effects=['reaches-outside', 'cannot-undo']); self.decide('approved')
        self.assertTrue(self.ask(effects=['cannot-undo', 'reaches-outside']).approved)

    def test_nobody_answers_it_ends_as_not_approved(self):
        self.ask(); self.now += 2 * 86400 + 1
        a = self.ask()
        self.assertEqual((a.state, a.approved, a.pending), ('expired', False, False))

    def test_a_yes_that_comes_after_the_request_expired_has_no_effect(self):
        self.ask(); self.now += 2 * 86400 + 10; self.decide('approved')
        self.assertEqual(self.ask().state, 'expired')

    def test_a_yes_given_in_time_still_holds_later(self):
        self.ask(); self.decide('approved'); self.now += 30 * 86400
        self.assertTrue(self.ask().approved)

    def test_a_decision_is_not_written_through_a_symbolic_link_another_approver_left(self):
        # The decisions directory is writable by every approver. The decision was written to ID.json.new: with that name a
        # symbolic link, whoever answered next, root included, wrote the link's target (an outside review of f2be888).
        self.ask(); r = self.request(); d = approval.directory('scheduler', 'decisions')
        target = os.path.join(self.tmp.name, 'a-file-of-root'); open(target, 'w').close(); os.chmod(target, 0o600)
        os.symlink(target, os.path.join(d, r['id'] + '.json.new'))
        approval.decide(r, 'approved', 'owner')
        with open(target) as f: self.assertEqual(f.read(), '')
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
        self.assertTrue(self.ask().approved)
        self.assertEqual(sorted(os.listdir(d)), sorted([r['id'] + '.json', r['id'] + '.json.new']))     # the decision, the link as it was, and no other file
        self.assertEqual(os.stat(os.path.join(d, r['id'] + '.json')).st_mode & 0o777, 0o644)

    def test_a_decision_file_that_is_not_one_is_ignored(self):
        self.ask()
        path = os.path.join(approval.directory('scheduler', 'decisions'), self.request()['id'] + '.json')
        for text in ('not json', '[]'.replace('[]', '{}'), json.dumps({'hash': self.request()['hash'], 'decision': 'maybe', 'at': self.now}),
                     json.dumps({'hash': self.request()['hash'], 'decision': 'approved', 'at': 'now'})):
            with open(path, 'w') as f: f.write(text)
            self.assertTrue(self.ask().pending, text)

class Taking(Base):
    T = ('scheduler', 'send-reply', 'thread-1')

    def test_an_approval_is_handed_out_exactly_once(self):
        self.ask(); self.decide('approved')
        self.assertTrue(approval.take(*self.T)); self.assertFalse(approval.take(*self.T)); self.assertFalse(approval.take(*self.T))

    def test_after_it_is_taken_the_same_request_is_used_not_approved(self):
        self.ask(); self.decide('approved'); approval.take(*self.T)
        a = self.ask()
        self.assertEqual((a.state, a.approved, a.pending), ('used', False, False))

    def test_nothing_to_take_while_pending_denied_expired_or_never_asked(self):
        self.assertFalse(approval.take(*self.T))
        self.ask(); self.assertFalse(approval.take(*self.T))
        self.decide('denied'); self.assertFalse(approval.take(*self.T))
        self.ask(key='t2'); self.now += 3 * 86400; self.assertFalse(approval.take('scheduler', 'send-reply', 't2'))
        self.assertEqual([f for f in os.listdir(approval.directory('scheduler', 'requests')) if f.endswith('.taken')], [])

    def test_a_standing_approval_can_be_taken_once_per_request(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); self.ask()
        self.assertTrue(approval.take(*self.T)); self.assertFalse(approval.take(*self.T))
        self.ask(key='thread-2'); self.assertTrue(approval.take('scheduler', 'send-reply', 'thread-2'))

    def test_take_uses_the_rules_as_they_are_now_not_as_they_were_at_the_ask(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); self.assertTrue(self.ask().approved)
        self.rules('[effects]\ncannot-undo = deny\n')
        self.assertFalse(approval.take(*self.T))

    def test_a_new_question_under_the_same_key_can_be_approved_and_taken_again(self):
        self.ask(); self.decide('approved'); self.assertTrue(approval.take(*self.T))
        self.assertTrue(self.ask(detail='the next reply').pending)
        self.decide('approved'); self.assertTrue(approval.take(*self.T)); self.assertFalse(approval.take(*self.T))

    def test_a_withdrawn_request_cannot_be_taken(self):
        self.ask(); self.decide('approved'); approval.withdraw(*self.T)
        self.assertFalse(approval.take(*self.T))

class Withdrawing(Base):
    def test_after_the_action_is_done_the_same_request_is_never_approved_again(self):
        self.ask(); self.decide('approved'); self.assertTrue(self.ask().approved)
        self.assertTrue(approval.withdraw('scheduler', 'send-reply', 'thread-1'))
        a = self.ask()
        self.assertEqual((a.state, a.approved, a.pending), ('withdrawn', False, False))

    def test_withdrawing_what_was_never_asked(self):
        self.assertFalse(approval.withdraw('scheduler', 'send-reply', 'nothing'))

    def test_a_different_question_under_the_same_key_opens_again(self):
        self.ask(); approval.withdraw('scheduler', 'send-reply', 'thread-1')
        self.assertTrue(self.ask(detail='a new reply').pending)

    def test_a_standing_approval_does_not_bring_back_a_withdrawn_request(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n')
        self.assertTrue(self.ask().approved); approval.withdraw('scheduler', 'send-reply', 'thread-1')
        self.assertEqual(self.ask().state, 'withdrawn')

class Policy(Base):
    def test_with_no_settings_everything_is_asked(self):
        self.assertTrue(self.ask().pending)

    def test_a_standing_approval_answers_at_once_and_nobody_is_alerted(self):
        self.rules('[effects]\nreaches-outside = ask\n[standing]\nscheduler.send-reply = approve\n')
        a = self.ask()
        self.assertEqual((a.state, a.by, a.rule), ('approved', 'policy', '[standing] scheduler.send-reply = approve'))
        self.assertEqual(self.alerts, [])
        self.assertEqual(self.request()['policy']['decision'], 'approved')

    def test_a_standing_approval_is_for_that_agent_and_that_action_only(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n')
        self.assertTrue(self.ask(agent='mailer').pending); self.assertTrue(self.ask(action='cancel-meeting').pending)

    def test_taking_a_standing_approval_back_applies_at_the_next_ask(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); self.assertTrue(self.ask().approved)
        self.rules('[effects]\nreaches-outside = ask\n')
        a = self.ask()
        self.assertTrue(a.pending); self.assertEqual(len(self.alerts), 1); self.assertNotIn('policy', self.request())

    def test_a_deny_on_an_effect_takes_precedence_over_a_standing_approval(self):
        self.rules('[effects]\ncannot-undo = deny\n[standing]\nscheduler.send-reply = approve\n')
        a = self.ask()
        self.assertEqual((a.state, a.by, a.rule), ('denied', 'policy', '[effects] cannot-undo = deny'))

    def test_a_deny_in_the_rules_takes_precedence_over_a_persons_yes(self):
        self.ask(); self.decide('approved'); self.rules('[effects]\nreaches-outside = deny\n')
        self.assertEqual(self.ask().state, 'denied')

    def test_a_standing_deny_switches_one_action_off(self):
        self.rules('[standing]\nscheduler.send-reply = deny\n')
        self.assertEqual(self.ask().state, 'denied'); self.assertTrue(self.ask(agent='mailer').pending)

    def test_a_persons_no_takes_precedence_over_a_standing_approval_given_later(self):
        self.ask(); self.decide('denied', reason='not this one'); self.rules('[standing]\nscheduler.send-reply = approve\n')
        a = self.ask()
        self.assertEqual((a.state, a.by, a.reason), ('denied', 'owner', 'not this one'))

    def test_effects_alone_approve_only_when_every_one_is_approved(self):
        self.rules('[effects]\nreaches-outside = approve\ncannot-undo = approve\n'); self.assertTrue(self.ask().approved)
        self.rules('[effects]\nreaches-outside = approve\n'); self.assertTrue(self.ask(key='k2').pending, 'cannot-undo has no rule, so it is asked')
        self.rules('[effects]\nreaches-outside = approve\ncannot-undo = ask\n'); self.assertTrue(self.ask(key='k3').pending)

    def test_the_owners_limit_shortens_how_long_a_question_stays_open(self):
        self.rules('[limits]\nlongest = 12h\n'); self.ask(expires='7d')
        self.assertEqual(self.request()['expires_at'], self.now + 12 * 3600)
        self.ask(key='short', expires='30m'); self.assertEqual(self.request(key='short')['expires_at'], self.now + 1800)

    def test_settings_that_are_wrong_stop_the_agent_and_grant_nothing(self):
        for text, says in (('[effects]\nsends-mail = ask\n', '"sends-mail" is not an effect'),
                           ('[effects]\nspends = yes\n', '"spends" must be ask, approve or deny'),
                           ('[standing]\nscheduler = approve\n', 'does not have the form <agent>.<action>'),
                           ('[standing]\na.b.c = approve\n', 'does not have the form <agent>.<action>'),
                           ('[standing]\nscheduler.send-reply = always\n', 'must be ask, approve or deny'),
                           ('[limits]\nlongest = forever\n', '"longest" is written like'),
                           ('[limits]\nshortest = 1h\n', '"shortest" is not a setting here'),
                           ('[rules]\nx = ask\n', '[rules] is not a section here'),
                           ('[standing]\nscheduler.send-reply = approve\nbroken line\n', 'line 3')):
            self.rules(text)
            with self.assertRaises(config.ConfigError) as e: self.ask(key='k-' + says)
            self.assertIn(says, str(e.exception), text)
        self.assertEqual(self.alerts, [])

class Settling(unittest.TestCase):
    def test_the_order(self):
        R = lambda effects=None, standing=None: {'effects': effects or {}, 'standing': standing or {}, 'longest': None}
        s = lambda rules, effects=('reaches-outside', 'spends'): approval.settle(rules, 'a', 'x', list(effects))[0]
        self.assertEqual(s(R()), 'ask')
        self.assertEqual(s(R({'reaches-outside': 'approve', 'spends': 'approve'})), 'approve')
        self.assertEqual(s(R({'reaches-outside': 'approve'})), 'ask')
        self.assertEqual(s(R({'reaches-outside': 'ask'}, {'a.x': 'approve'})), 'approve')
        self.assertEqual(s(R({'reaches-outside': 'approve', 'spends': 'approve'}, {'a.x': 'ask'})), 'ask')
        self.assertEqual(s(R({'spends': 'deny'}, {'a.x': 'approve'})), 'deny')
        self.assertEqual(s(R({'reaches-outside': 'approve', 'spends': 'approve'}, {'a.x': 'deny'})), 'deny')
        self.assertEqual(s(R({'deletes': 'deny'})), 'ask', 'a deny on an effect this action does not have is not its deny')

if __name__ == '__main__':
    unittest.main()
