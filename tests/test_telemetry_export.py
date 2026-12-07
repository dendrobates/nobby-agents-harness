# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry export (nobby_harness/telemetry_export.py). systemd is a stand-in that writes
down what it was asked, the backend is a stand-in server on this machine, and the folders are
temporary. Nothing leaves the machine. So these prove what the command writes, asks and says,
not that a unit is started again or that a real backend takes a key."""
import http.server, io, os, shutil, stat, sys, tempfile, threading, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-telemetry-export-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(TOP, 'shipped')
sys.path.insert(0, REPO)
from nobby_harness import host_proxy, hosts_cli, telemetry_export as te, telemetry_feature, telemetry_proxy as tp

class Backend:
    def __init__(self, status=200):
        self.got, self.status = [], status
        me = self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                me.got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                self.send_response(me.status); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
            def do_GET(self):
                me.got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, b'GET'))
                self.send_response(me.status); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
    def close(self): self.server.shutdown(); self.server.server_close()

class Done:
    def __init__(self): self.returncode, self.stdout = 0, ''

class Base(unittest.TestCase):
    KEY = 'SECRET-key-0123'
    def setUp(self):
        for d in ('etc', 'shipped', 'units'): shutil.rmtree(os.path.join(TOP, d), ignore_errors=True); os.makedirs(os.path.join(TOP, d))
        self.asked, self.root, self.up = [], True, True
        was = (hosts_cli.DROPINS, hosts_cli._root, hosts_cli._systemctl, hosts_cli._active, hosts_cli._property, hosts_cli._free)
        def back(): hosts_cli.DROPINS, hosts_cli._root, hosts_cli._systemctl, hosts_cli._active, hosts_cli._property, hosts_cli._free = was
        self.addCleanup(back)
        hosts_cli.DROPINS = os.path.join(TOP, 'units'); hosts_cli._root = lambda: self.root
        hosts_cli._systemctl = lambda *argv: (self.asked.append(argv), Done())[1]
        hosts_cli._active = lambda name: self.up; hosts_cli._property = lambda name, which: 'active' if self.up else 'failed'
        hosts_cli._free = lambda: '127.0.1.7'
        self.b = Backend(); self.addCleanup(self.b.close)
        self.ship('stand-in', f'[backend]\naddress = http://127.0.0.1:{self.b.port}\nheader = x-stand-in-key\n')
    def ship(self, name, text):
        with open(os.path.join(TOP, 'shipped', f'{name}.conf'), 'w') as f: f.write(text)
    def run_it(self, *argv, typed=None):
        out, err = io.StringIO(), io.StringIO()
        status = te.main(list(argv), out, err, io.StringIO((self.KEY if typed is None else typed) + '\n'))
        return status, out.getvalue(), err.getvalue()
    def read(self, path):
        with open(path) as f: return f.read()
    def written(self): return sorted(os.path.relpath(os.path.join(d, f), TOP) for d, _, fs in os.walk(TOP) for f in fs if not d.startswith(os.path.join(TOP, 'shipped')))

class Export(Base):
    def test_with_nothing_set_it_says_so_and_lists_the_backends_there_are(self):
        status, out, err = self.run_it()
        self.assertEqual((status, err), (0, '')); self.assertIn('Nothing is sent on.', out)
        self.assertIn('stand-in', out); self.assertIn('key in x-stand-in-key', out); self.assertEqual(self.written(), [])

    def test_a_backend_by_name_gets_its_key_asked_for_stored_for_root_given_to_the_unit_and_tried(self):
        status, out, err = self.run_it('stand-in')
        self.assertEqual((status, err), (0, ''), out)
        self.assertEqual(self.written(), ['etc/private/telemetry-key', 'etc/telemetry.conf', f'units/{te.UNIT}.d/20-export.conf'])
        self.assertEqual((self.read(te.key_file()), stat.S_IMODE(os.stat(te.key_file()).st_mode)), (self.KEY + '\n', 0o600))
        self.assertIn('[export]\nbackend = stand-in\n', self.read(te.settings())); self.assertNotIn('through', self.read(te.settings()))
        self.assertIn(f'LoadCredential=telemetry-key:{te.key_file()}\n', self.read(te.dropin()))
        self.assertEqual([(p, h['x-stand-in-key'], sent) for p, h, sent in self.b.got], [('/v1/traces', self.KEY, te.EMPTY)])
        self.assertEqual(self.asked[-2:], [('daemon-reload',), ('restart', te.UNIT)])
        self.assertIn('The backend took a request with no span in it (status 200).', out); self.assertNotIn(self.KEY, out)
        self.assertEqual(tp.export(os.path.dirname(te.key_file()))['key'], self.KEY)            # the telemetry proxy reads what the command wrote
        self.assertIn('Telemetry is sent on to "stand-in", at 127.0.0.1.', self.run_it()[1])

    def test_a_backend_on_another_machine_is_given_a_way_out_through_the_egress_proxy_to_its_host_alone(self):
        tried = []
        was = te._try; te._try = lambda to: (tried.append(to), ('sent', 200))[1]; self.addCleanup(lambda: setattr(te, '_try', was))
        status, out, err = self.run_it('mine', '--address', 'https://telemetry.example.com:8443', '--header', 'x-mine')
        self.assertEqual((status, err), (0, ''), out)
        self.assertIn('address = https://telemetry.example.com:8443\nheader = x-mine\n', self.read(te.own_file('mine')))
        got = host_proxy.read(te.NAME)
        self.assertEqual((got['address'], got['rules'].lines, got['watch'], got['resolver']), ('127.0.1.7', [('telemetry.example.com', 8443)], 0, False))
        self.assertIn(f'through = 127.0.1.7:{host_proxy.PORT}\n', self.read(te.settings()))
        self.assertIn(('enable', '--now', hosts_cli.UNIT), self.asked)
        self.assertEqual((tried[0]['through'], tried[0]['key'], tried[0]['host']), (f'127.0.1.7:{host_proxy.PORT}', self.KEY, 'telemetry.example.com'))
        self.assertIn('to telemetry.example.com and no other host', out)
        status, out, err = self.run_it('other', '--address', 'https://other.example.com')                # the usual port, and no key
        self.assertEqual((status, host_proxy.read(te.NAME)['rules'].lines, os.path.exists(te.key_file()), os.path.exists(te.dropin())), (0, [('other.example.com', None)], False, False))

    def test_a_key_the_backend_refuses_is_said_and_the_settings_are_written_all_the_same(self):
        self.b.status = 401
        status, out, err = self.run_it('stand-in')
        self.assertEqual(status, 1); self.assertIn('The backend refused the key, with status 401.', out)
        self.assertIn('sudo nobby telemetry export stand-in', out); self.assertTrue(os.path.exists(te.settings()))

    def test_a_backend_that_names_a_path_for_it_is_asked_there_whether_it_takes_the_key(self):
        self.ship('asks', f'[backend]\naddress = http://127.0.0.1:{self.b.port}\nheader = x-stand-in-key\ncheck = /auth\n')
        status, out, err = self.run_it('asks')
        self.assertEqual((status, [(p, h['x-stand-in-key'], sent) for p, h, sent in self.b.got]), (0, [('/auth', self.KEY, b'GET')])); self.assertIn('The backend took the key (status 200).', out)
        self.b.status = 400; status, out, err = self.run_it('asks')
        self.assertEqual(status, 1); self.assertIn('The backend refused the key, with status 400.', out)

    def test_a_backend_with_no_such_path_that_refuses_a_request_with_no_span_is_reached_and_not_said_to_refuse_the_key(self):
        self.b.status = 400
        status, out, err = self.run_it('stand-in')
        self.assertEqual(status, 0, out); self.assertIn('answered a request with no span in it with status 400. It is reached.', out); self.assertNotIn('refused the key', out)

    def test_when_the_egress_proxy_or_the_telemetry_proxy_does_not_run_it_says_so(self):
        self.up = False
        was = te._try; te._try = lambda to: self.fail('nothing is tried without a way out'); self.addCleanup(lambda: setattr(te, '_try', was))
        status, out, err = self.run_it('mine', '--address', 'https://telemetry.example.com')
        self.assertEqual(status, 1); self.assertIn('The egress proxy does not run', out); self.assertIn('The telemetry proxy does not run', out)

    def test_off_takes_away_what_was_written_and_keeps_the_backends_own_file(self):
        was = te._try; te._try = lambda to: ('sent', 200); self.addCleanup(lambda: setattr(te, '_try', was))
        self.run_it('mine', '--address', 'https://telemetry.example.com', '--header', 'x-mine'); self.asked.clear()
        status, out, err = self.run_it('off')
        self.assertEqual((status, err), (0, '')); self.assertIn('"mine" is no longer sent to', out)
        self.assertEqual(self.written(), ['etc/telemetry-backends/mine.conf']); self.assertFalse(os.path.exists(os.path.dirname(te.dropin())))
        self.assertEqual(self.asked, [('daemon-reload',), ('restart', te.UNIT)]); self.assertIsNone(tp.export())
        self.assertEqual((self.run_it('off')[0], 'Nothing is sent on, and nothing was.' in self.run_it('off')[1]), (0, True))

    def test_what_cannot_be_done_changes_nothing_and_says_why(self):
        for argv, typed, why in ((('nowhere',), None, 'there is no backend named "nowhere"'), (('stand-in',), '', 'no key was given'), (('stand-in',), 'kéy', 'one line of plain characters'),
                                 (('odd', '--address', 'not-an-address'), None, '"address" is where the backend takes OTLP'), (('Odd',), None, 'is not a backend\'s name'),
                                 (('odd', '--address', 'https://example.com', '--header', 'two:words'), None, '"header" is the name of one header')):
            status, out, err = self.run_it(*argv, typed=typed)
            self.assertEqual(status, 1, argv); self.assertIn(why, err, argv); self.assertEqual(self.written(), [], argv); self.assertEqual(self.b.got, [], argv)
        self.assertIn('The backends there are: stand-in', self.run_it('nowhere')[2])
        self.root = False
        for argv in (('stand-in',), ('off',)):
            status, out, err = self.run_it(*argv); self.assertEqual(status, 1); self.assertIn('run it with sudo', err); self.assertEqual(self.written(), [])

    def test_an_owners_backend_that_is_defined_again_wrongly_is_left_as_it_was(self):
        was = te._try; te._try = lambda to: ('sent', 200); self.addCleanup(lambda: setattr(te, '_try', was))
        self.run_it('mine', '--address', 'https://telemetry.example.com'); before = self.read(te.own_file('mine'))
        self.assertEqual(self.run_it('mine', '--address', 'ftp://telemetry.example.com')[0], 1); self.assertEqual(self.read(te.own_file('mine')), before)

    def test_a_command_line_it_does_not_take_is_refused_with_the_usage(self):
        for argv in (('a', 'b'), ('--address', 'https://example.com'), ('x', '--header', 'h'), ('off', '--address', 'https://example.com'), ('x', '--address'), ('x', '--other')):
            status, out, err = self.run_it(*argv); self.assertEqual((status, out), (2, ''), argv); self.assertIn('nobby telemetry export BACKEND', err)

    def test_nobby_telemetry_hands_the_verb_here_and_the_package_ships_a_backend_that_reads(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(telemetry_feature.main(['export'], out, err), 0); self.assertIn('Nothing is sent on.', out.getvalue())
        self.assertIn('nobby telemetry export', telemetry_feature.USAGE)
        os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(REPO, 'examples', 'telemetry-backends')
        try: b = tp.backend('honeycomb')
        finally: os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(TOP, 'shipped')
        self.assertEqual((b['address'], b['header'], b['check'], b['host'], b['port']), ('https://api.honeycomb.io', 'x-honeycomb-team', '/1/auth', 'api.honeycomb.io', 443))
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.install')) as f: self.assertIn('examples/telemetry-backends/*.conf usr/share/nobby-agents-harness/telemetry-backends/', f.read())

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
