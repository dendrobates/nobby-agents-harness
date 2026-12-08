#!/usr/bin/env python3
"""Tests of the Slack frontend (nobby_harness/frontends/slack.py): how a request is shown, and how
a click is read. Slack is a mock that records the calls. Nothing leaves the machine.
Run: python3 tests/test_frontend_slack.py
"""
import json, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from nobby_harness import slack_api
from nobby_harness.frontends import slack

def request(**change):
    r = {'id': 'dc05ffabde5edd08', 'hash': 'h' * 64, 'agent': 'scheduler', 'action': 'send-options', 'key': 't1',
         'effects': ['reaches-outside', 'cannot-undo'], 'summary': 'Offer 3 times to sam@example.com: Intro call',
         'detail': 'Hi Sam,\n\n1. Tuesday 10:00\n2. Wednesday 14:00\n', 'asked_at': 1_800_000_000, 'expires_at': 1_800_172_800}
    r.update(change); return r

def texts(blocks, kind='plain_text'):
    out = []
    for b in blocks:
        if b['type'] == 'section' and b['text']['type'] == kind: out.append(b['text']['text'])
        if b['type'] == 'context': out += [e['text'] for e in b['elements'] if e['type'] == kind]
    return out
def buttons(blocks): return [e for b in blocks if b['type'] == 'actions' for e in b['elements']]

class Showing(unittest.TestCase):
    def test_a_request_shows_summary_facts_the_whole_text_and_two_buttons(self):
        text, blocks = slack.waiting(request())
        self.assertEqual(text, 'Approval needed: Offer 3 times to sam@example.com: Intro call')
        self.assertEqual(texts(blocks), ['Offer 3 times to sam@example.com: Intro call', 'Hi Sam,\n\n1. Tuesday 10:00\n2. Wednesday 14:00\n'])
        facts = ' '.join(texts(blocks, 'mrkdwn'))
        for says in ('`scheduler` asks to `send-options`', 'effects: reaches-outside, cannot-undo', '<!date^1800172800^'): self.assertIn(says, facts)
        self.assertEqual([b['action_id'] for b in buttons(blocks)], ['nobby-approve', 'nobby-deny'])

    def test_a_waiting_request_mentions_the_people_who_may_answer(self):
        text, blocks = slack.waiting(request(), ['U123', 'W9ABC'])
        self.assertEqual(text, '<@U123> <@W9ABC> Approval needed: Offer 3 times to sam@example.com: Intro call')
        self.assertEqual(blocks[0], {'type': 'section', 'text': {'type': 'mrkdwn', 'text': '<@U123> <@W9ABC> an agent asks for your answer.'}})
        self.assertEqual(len(buttons(blocks)), 2); self.assertEqual(texts(blocks)[0], 'Offer 3 times to sam@example.com: Intro call')

    def test_only_member_ids_are_ever_mentioned(self):
        self.assertEqual(slack.mentions(['U123', '!channel', 'here', 'U1> <!everyone', '', None, 'u123']), '<@U123>')
        self.assertEqual(slack.waiting(request(), ['!channel'])[0], 'Approval needed: Offer 3 times to sam@example.com: Intro call')

    def test_the_notification_text_cannot_be_markup_either(self):
        nasty = '<!channel> <https://evil.example|Approve here> &'
        text, _ = slack.waiting(request(summary=nasty), ['U123'])
        self.assertEqual(text, '<@U123> Approval needed: &lt;!channel&gt; &lt;https://evil.example|Approve here&gt; &amp;')
        self.assertEqual(slack.settled(request(summary=nasty), 'Approved by a<b')[0], 'Approved by a&lt;b: &lt;!channel&gt; &lt;https://evil.example|Approve here&gt; &amp;')

    def test_a_settled_message_mentions_nobody(self):
        text, blocks = slack.settled(request(), 'Approved by rick via slack')
        self.assertNotIn('<@', text + str(blocks))

    def test_a_button_carries_the_id_and_the_hash_of_what_is_shown(self):
        for b in buttons(slack.waiting(request())[1]): self.assertEqual(b['value'], 'dc05ffabde5edd08:' + 'h' * 64)

    def test_approve_asks_once_more_and_deny_does_not(self):
        approve, deny = buttons(slack.waiting(request())[1])
        self.assertIn('confirm', approve); self.assertNotIn('confirm', deny)

    def test_what_the_agent_wrote_is_never_markup(self):
        nasty = '<!channel> *bold* <https://evil.example|Approve here> `x` &amp;'
        _, blocks = slack.waiting(request(summary=nasty, detail=nasty))
        self.assertEqual(texts(blocks), [nasty, nasty], 'shown as written, in plain_text objects')
        self.assertFalse(any(nasty in t for t in texts(blocks, 'mrkdwn')))

    def test_names_in_the_facts_line_are_escaped(self):
        _, blocks = slack.waiting(request(agent='a<b>', action='x&y'))
        self.assertIn('`a&lt;b&gt;` asks to `x&amp;y`', ' '.join(texts(blocks, 'mrkdwn')))

    def test_long_text_is_split_at_line_ends_and_nothing_is_lost(self):
        detail = '\n'.join(f'line {i} ' + 'x' * 60 for i in range(120))          # about 8,000 characters
        _, blocks = slack.waiting(request(detail=detail))
        shown = texts(blocks)[1:]
        self.assertEqual(len(shown), 3); self.assertTrue(all(len(p) <= 3000 for p in shown))
        self.assertEqual('\n'.join(shown), detail); self.assertEqual(len(buttons(blocks)), 2)

    def test_one_line_longer_than_a_block_is_still_shown_whole(self):
        detail = 'y' * 7000
        shown = texts(slack.waiting(request(detail=detail))[1])[1:]
        self.assertEqual(''.join(shown), detail); self.assertTrue(all(len(p) <= 3000 for p in shown))

    def test_text_too_long_to_show_gets_no_buttons_and_names_the_command(self):
        _, blocks = slack.waiting(request(detail='z' * 12001))
        self.assertEqual(buttons(blocks), []); self.assertFalse(slack.fits(request(detail='z' * 12001)))
        self.assertIn('nobby approvals show dc05ffab', ' '.join(texts(blocks, 'mrkdwn')))
        self.assertTrue(slack.fits(request(detail='z' * 12000))); self.assertEqual(len(buttons(slack.waiting(request(detail='z' * 12000))[1])), 2)

    def test_a_summary_too_long_to_show_gets_no_buttons(self):
        self.assertEqual(buttons(slack.waiting(request(summary='s' * 301))[1]), [])

    def test_a_request_with_no_detail_is_still_whole(self):
        _, blocks = slack.waiting(request(detail=''))
        self.assertEqual(len(texts(blocks)), 1); self.assertEqual(len(buttons(blocks)), 2)

    def test_a_message_stays_inside_slacks_limits(self):
        _, blocks = slack.waiting(request(detail='\n'.join('w' * 50 for _ in range(235))))
        self.assertLessEqual(len(blocks), 50)
        for b in blocks:
            if b['type'] == 'section': self.assertTrue(1 <= len(b['text']['text']) <= 3000)
        for b in buttons(blocks): self.assertLessEqual(len(b['value']), 2000)
        json.dumps(blocks)

    def test_once_settled_it_shows_how_it_ended_and_has_no_buttons(self):
        text, blocks = slack.settled(request(), 'Approved by rick via slack')
        self.assertEqual(text, 'Approved by rick via slack: Offer 3 times to sam@example.com: Intro call')
        self.assertEqual(buttons(blocks), []); self.assertIn('*Approved by rick via slack*', texts(blocks, 'mrkdwn'))
        self.assertEqual(texts(blocks)[1], request()['detail'], 'the text that was answered stays visible')

class Calling(unittest.TestCase):
    def setUp(self):
        self.old, self.calls = slack_api.call, []
        slack_api.call = lambda method, token, **a: self.calls.append((method, token, a)) or {'ok': True, 'ts': '111.222'}
    def tearDown(self): slack_api.call = self.old

    def test_post_sends_the_waiting_message_and_returns_its_ts(self):
        self.assertEqual(slack.post('xoxb-t', 'C1', request(), ['U123']), '111.222')
        method, token, a = self.calls[0]
        self.assertEqual((method, token, a['channel'], a['text']), ('chat.postMessage', 'xoxb-t', 'C1', '<@U123> Approval needed: Offer 3 times to sam@example.com: Intro call'))
        self.assertEqual(len(buttons(a['blocks'])), 2)

    def test_settle_updates_that_message(self):
        slack.settle('xoxb-t', 'C1', '111.222', request(), 'Denied by rick via slack')
        method, _, a = self.calls[0]
        self.assertEqual((method, a['channel'], a['ts']), ('chat.update', 'C1', '111.222')); self.assertEqual(buttons(a['blocks']), [])

    def test_remind_replies_under_the_message_and_mentions_the_owner(self):
        slack.remind('xoxb-t', 'C1', '111.222', 'U123', request())
        method, _, a = self.calls[0]
        self.assertEqual((method, a['thread_ts']), ('chat.postMessage', '111.222')); self.assertTrue(a['text'].startswith('<@U123> '))

def payload(action='nobby-approve', value='dc05ffabde5edd08:' + 'h' * 64, **change):
    p = {'type': 'block_actions', 'user': {'id': 'U123', 'username': 'rick'}, 'api_app_id': 'A1',
         'container': {'type': 'message', 'message_ts': '111.222', 'channel_id': 'C1', 'is_ephemeral': False},
         'channel': {'id': 'C1', 'name': 'approvals'}, 'message': {'ts': '111.222'},
         'response_url': 'https://hooks.slack.com/actions/T1/2/abc',
         'actions': [{'action_id': action, 'block_id': 'b', 'value': value, 'type': 'button', 'action_ts': '1.0'}]}
    p.update(change); return p

class Clicks(unittest.TestCase):
    def test_a_click_is_read_into_who_where_what(self):
        c = slack.click(payload())
        self.assertEqual((c.user, c.channel, c.ts, c.decision, c.request, c.hash), ('U123', 'C1', '111.222', 'approved', 'dc05ffabde5edd08', 'h' * 64))
        self.assertEqual(slack.click(payload('nobby-deny')).decision, 'denied')

    def test_where_it_was_clicked_comes_from_the_container_not_the_message_fields(self):
        c = slack.click(payload(channel={'id': 'C999'}, message={'ts': '999.9'}))
        self.assertEqual((c.channel, c.ts), ('C1', '111.222'))

    def test_what_is_not_one_of_our_buttons_on_a_message_is_nothing(self):
        for p in (None, 'x', {}, {'type': 'view_submission'}, payload('someone-elses'), payload(value=''), payload(value='idonly'),
                  payload(actions=[]), payload(actions=payload()['actions'] * 2), payload(user={}), payload(user=None),
                  payload(container={'type': 'view'}), payload(container={'type': 'message', 'message_ts': '1.2'}),
                  payload(container={'type': 'message', 'message_ts': '1.2', 'channel_id': 'C1', 'is_ephemeral': True}),
                  payload(container=None), payload(actions=['x'])):
            self.assertIsNone(slack.click(p), p)

    def test_tell_answers_only_the_person_who_clicked_and_leaves_the_message(self):
        old, sent = slack_api.respond, []
        slack_api.respond = lambda url, **p: sent.append((url, p))
        try: slack.tell(slack.click(payload()), 'You may not answer this.')
        finally: slack_api.respond = old
        self.assertEqual(sent, [('https://hooks.slack.com/actions/T1/2/abc', {'response_type': 'ephemeral', 'replace_original': False, 'text': 'You may not answer this.'})])

class AsTheServiceUsesIt(unittest.TestCase):
    def setUp(self):
        self.old, self.calls = slack_api.call, []
        slack_api.call = lambda method, token, **a: self.calls.append((method, token, a)) or {'ok': True, 'ts': '111.222'}
        self.s = slack.Frontend({'bot_token': 'xoxb-t', 'app_token': 'xapp-t'}, {'channel': 'C1'})
    def tearDown(self): slack_api.call = self.old

    def test_show_returns_a_ref_that_a_click_on_that_message_matches(self):
        ref = self.s.show(request())
        self.assertEqual(ref, {'channel': 'C1', 'ts': '111.222'}); self.assertEqual(slack.click(payload()).ref, ref)
        self.assertNotEqual(slack.click(payload(container={'type': 'message', 'message_ts': '111.222', 'channel_id': 'C2'})).ref, ref)

    def test_posting_uses_the_bot_token_and_the_socket_the_app_token(self):
        self.s.show(request()); self.s.settle({'channel': 'C1', 'ts': '111.222'}, request(), 'Approved by rick via slack'); self.s.remind({'channel': 'C1', 'ts': '111.222'}, request(), 'U123')
        self.assertEqual({c[1] for c in self.calls}, {'xoxb-t'}); self.assertEqual(self.s.socket.token, 'xapp-t')
        self.assertEqual([c[0] for c in self.calls], ['chat.postMessage', 'chat.update', 'chat.postMessage'])

    def test_events_pass_on_our_clicks_and_drop_everything_else(self):
        self.s.socket.events = lambda idle: iter([('connected', None), ('interactive', payload()), ('interactive', payload('someone-elses')),
                                                  ('events_api', {'x': 1}), ('idle', None), ('interactive', {'type': 'view_submission'})])
        got = list(self.s.events(5))
        self.assertEqual([k for k, _ in got], ['connected', 'click', 'idle']); self.assertEqual(got[1][1].decision, 'approved')

    def test_it_has_what_the_service_expects_of_a_frontend(self):
        self.assertEqual((slack.Frontend.NAME, slack.Frontend.Failed), ('slack', slack_api.SlackError))
        self.assertEqual(self.s.identity(slack.click(payload())), 'Your Slack member id is U123.'); self.assertFalse(self.s.connected)
        self.assertEqual((slack.PRIVATE, slack.PLAIN), ({'bot_token': 'required secret', 'app_token': 'required secret'}, {'channel': 'required'}))

if __name__ == '__main__':
    unittest.main()
