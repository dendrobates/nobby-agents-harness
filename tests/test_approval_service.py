#!/usr/bin/env python3
"""Tests of the approval service (nobby_harness/approval_service.py) with a mock frontend.

Requests are filed the way an agent files them, in a temporary directory; the frontend records what
it was asked to show and passes the service the clicks a test makes. Nothing leaves the machine.
Run: python3 tests/test_approval_service.py
"""
import json, os, stat, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_approval import Base
from nobby_harness import approval, approval_service, config, paths

class Down(Exception): pass

class Click:
    def __init__(self, user, ref, decision, request, hash): self.user, self.ref, self.decision, self.request, self.hash = user, ref, decision, request, hash

class Frontend:
    NAME, Failed = 'test', Down
    def __init__(self): self.posted, self.settled, self.reminded, self.told, self.down, self.connected, self.n = [], [], [], [], False, True, 0
    def _up(self):
        if self.down: raise Down('the frontend is away')
    def show(self, req, people=()): self._up(); self.n += 1; self.posted.append((self.n, req['id'], req['detail'])); self.addressed = list(people); return {'channel': 'C1', 'ts': str(self.n)}
    def settle(self, ref, req, line): self._up(); self.settled.append((ref['ts'], req['detail'], line))
    def remind(self, ref, req, person): self._up(); self.reminded.append((ref['ts'], person))
    def tell(self, click, text): self._up(); self.told.append(text)
    def identity(self, click): return f'Your id is {click.user}.'

class Svc(Base):
    def setUp(self):
        super().setUp()
        self.old_env = os.environ.get('NOBBY_HARNESS_APPROVAL_SERVICE'); os.environ['NOBBY_HARNESS_APPROVAL_SERVICE'] = os.path.join(self.tmp.name, 'service')
        os.makedirs(paths.approval_service())
        self.frontend, self.logged = Frontend(), []
        self.svc = self.service()
    def tearDown(self):
        os.environ.pop('NOBBY_HARNESS_APPROVAL_SERVICE', None)
        if self.old_env is not None: os.environ['NOBBY_HARNESS_APPROVAL_SERVICE'] = self.old_env
        super().tearDown()
    def service(self, remind=6 * 3600):
        return approval_service.Service(self.frontend, {'rick': 'U1'}, remind, self.logged.append, now=lambda: self.now)
    def click(self, decision='approved', user='U1', ts='1', req=None, hash=None, channel='C1'):
        req = req or self.request()
        return self.svc.clicked(Click(user, {'channel': channel, 'ts': ts}, decision, req['id'], hash or req['hash']))
    def state(self): return self.ask().state

class Showing(Svc):
    def test_a_waiting_request_is_shown_once(self):
        self.ask(); self.svc.step(); self.svc.step()
        self.assertEqual(self.frontend.posted, [(1, self.request()['id'], self.request()['detail'])])

    def test_a_request_is_addressed_to_the_people_who_may_answer(self):
        self.ask(); self.svc.step(); self.assertEqual(self.frontend.addressed, ['U1'])

    def test_every_agents_waiting_request_is_shown(self):
        self.ask(); self.ask(agent='mailer', action='send-mail', key='m1'); self.svc.step()
        self.assertEqual(len(self.frontend.posted), 2)

    def test_a_request_the_rules_answer_is_never_shown(self):
        self.rules('[standing]\nscheduler.send-reply = approve\n'); self.ask(); self.svc.step()
        self.assertEqual(self.frontend.posted, [])

    def test_what_was_shown_is_remembered_across_a_restart(self):
        self.ask(); self.svc.step(); self.svc = self.service(); self.svc.step()
        self.assertEqual(len(self.frontend.posted), 1)
        self.assertEqual(stat.S_IMODE(os.stat(paths.approval_service('shown.json')).st_mode), 0o600)

    def test_a_record_that_cannot_be_read_stops_the_service_and_is_not_replaced(self):
        with open(paths.approval_service('shown.json'), 'w') as f: f.write('{broken')
        with self.assertRaises(SystemExit): self.service()
        with open(paths.approval_service('shown.json')) as f: self.assertEqual(f.read(), '{broken')

    def test_the_frontend_being_away_shows_it_later_and_is_left_alone_meanwhile(self):
        self.ask(); self.frontend.down = True; self.svc.step(); self.frontend.down = False
        self.svc.step(); self.assertEqual(self.frontend.posted, [], 'left alone for a while after a failure')
        self.now += 61; self.svc.step(); self.assertEqual(len(self.frontend.posted), 1)

class Settling(Svc):
    def test_an_answer_from_the_terminal_replaces_the_buttons(self):
        self.ask(); self.svc.step(); self.decide('approved'); self.svc.step(); self.svc.step()
        self.assertEqual(self.frontend.settled, [('1', self.request()['detail'], 'Approved by owner')])

    def test_each_way_a_request_ends_is_reported(self):
        self.ask(); self.svc.step(); self.decide('denied', reason='wrong week'); self.svc.step()
        self.ask(agent='mailer', action='a', key='k'); self.svc.step(); self.now += 3 * 86400; self.svc.step()
        self.assertEqual([s[2] for s in self.frontend.settled], ['Denied by owner: wrong week', 'Expired without an answer'])

    def test_withdrawn_used_and_a_rule_added_later(self):
        self.ask(); self.ask(agent='mailer', action='a', key='k'); self.ask(key='thread-2'); self.svc.step()
        approval.withdraw('mailer', 'a', 'k'); self.decide('approved'); approval.take('scheduler', 'send-reply', 'thread-1')
        self.rules('[effects]\ncannot-undo = deny\n'); self.svc.step()
        self.assertEqual(sorted(s[2] for s in self.frontend.settled),
                         ['Approved, and the agent has acted', 'Denied by your rules ([effects] cannot-undo = deny)', 'Withdrawn by the agent'])

    def test_a_request_the_agent_changed_retires_the_old_message_and_shows_the_new_one(self):
        self.ask(); self.svc.step(); self.ask(detail='a different email'); self.svc.step()
        self.assertEqual((self.frontend.settled[0][0], self.frontend.settled[0][2]), ('1', 'Replaced: the agent now asks for something different'))
        self.assertNotEqual(self.frontend.settled[0][1], 'a different email', 'the retired message keeps the text it showed')
        self.assertEqual(self.frontend.posted[1][2], 'a different email')

    def test_settling_waits_for_the_frontend_and_then_happens(self):
        self.ask(); self.svc.step(); self.decide('approved'); self.frontend.down = True; self.svc.step()
        self.frontend.down = False; self.now += 61; self.svc.step()
        self.assertEqual(len(self.frontend.settled), 1)

    def test_a_settled_record_is_forgotten_two_weeks_after_it_was_settled(self):
        self.ask(); self.ask(key='thread-2'); self.svc.step(); self.decide('approved'); self.svc.step()
        first, second = self.request()['id'], self.request(key='thread-2')['id']
        self.now += 15 * 86400; self.svc.step()                     # the second one expired meanwhile and is settled now
        self.assertEqual(list(self.svc.shown), [second]); self.assertEqual(self.svc.shown[second]['settled'], 'Expired without an answer')
        self.now += 15 * 86400; self.svc.step(); self.assertEqual(self.svc.shown, {})

class RecordAndRequest(Svc):
    """A record of shown.json and the request it was written for (docs/design/agent-removal.md): a request that is gone, and a
    request with the same ID that is another one, filed by an agent made later with the same name or filed again."""
    def gone(self, agent='scheduler'):
        """What nobby remove does with the agent's requests and decisions."""
        import shutil
        shutil.rmtree(paths.approvals(agent)); os.makedirs(approval.directory(agent, 'requests')); os.makedirs(approval.directory(agent, 'decisions'))
    def decisions(self): return os.listdir(approval.directory('scheduler', 'decisions'))

    def test_a_message_whose_request_is_gone_is_settled_as_no_longer_existing_and_its_record_is_forgotten(self):
        self.ask(); self.ask(agent='mailer', action='a', key='k'); self.svc.step()
        mine = str(next(n for n, id, _ in self.frontend.posted if id == self.request()['id']))            # the message of the scheduler's request
        self.gone(); self.svc.step()
        self.assertEqual([(s[0], s[2]) for s in self.frontend.settled], [(mine, 'The request no longer exists')])
        self.assertEqual(list(self.svc.shown), [self.request(agent='mailer', action='a', key='k')['id']])
        self.svc.step(); self.assertEqual(len(self.frontend.settled), 1)

    def test_that_settling_waits_for_the_frontend(self):
        self.ask(); self.svc.step(); id = self.request()['id']; self.gone(); self.frontend.down = True; self.svc.step()
        self.assertEqual((self.frontend.settled, self.svc.shown[id]['settled']), ([], None))
        self.frontend.down = False; self.now += 61; self.svc.step()
        self.assertEqual(([s[2] for s in self.frontend.settled], self.svc.shown), (['The request no longer exists'], {}))

    def test_the_same_request_of_an_agent_made_later_retires_the_earlier_message_and_is_shown(self):
        self.ask(); self.svc.step(); first = self.request()
        self.gone(); self.now += 3600; self.ask(); second = self.request()
        self.assertEqual((second['id'], second['hash']), (first['id'], first['hash'])); self.assertNotEqual(second['asked_at'], first['asked_at'])
        self.svc.step()
        self.assertEqual([(s[0], s[2]) for s in self.frontend.settled], [('1', 'Replaced: the agent now asks for something different')])
        self.assertEqual(([p[0] for p in self.frontend.posted], self.svc.shown[first['id']]['req']['asked_at']), ([1, 2], second['asked_at']))

    def test_a_click_on_the_earlier_message_does_not_decide_the_request_of_the_agent_made_later(self):
        self.ask(); self.svc.step()
        self.gone(); self.now += 3600; self.ask()                      # no step between: the record is still the earlier one
        self.assertIsNone(self.click('approved', ts='1'))
        self.assertEqual((self.decisions(), self.state()), ([], 'pending')); self.assertIn('out of date', self.frontend.told[-1])
        self.svc.step()
        self.assertEqual(self.click('approved', ts='2'), 'approved')                 # the message posted for the request that exists

    def test_a_request_filed_again_with_other_content_after_it_was_settled_is_shown(self):
        # Through release 0.8.6.1 the record stayed settled for 14 days and the new request was not posted (issue 111).
        self.ask(); self.svc.step(); self.decide('approved'); self.svc.step(); approval.take('scheduler', 'send-reply', 'thread-1'); self.svc.step()
        self.now += 3600; self.ask(detail='another email'); self.svc.step()
        self.assertEqual([p[2] for p in self.frontend.posted][1:], ['another email'])
        self.assertEqual(len(self.frontend.settled), 1)                              # the settled message is not settled a second time
        self.assertEqual(self.click('denied', ts='2'), 'denied')

class Reminding(Svc):
    def test_one_reminder_six_hours_before_it_closes(self):
        self.ask(); self.svc.step(); self.now += 2 * 86400 - 6 * 3600 - 60; self.svc.step()
        self.assertEqual(self.frontend.reminded, [])
        self.now += 120; self.svc.step(); self.svc.step()
        self.assertEqual(self.frontend.reminded, [('1', 'U1')])

    def test_no_reminder_for_a_request_open_less_than_twice_that(self):
        self.ask(expires='10h'); self.svc.step(); self.now += 5 * 3600; self.svc.step()
        self.assertEqual(self.frontend.reminded, [])

    def test_no_reminder_when_none_is_set_or_once_answered(self):
        self.svc = self.service(remind=None); self.ask(); self.svc.step(); self.now += 2 * 86400 - 3600; self.svc.step()
        self.assertEqual(self.frontend.reminded, [])
        self.svc = self.service(); self.decide('approved', at=self.now); self.svc.step(); self.assertEqual(self.frontend.reminded, [])

class Clicking(Svc):
    def setUp(self): super().setUp(); self.ask(); self.svc.step()

    def test_approve_writes_the_decision_and_the_agent_finds_it(self):
        self.assertEqual(self.click(), 'approved')
        a = self.ask(); self.assertEqual((a.state, a.by), ('approved', 'rick via test'))
        self.assertEqual(self.frontend.settled, [('1', self.request()['detail'], 'Approved by rick via test')])
        self.assertTrue(approval.take('scheduler', 'send-reply', 'thread-1'))

    def test_deny_writes_a_denial(self):
        self.assertEqual(self.click('denied'), 'denied'); self.assertEqual(self.state(), 'denied')

    def test_someone_not_on_the_list_changes_nothing_and_learns_their_id(self):
        self.assertIsNone(self.click(user='U9')); self.assertEqual(self.state(), 'pending')
        self.assertIn('not on the list', self.frontend.told[0]); self.assertIn('Your id is U9.', self.frontend.told[0])
        self.assertEqual(self.frontend.settled, [])

    def test_a_click_on_a_message_the_service_did_not_post_changes_nothing(self):
        # A button with the right id and hash, on some other message: what an agent holding a webhook could make.
        for where in ({'ts': '77'}, {'channel': 'C-alerts'}):
            self.assertIsNone(self.click(**where))
        self.assertEqual(self.state(), 'pending'); self.assertEqual(os.listdir(approval.directory('scheduler', 'decisions')), [])
        self.assertIn('not a request message this service posted', self.frontend.told[0])

    def test_a_click_for_a_request_never_shown_changes_nothing(self):
        other = self.ask(key='thread-2'); req = self.request(key='thread-2')
        self.assertIsNone(self.click(req=req, ts='1')); self.assertTrue(self.ask(key='thread-2').pending)

    def test_a_button_created_for_other_text_changes_nothing(self):
        self.assertIsNone(self.click(hash='f' * 64)); self.assertEqual(self.state(), 'pending')
        self.assertIn('out of date', self.frontend.told[0])

    def test_a_click_after_the_agent_changed_its_request_changes_nothing(self):
        old = self.request(); self.ask(detail='a different email')          # the service has not looked yet
        self.assertIsNone(self.click(req=old)); self.assertTrue(self.ask(detail='a different email').pending)

    def test_a_second_click_after_it_is_settled_changes_nothing(self):
        self.click(); self.assertIsNone(self.click('denied'))
        self.assertEqual(self.state(), 'approved'); self.assertIn('already settled: Approved by rick via test', self.frontend.told[0])

    def test_a_click_on_an_expired_request_is_refused_with_the_reason(self):
        self.now += 3 * 86400
        self.assertIsNone(self.click()); self.assertIn('this request is expired', self.frontend.told[0]); self.assertEqual(self.state(), 'expired')

    def test_a_yes_against_a_deny_in_the_rules_is_refused(self):
        self.rules('[effects]\ncannot-undo = deny\n')
        self.assertIsNone(self.click()); self.assertIn('the rules deny this', self.frontend.told[0])

    def test_a_decision_that_cannot_be_written_is_reported_and_nothing_is_marked(self):
        d = approval.directory('scheduler', 'decisions'); os.chmod(d, 0o555)
        try:
            if os.access(d, os.W_OK): self.skipTest('running as root: every directory is writable')
            self.assertIsNone(self.click()); self.assertIn('could not be recorded', self.frontend.told[0])
            self.assertEqual(self.frontend.settled, []); self.assertTrue(any('COULD NOT BE WRITTEN' in l for l in self.logged))
        finally: os.chmod(d, 0o755)

    def test_the_answer_is_recorded_even_if_the_message_cannot_be_updated_and_it_is_updated_later(self):
        self.frontend.down = True; self.assertEqual(self.click(), 'approved'); self.assertEqual(self.state(), 'approved')
        self.frontend.down = False; self.now += 61; self.svc.step()
        self.assertEqual([s[2] for s in self.frontend.settled], ['Approved by rick via test'])

class Running(Svc):
    def test_run_handles_clicks_at_once_and_polls_requests_on_every_event(self):
        self.ask(); req = self.request()
        def events(idle):
            yield 'connected', None
            yield 'click', Click('U1', {'channel': 'C1', 'ts': '1'}, 'approved', req['id'], req['hash'])
            self.ask(agent='mailer', action='a', key='k'); yield 'idle', None
        self.frontend.events = events; self.svc.run()
        self.assertEqual(self.state(), 'approved'); self.assertEqual(len(self.frontend.posted), 2)
        with open(paths.approval_service('status.json')) as f: status = json.load(f)
        self.assertEqual((status['connected'], status['frontend'], status['shown']), (True, 'test', 1))

class Settings(Svc):
    def setUp(self):
        super().setUp(); self.cred = os.path.join(self.tmp.name, 'cred'); os.mkdir(self.cred); os.environ['CREDENTIALS_DIRECTORY'] = self.cred
        self.plain('[service]\nremind = 6h\n\n[slack]\nchannel = C1\n\n[approvers]\nrick = U1\n'); self.private('[slack]\nbot_token = xoxb-1\napp_token = xapp-1\n')
    def plain(self, text):
        with open(os.path.join(paths.ETC, 'approval-service.conf'), 'w') as f: f.write(text)
    def private(self, text, name='approval-slack'):
        with open(os.path.join(self.cred, name), 'w') as f: f.write(text)

    def test_good_settings(self):
        module, private, plain, approvers, remind = approval_service.settings()
        self.assertEqual((module.Frontend.NAME, private['bot_token'], plain['channel'], approvers, remind), ('slack', 'xoxb-1', 'C1', {'rick': 'U1'}, 21600))

    def test_the_reminder_is_six_hours_unless_the_file_sets_another(self):
        self.plain('[slack]\nchannel = C1\n[approvers]\nrick = U1\n'); self.assertEqual(approval_service.settings()[4], 21600)
        self.plain('[service]\nremind = off\n[slack]\nchannel = C1\n[approvers]\nrick = U1\n'); self.assertIsNone(approval_service.settings()[4])
        self.plain('[service]\nremind = 90m\n[slack]\nchannel = C1\n[approvers]\nrick = U1\n'); self.assertEqual(approval_service.settings()[4], 5400)

    def test_what_is_wrong_is_reported_and_never_shows_a_token(self):
        cases = (('[slack]\nchannel = C1\n', None, 'nobody may answer'),
                 ('[slack]\nchannel = C1\n[approvers]\nrick = U1\nsam = U1\n', None, 'one id is listed for two logins'),
                 ('[approvers]\nrick = U1\n', None, 'exactly one frontend section'),
                 ('[pager]\nx = 1\n[approvers]\nrick = U1\n', None, 'no frontend called "pager"'),
                 ('[slack]\n[approvers]\nrick = U1\n', None, '"channel" is required'),
                 ('[service]\nremind = soon\n[slack]\nchannel = C1\n[approvers]\nrick = U1\n', None, 'remind is written like'),
                 (None, '[slack]\nbot_token = xoxb-1\n', '"app_token" is required'),
                 (None, '[other]\nbot_token = xoxb-1\n', 'no [slack] section'))
        for plain, private, says in cases:
            self.plain(plain or '[slack]\nchannel = C1\n[approvers]\nrick = U1\n'); self.private(private or '[slack]\nbot_token = xoxb-1\napp_token = xapp-1\n')
            with self.assertRaises((config.ConfigError, approval.Refused)) as c: approval_service.settings()
            self.assertIn(says, str(c.exception)); self.assertNotIn('xoxb-1', str(c.exception))

    def test_tokens_in_a_plain_file_are_not_accepted(self):
        os.remove(os.path.join(self.cred, 'approval-slack'))
        with open(os.path.join(paths.ETC, 'approval-slack.conf'), 'w') as f: f.write('[slack]\nbot_token = xoxb-1\napp_token = xapp-1\n')
        with self.assertRaises(config.ConfigError) as c: approval_service.settings()
        self.assertIn('secret "approval-slack" is not granted', str(c.exception))

    def test_main_reports_bad_settings_and_exits_2(self):
        import io, contextlib
        self.plain('[slack]\nchannel = C1\n'); err = io.StringIO()
        with contextlib.redirect_stderr(err): self.assertEqual(approval_service.main([]), 2)
        self.assertIn('approval-service: ', err.getvalue())

if __name__ == '__main__':
    unittest.main()
