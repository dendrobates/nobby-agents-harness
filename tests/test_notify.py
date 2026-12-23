#!/usr/bin/env python3
"""Tests of alert routing (nobby_harness/notify.py), the POST helper (post.py) and the ntfy channel.

Nothing leaves this machine: channels under test are small files written to a temporary directory,
and the ntfy channel talks to a server started here on 127.0.0.1.
Run: python3 tests/test_notify.py
"""
import http.server, io, json, os, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from nobby_harness import config, notify, paths, post

SECRET = 'https://example.invalid/hunter2-topic'

# A channel that records what it was given, and one for each way of failing.
RECORDS = '''
import json, os
SETTINGS = {'to': 'required secret', 'note': 'optional'}
def send(title, message, priority, settings):
    with open(os.environ['TEST_NOTIFY_LOG'], 'a') as f:
        f.write(json.dumps([%r, title, message, priority, settings]) + '\\n')
'''
FAILS = "from nobby_harness.notify import Failed\nSETTINGS = {'*': 'optional'}\ndef send(t, m, p, s): raise Failed('the service said no')\n"
CRASHES = "SETTINGS = {'*': 'optional secret'}\ndef send(t, m, p, s): raise RuntimeError('leaked ' + s['to'])\n"
NO_CONTRACT = "SETTINGS = {}\n"
SLOW = "import time\nSETTINGS = {}\ndef send(t, m, p, s): time.sleep(30)\n"

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.cred, self.added, self.sent = (os.path.join(t, n) for n in ('cred', 'channels', 'sent.log'))
        os.mkdir(self.cred); os.mkdir(self.added)
        self.saved = {v: os.environ.get(v) for v in ('CREDENTIALS_DIRECTORY', 'TEST_NOTIFY_LOG', 'NOBBY_NOTIFY', 'NOBBY_NTFY', 'NOBBY_NTFY_URL')}
        for v in self.saved: os.environ.pop(v, None)
        os.environ.update(CREDENTIALS_DIRECTORY=self.cred, TEST_NOTIFY_LOG=self.sent)
        self.old = (paths.CHANNELS, paths.ETC); paths.CHANNELS, paths.ETC = self.added, os.path.join(t, 'etc')
        for name, text in (('one', RECORDS % 'one'), ('two', RECORDS % 'two'), ('fails', FAILS), ('crashes', CRASHES), ('nocontract', NO_CONTRACT), ('slow', SLOW)):
            self.put(self.added, name + '.py', text)
        self.log = io.StringIO()

    def tearDown(self):
        paths.CHANNELS, paths.ETC = self.old
        for v, value in self.saved.items():
            os.environ.pop(v, None)
            if value is not None: os.environ[v] = value
        self.tmp.cleanup()

    def put(self, folder, name, text):
        with open(os.path.join(folder, name), 'w') as f: f.write(text)

    def settings(self, text): self.put(self.cred, 'notify', text)

    def send(self, title='T', message='M', priority=3):
        return notify.send(title, message, priority, log=self.log)

    def delivered(self):
        if not os.path.exists(self.sent): return []
        with open(self.sent) as f: return [json.loads(line) for line in f]

class Routing(Base):
    BOTH = '[routes]\ndefault = one\n4 = one two\n5 =\n[one]\nto = a\n[two]\nto = b\nnote = n\n'

    def test_default_route(self):
        self.settings(self.BOTH)
        self.assertTrue(self.send(priority=3))
        self.assertEqual(self.delivered(), [['one', 'T', 'M', 3, {'to': 'a'}]])

    def test_a_priority_with_its_own_line_fans_out(self):
        self.settings(self.BOTH)
        self.assertTrue(self.send(priority=4))
        got = {d[0]: d[4] for d in self.delivered()}
        self.assertEqual(got, {'one': {'to': 'a'}, 'two': {'to': 'b', 'note': 'n'}})

    def test_an_empty_route_sends_nothing_and_is_not_a_failure(self):
        self.settings(self.BOTH)
        self.assertTrue(self.send(priority=5))
        self.assertEqual(self.delivered(), []); self.assertEqual(self.log.getvalue(), '')

    def test_no_default_and_no_line_sends_nothing(self):
        self.settings('[routes]\n5 = one\n[one]\nto = a\n')
        self.assertTrue(self.send(priority=3)); self.assertEqual(self.delivered(), [])

    def test_a_channel_named_twice_gets_the_alert_once(self):
        self.settings('[routes]\ndefault = one one\n[one]\nto = a\n')
        self.send(); self.assertEqual(len(self.delivered()), 1)

    def test_priority_that_is_not_1_to_5_is_sent_as_3_and_noted(self):
        self.settings(self.BOTH)
        for bad in ('urgent', 9, '', None):
            self.assertTrue(self.send(priority=bad))
        self.assertEqual([d[3] for d in self.delivered()], [3, 3, 3, 3])
        self.assertIn('priority is not 1 to 5', self.log.getvalue())

    def test_priority_given_as_text_works(self):
        self.settings(self.BOTH)
        self.send(priority='4'); self.assertEqual(self.delivered()[0][3], 4)

class Failing(Base):
    def test_one_channel_failing_does_not_stop_the_others(self):
        self.settings('[routes]\ndefault = fails one\n[fails]\n[one]\nto = a\n')
        self.assertFalse(self.send(title='Disk full'))
        self.assertEqual([d[0] for d in self.delivered()], ['one'])
        self.assertEqual(self.log.getvalue(), 'notify: fails: "Disk full": the service said no\n')

    def test_an_unexpected_exception_is_recorded_by_type_only(self):
        self.settings(f'[routes]\ndefault = crashes one\n[crashes]\nto = {SECRET}\n[one]\nto = a\n')
        self.assertFalse(self.send())
        self.assertEqual(self.log.getvalue(), 'notify: crashes: "T": RuntimeError\n')
        self.assertEqual(len(self.delivered()), 1)

    def test_failures_are_reported_in_route_order(self):
        self.settings('[routes]\ndefault = absent fails\n[absent]\n[fails]\n')
        self.send()
        self.assertEqual([line.split(':')[1].strip() for line in self.log.getvalue().splitlines()], ['absent', 'fails'])

    def test_a_channel_that_does_not_answer_is_given_up_on_and_the_others_still_deliver(self):
        import time
        self.settings('[routes]\ndefault = slow one\n[slow]\n[one]\nto = a\n')
        old, notify.LIMIT = notify.LIMIT, 0.5
        try:
            start = time.monotonic(); ok = self.send(); took = time.monotonic() - start
        finally: notify.LIMIT = old
        self.assertFalse(ok); self.assertLess(took, 5)
        self.assertEqual(self.log.getvalue(), 'notify: slow: "T": no answer in 0.5 seconds\n')
        self.assertEqual(len(self.delivered()), 1)

    def test_the_limit_leaves_room_inside_the_30_seconds_agents_allow(self):
        from nobby_harness import post
        self.assertLess(post.TIMEOUT, notify.LIMIT); self.assertLess(notify.LIMIT, 30)

    def test_route_names_a_channel_with_no_section(self):
        self.settings('[routes]\ndefault = two one\n[one]\nto = a\n')
        self.assertFalse(self.send())
        self.assertIn('notify: two: "T": notify: no [two] section', self.log.getvalue())
        self.assertEqual(len(self.delivered()), 1)

    def test_route_names_a_channel_with_no_file(self):
        self.settings('[routes]\ndefault = absent one\n[absent]\n[one]\nto = a\n')
        self.assertFalse(self.send())
        self.assertIn('absent: "T": no channel file by that name is installed', self.log.getvalue())
        self.assertEqual(len(self.delivered()), 1)

    def test_a_file_without_the_contract_is_refused(self):
        self.settings('[routes]\ndefault = nocontract\n[nocontract]\n')
        self.assertFalse(self.send()); self.assertIn('does not follow the channel contract', self.log.getvalue())

    def test_a_channel_name_cannot_leave_the_directory(self):
        self.put(self.tmp.name, 'outside.py', RECORDS % 'outside')
        self.settings('[routes]\ndefault = ../outside\n')
        self.assertFalse(self.send()); self.assertEqual(self.delivered(), [])

    def test_a_setting_the_channel_does_not_accept(self):
        self.settings('[routes]\ndefault = one\n[one]\nto = a\ntoo = b\n')
        self.assertFalse(self.send()); self.assertIn('notify [one]: "too" is not a setting here', self.log.getvalue())

    def test_a_required_setting_missing(self):
        self.settings('[routes]\ndefault = one\n[one]\nnote = n\n')
        self.assertFalse(self.send()); self.assertIn('notify [one]: "to" is required', self.log.getvalue())

    def test_a_file_that_cannot_be_parsed_sends_nothing_and_says_so(self):
        self.settings('[routes]\ndefault = one\nthis line is wrong\n[one]\nto = a\n')
        self.assertFalse(self.send(title='Disk full'))
        self.assertEqual(self.log.getvalue(), 'notify: "Disk full" was not sent: secret "notify", line 3: not a "key = value" line\n')

    def test_no_routes_section(self):
        self.settings('[one]\nto = a\n')
        self.assertFalse(self.send()); self.assertIn('no [routes] section', self.log.getvalue())

    def test_a_route_key_that_is_not_a_priority(self):
        self.settings('[routes]\ndefault = one\nurgent = one\n[one]\nto = a\n')
        self.assertFalse(self.send()); self.assertIn('"urgent" is not a priority', self.log.getvalue())

    def test_no_settings_at_all(self):
        self.assertFalse(self.send()); self.assertIn('was not sent: no settings named "notify"', self.log.getvalue())

    def test_no_failure_line_ever_holds_a_setting_value(self):
        for text in (f'[routes]\ndefault = one\n[one]\nto = {SECRET}\ntoo = {SECRET}\n', f'[routes]\ndefault = crashes\n[crashes]\nto = {SECRET}\n',
                     f'[routes]\ndefault = one\n{SECRET}\n', f'[routes]\ndefault = fails\n[fails]\nto = {SECRET}\n'):
            self.settings(text); self.send()
        self.assertNotIn('hunter2', self.log.getvalue())

class Switches(Base):
    def test_off_sends_nothing_and_succeeds(self):
        self.settings('[routes]\ndefault = one\n[one]\nto = a\n')
        for var, value in (('NOBBY_NOTIFY', 'off'), ('NOBBY_NTFY', 'off'), ('NOBBY_NOTIFY', '0'), ('NOBBY_NTFY', 'False'), ('NOBBY_NOTIFY', 'no')):
            os.environ[var] = value
            self.assertTrue(self.send()); del os.environ[var]
        self.assertEqual(self.delivered(), [])

    def test_off_needs_no_settings(self):
        os.environ['NOBBY_NOTIFY'] = 'off'
        self.assertTrue(self.send()); self.assertEqual(self.log.getvalue(), '')

class Finding(Base):
    def test_a_shipped_channel_wins_over_an_added_one_of_the_same_name(self):
        self.put(self.added, 'ntfy.py', RECORDS % 'impostor')
        self.assertTrue(notify.channel('ntfy').__file__.startswith(notify.SHIPPED))

    def test_an_added_channel_is_found(self):
        self.assertTrue(notify.channel('one').__file__.startswith(self.added))

class Server:
    """A web server on 127.0.0.1 that records each POST and answers with `status`."""
    def __init__(self, status=200):
        got = self.got = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                got.append({'path': self.path, 'body': body, 'headers': {k: v for k, v in self.headers.items()},
                            'title_bytes': self.headers.get('Title', '').encode('latin-1')})
                self.send_response(status); self.send_header('Content-Length', '0'); self.end_headers()
            def log_message(self, *a): pass
        self.httpd = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.httpd.server_port}/hunter2-topic'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown(); self.httpd.server_close()

class Ntfy(Base):
    def serve(self, status=200):
        s = Server(status); self.addCleanup(s.close); return s

    def test_the_request_is_the_one_notify_sh_made(self):
        s = self.serve()
        self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {s.url}\n')
        self.assertTrue(self.send(title='Status update: Outlook save failed', message='line one\nline two', priority=4))
        got = s.got[0]
        self.assertEqual(got['path'], '/hunter2-topic')
        self.assertEqual(got['body'], b'line one\nline two')
        self.assertEqual(got['headers']['Title'], 'Status update: Outlook save failed')
        self.assertEqual(got['headers']['Priority'], '4')
        self.assertEqual(got['headers']['Content-Type'], 'application/x-www-form-urlencoded')

    def test_a_title_outside_ascii_goes_out_as_utf8(self):
        s = self.serve()
        self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {s.url}\n')
        self.send(title='Café ✓', message='ü')
        self.assertEqual(s.got[0]['title_bytes'], 'Café ✓'.encode('utf-8'))
        self.assertEqual(s.got[0]['body'], 'ü'.encode('utf-8'))

    def test_a_title_with_a_line_break_cannot_add_a_header(self):
        s = self.serve()
        self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {s.url}\n')
        self.assertTrue(self.send(title='one\r\nPriority: 5', priority=2))
        self.assertEqual(s.got[0]['headers']['Title'], 'one Priority: 5')
        self.assertEqual(s.got[0]['headers']['Priority'], '2')

    def test_only_the_old_ntfy_url_item_behaves_as_before(self):
        s = self.serve()
        self.put(self.cred, 'ntfy-url', s.url + '\n')
        self.assertTrue(self.send(title='T', message='M', priority=5))
        self.assertEqual((s.got[0]['body'], s.got[0]['headers']['Priority']), (b'M', '5'))

    def test_the_notify_item_wins_over_the_old_ntfy_url_item(self):
        s = self.serve()
        self.put(self.cred, 'ntfy-url', s.url)
        self.settings('[routes]\ndefault = one\n[one]\nto = a\n')
        self.send(); self.assertEqual(s.got, []); self.assertEqual(len(self.delivered()), 1)

    def test_a_broken_notify_item_does_not_fall_back_to_the_old_one(self):
        s = self.serve()
        self.put(self.cred, 'ntfy-url', s.url); self.settings('broken\n')
        self.assertFalse(self.send()); self.assertEqual(s.got, [])

    def test_nobby_ntfy_url_sends_everything_there(self):
        s = self.serve()
        self.settings('[routes]\ndefault = one\n[one]\nto = a\n')
        os.environ['NOBBY_NTFY_URL'] = s.url
        self.assertTrue(self.send()); self.assertEqual(len(s.got), 1); self.assertEqual(self.delivered(), [])

    def test_an_error_answer_is_a_failure_without_the_url(self):
        s = self.serve(status=403)
        self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {s.url}\n')
        self.assertFalse(self.send())
        self.assertEqual(self.log.getvalue(), 'notify: ntfy: "T": the service answered HTTP 403\n')

    def test_no_server_is_a_failure_without_the_url(self):
        s = Server(); url = s.url; s.close()
        self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {url}\n')
        self.assertFalse(self.send())
        self.assertIn('notify: ntfy: "T": could not connect', self.log.getvalue())
        self.assertNotIn('hunter2', self.log.getvalue()); self.assertNotIn('127.0.0.1', self.log.getvalue())

    def test_a_url_that_is_not_http_is_refused_without_showing_it(self):
        for url in ('file:///etc/hunter2', 'ftp://hunter2.example', 'hunter2'):
            self.settings(f'[routes]\ndefault = ntfy\n[ntfy]\nurl = {url}\n')
            self.assertFalse(self.send())
        self.assertIn('its URL is not an http or https URL', self.log.getvalue())
        self.assertNotIn('hunter2', self.log.getvalue())

    def test_no_answer_in_time(self):
        import socket
        quiet = socket.socket(); quiet.bind(('127.0.0.1', 0)); quiet.listen(1); self.addCleanup(quiet.close)
        with self.assertRaises(notify.Failed) as e:
            post.post(f'http://127.0.0.1:{quiet.getsockname()[1]}/hunter2', b'x', timeout=0.3)
        self.assertEqual(str(e.exception), 'no answer in 0.3 seconds')

    def test_a_redirect_is_a_failure_without_the_url_and_nothing_is_sent_to_the_host_it_names(self):
        other = self.serve()
        for status in (301, 302, 303, 307, 308):
            first = Raw(f'HTTP/1.1 {status} Moved\r\nLocation: {other.url}\r\nContent-Length: 0\r\n\r\n'.encode()); self.addCleanup(first.close)
            with self.assertRaises(notify.Failed) as e:
                post.read(first.url, b'x', {'Authorization': 'Bearer hunter2-token'}, timeout=5)
            self.assertEqual(str(e.exception), f'the service answered with a redirect (HTTP {status}), which is not followed')
            self.assertIn(b'Bearer hunter2-token', first.got[0])       # the request did reach the first server
        self.assertEqual(other.got, [])                                 # no POST, and no GET, which Server would answer 501 and not record

    def test_a_response_that_is_not_valid_http_is_a_failure_and_not_another_exception(self):
        for answer, kind in ((b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n64\r\nabc', 'IncompleteRead'), (b'hunter2 is not a status line\r\n\r\n', 'BadStatusLine')):
            s = Raw(answer); self.addCleanup(s.close)
            with self.assertRaises(notify.Failed) as e: post.read(s.url, b'x', timeout=5)
            self.assertEqual(str(e.exception), f'the request or the response was not valid HTTP ({kind})')
            self.assertIsNone(e.exception.__cause__); self.assertTrue(e.exception.__suppress_context__)

    def test_a_url_that_http_client_refuses_is_a_failure_without_the_url_in_the_message_or_the_traceback(self):
        import traceback
        with self.assertRaises(notify.Failed) as e: post.post('http://127.0.0.1:9/hunter2 topic', b'x', timeout=5)
        self.assertEqual(str(e.exception), 'the request or the response was not valid HTTP (InvalidURL)')
        self.assertNotIn('hunter2', ''.join(traceback.format_exception(e.exception)))

class Raw:
    """A listener on 127.0.0.1 that reads one request to its end, answers it with the given bytes and closes the
    connection. The whole request is read first: closing a socket that has unread data sends a reset, and the
    client would then report that and not the response."""
    def __init__(self, answer):
        import socket
        self.listener, self.got = socket.socket(), []
        self.listener.bind(('127.0.0.1', 0)); self.listener.listen(1)
        self.url = f'http://127.0.0.1:{self.listener.getsockname()[1]}/hunter2-topic'
        def run():
            try:
                c, _ = self.listener.accept(); c.settimeout(5)
                data = c.recv(65536)
                while data and b'\r\n\r\n' not in data: data += c.recv(65536)
                head, _, body = data.partition(b'\r\n\r\n')
                length = [int(l.split(b':')[1]) for l in head.split(b'\r\n') if l.lower().startswith(b'content-length:')]
                while length and len(body) < length[0]:
                    more = c.recv(65536)
                    if not more: break
                    body += more
                self.got.append(head + b'\r\n\r\n' + body); c.sendall(answer); c.close()
            except OSError: pass
        threading.Thread(target=run, daemon=True).start()
    def close(self): self.listener.close()

if __name__ == '__main__':
    unittest.main()
