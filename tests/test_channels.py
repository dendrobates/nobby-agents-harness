#!/usr/bin/env python3
"""Tests of the Slack and Pushover channels (nobby_harness/channels/).

Each channel is called the way notify.py calls it, against a server started here on 127.0.0.1.
Nothing leaves this machine. Run: python3 tests/test_channels.py
"""
import json, os, sys, unittest, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_notify import Server
from nobby_harness import config, notify

class Channel(unittest.TestCase):
    name = None
    def setUp(self):
        self.server = Server(); self.addCleanup(self.server.close)
        self.module = notify.channel(self.name)

    def send(self, settings, title='Disk full', message='87% used', priority=3):
        self.module.send(title, message, priority, config.check(settings, self.module.SETTINGS, 'notify', self.name))
        return self.server.got[-1]

    def fails(self, settings, says, **kw):
        with self.assertRaises(notify.Failed) as e: self.send(settings, **kw)
        self.assertEqual(str(e.exception), says)
        self.assertEqual(self.server.got, [])

class Slack(Channel):
    name = 'slack'
    def text(self, **kw):
        extra = kw.pop('extra', {})
        got = self.send({'webhook': self.server.url, **extra}, **kw)
        self.assertEqual(got['headers']['Content-Type'], 'application/json')
        payload = json.loads(got['body'])
        self.assertEqual(list(payload), ['text'])
        return payload['text']

    def test_title_in_bold_then_the_message(self):
        self.assertEqual(self.text(), '*Disk full*\n87% used')

    def test_high_and_urgent_say_so(self):
        self.assertEqual(self.text(priority=4), '*High: Disk full*\n87% used')
        self.assertEqual(self.text(priority=5), '*Urgent: Disk full*\n87% used')
        self.assertEqual(self.text(priority=1), '*Disk full*\n87% used')

    def test_no_message_is_just_the_title(self):
        self.assertEqual(self.text(message='  '), '*Disk full*')

    def test_slack_control_characters_are_escaped(self):
        self.assertEqual(self.text(title='a < b & c', message='<!channel> <https://x|y>'),
                         '*a &lt; b &amp; c*\n&lt;!channel&gt; &lt;https://x|y&gt;')

    def test_nobody_is_mentioned_without_the_setting(self):
        self.assertNotIn('<!here>', self.text(priority=5))

    def test_mention_from_that_priority_up(self):
        self.assertEqual(self.text(priority=4, extra={'mention_from': '5'}), '*High: Disk full*\n87% used')
        self.assertEqual(self.text(priority=5, extra={'mention_from': '5'}), '<!here> *Urgent: Disk full*\n87% used')
        self.assertTrue(self.text(priority=3, extra={'mention_from': '3'}).startswith('<!here> '))

    def test_mention_from_must_be_a_priority(self):
        for bad in ('urgent', '0', '6', '5.0'):
            self.fails({'webhook': self.server.url, 'mention_from': bad}, 'mention_from must be 1 to 5')

    def test_the_webhook_is_required_and_secret(self):
        with self.assertRaises(config.ConfigError): self.send({})
        self.assertEqual(config.shown({'webhook': 'https://x', 'mention_from': '5'}, self.module.SETTINGS),
                         {'webhook': '***', 'mention_from': '5'})

class Pushover(Channel):
    name = 'pushover'
    KEYS = {'token': 'app-token', 'user': 'user-key'}
    def setUp(self):
        super().setUp(); self.module.URL = self.server.url

    def form(self, extra=None, **kw):
        got = self.send({**self.KEYS, **(extra or {})}, **kw)
        self.assertEqual(got['headers']['Content-Type'], 'application/x-www-form-urlencoded')
        return dict(urllib.parse.parse_qsl(got['body'].decode('utf-8'), keep_blank_values=True))

    def test_the_real_address_is_pushovers_message_api(self):
        self.assertEqual(notify.channel('pushover').URL, 'https://api.pushover.net/1/messages.json')

    def test_the_fields_pushover_asks_for(self):
        self.assertEqual(self.form(), {'token': 'app-token', 'user': 'user-key', 'title': 'Disk full',
                                       'message': '87% used', 'priority': '0'})

    def test_priority_1_to_5_becomes_minus_2_to_1(self):
        self.assertEqual([self.form(priority=p)['priority'] for p in (1, 2, 3, 4, 5)], ['-2', '-1', '0', '1', '1'])

    def test_text_outside_ascii_and_line_breaks_survive(self):
        f = self.form(title='Café ✓', message='one\ntwo & three = 3')
        self.assertEqual((f['title'], f['message']), ('Café ✓', 'one\ntwo & three = 3'))

    def test_an_empty_message_sends_the_title_because_pushover_requires_one(self):
        self.assertEqual(self.form(message='')['message'], 'Disk full')

    def test_long_text_is_cut_to_pushovers_limits(self):
        f = self.form(title='t' * 300, message='m' * 2000)
        self.assertEqual((len(f['title']), len(f['message'])), (250, 1024))

    EMERGENCY = {'emergency_from': '5', 'retry': '60', 'expire': '1800'}

    def test_emergency_from_that_priority_up_with_retry_and_expire(self):
        f = self.form(self.EMERGENCY, priority=5)
        self.assertEqual((f['priority'], f['retry'], f['expire']), ('2', '60', '1800'))

    def test_below_emergency_from_nothing_changes(self):
        f = self.form(self.EMERGENCY, priority=4)
        self.assertEqual(f['priority'], '1'); self.assertNotIn('retry', f); self.assertNotIn('expire', f)

    def test_without_emergency_from_retry_and_expire_are_not_sent(self):
        f = self.form({'retry': '60', 'expire': '1800'}, priority=5)
        self.assertEqual(f['priority'], '1'); self.assertNotIn('retry', f)

    def test_emergency_needs_retry_and_expire_and_has_no_defaults(self):
        self.fails({**self.KEYS, 'emergency_from': '5'}, 'retry must be a number from 30 to 10800', priority=5)
        self.fails({**self.KEYS, 'emergency_from': '5', 'retry': '60'}, 'expire must be a number from 30 to 10800', priority=5)

    def test_pushovers_limits_on_retry_and_expire(self):
        self.fails({**self.KEYS, **self.EMERGENCY, 'retry': '29'}, 'retry must be a number from 30 to 10800', priority=5)
        self.fails({**self.KEYS, **self.EMERGENCY, 'expire': '10801'}, 'expire must be a number from 30 to 10800', priority=5)
        self.fails({**self.KEYS, **self.EMERGENCY, 'emergency_from': 'urgent'}, 'emergency_from must be a number from 1 to 5', priority=5)

    def test_token_and_user_are_required_and_secret(self):
        with self.assertRaises(config.ConfigError): self.send({'token': 'x'})
        shown = config.shown({**self.KEYS, **self.EMERGENCY}, self.module.SETTINGS)
        self.assertEqual((shown['token'], shown['user'], shown['retry']), ('***', '***', '60'))

class Rejected(unittest.TestCase):
    def test_an_error_answer_from_either_service_is_a_failure(self):
        s = Server(status=400); self.addCleanup(s.close)
        slack, pushover = notify.channel('slack'), notify.channel('pushover'); pushover.URL = s.url
        for call in (lambda: slack.send('T', 'M', 3, {'webhook': s.url}), lambda: pushover.send('T', 'M', 3, {'token': 'a', 'user': 'b'})):
            with self.assertRaises(notify.Failed) as e: call()
            self.assertEqual(str(e.exception), 'the service answered HTTP 400')

if __name__ == '__main__':
    unittest.main()
