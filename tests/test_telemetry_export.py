# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry export (nobby_harness/telemetry_export.py). systemd is a mock that records
each request, the backend is a mock server on this machine, and the directories are
temporary. Nothing leaves the machine. The telemetry proxy's test request at start is made here by
calling telemetry_proxy.check() with the settings the command wrote, in place of the journal entry
the command reads. So these test what the command writes, requests and prints, not that a unit is
restarted, that the entry is read from the real journal or that a real backend accepts a key."""
import http.server, io, json, os, shutil, stat, sys, tempfile, threading, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-telemetry-export-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(TOP, 'shipped')
sys.path.insert(0, REPO)
from nobby_harness import host_proxy, hosts_cli, telemetry_export as te, telemetry_cli, telemetry_proxy as tp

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
        checked = te._checked; self.addCleanup(lambda: setattr(te, '_checked', checked))
        self.reader = checked                                                                     # the command's own reader of the journal
        te._checked = lambda: tp.check(tp.export(os.path.dirname(te.key_file())), tries=1)       # what the service does when it starts
        self.b = Backend(); self.addCleanup(self.b.close)
        self.ship('mock', f'[backend]\naddress = http://127.0.0.1:{self.b.port}\nheader = x-mock-key\n')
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
    def test_with_nothing_set_it_says_so_and_lists_the_available_backends(self):
        status, out, err = self.run_it()
        self.assertEqual((status, err), (0, '')); self.assertIn('Nothing is exported.', out)
        self.assertIn('mock', out); self.assertIn('key in x-mock-key', out); self.assertEqual(self.written(), [])

    def test_a_backend_by_name_gets_its_key_asked_for_stored_for_root_given_to_the_unit_and_tested(self):
        status, out, err = self.run_it('mock')
        self.assertEqual((status, err), (0, ''), out)
        self.assertEqual(self.written(), ['etc/private/telemetry-key', 'etc/telemetry.conf', f'units/{te.UNIT}.d/20-export.conf'])
        self.assertEqual((self.read(te.key_file()), stat.S_IMODE(os.stat(te.key_file()).st_mode)), (self.KEY + '\n', 0o600))
        self.assertIn('[export]\nbackend = mock\n', self.read(te.settings())); self.assertNotIn('through', self.read(te.settings()))
        self.assertIn(f'LoadCredential=telemetry-key:{te.key_file()}\n', self.read(te.dropin()))
        self.assertEqual([(p, h['x-mock-key'], sent) for p, h, sent in self.b.got], [('/v1/traces', self.KEY, te.EMPTY)])
        self.assertEqual(self.asked[-2:], [('daemon-reload',), ('restart', te.UNIT)])
        self.assertIn('The backend accepted a request with no span (status 200).', out); self.assertNotIn(self.KEY, out)
        self.assertEqual(tp.export(os.path.dirname(te.key_file()))['key'], self.KEY)            # the telemetry proxy reads what the command wrote
        self.assertIn('Telemetry is exported to "mock", at 127.0.0.1.', self.run_it()[1])

    def test_a_backend_on_another_machine_is_allowed_through_the_egress_proxy_to_its_host_alone(self):
        te._checked = lambda: ('sent', 200)
        status, out, err = self.run_it('mine', '--address', 'https://telemetry.example.com:8443', '--header', 'x-mine')
        self.assertEqual((status, err), (0, ''), out)
        self.assertIn('address = https://telemetry.example.com:8443\nheader = x-mine\n', self.read(te.own_file('mine')))
        got = host_proxy.read(te.NAME)
        self.assertEqual((got['address'], got['rules'].lines, got['watch'], got['resolver']), ('127.0.1.7', [('telemetry.example.com', 8443)], 0, False))
        self.assertIn(f'through = 127.0.1.7:{host_proxy.PORT}\n', self.read(te.settings()))
        self.assertIn(('enable', '--now', hosts_cli.UNIT), self.asked)
        to = tp.export(os.path.dirname(te.key_file()))                                                    # what the telemetry proxy reads at start
        self.assertEqual((to['through'], to['key'], to['host']), (f'127.0.1.7:{host_proxy.PORT}', self.KEY, 'telemetry.example.com'))
        self.assertIn('to telemetry.example.com and no other host', out)
        status, out, err = self.run_it('other', '--address', 'https://other.example.com')                # the usual port, and no key
        self.assertEqual((status, host_proxy.read(te.NAME)['rules'].lines, os.path.exists(te.key_file()), os.path.exists(te.dropin())), (0, [('other.example.com', None)], False, False))

    def test_a_key_the_backend_refuses_is_reported_and_the_settings_are_written_regardless(self):
        self.b.status = 401
        status, out, err = self.run_it('mock')
        self.assertEqual(status, 1); self.assertIn('The backend refused the key, with status 401.', out)
        self.assertIn('sudo nobby telemetry export mock', out); self.assertTrue(os.path.exists(te.settings()))

    def test_a_backend_that_names_a_path_for_it_is_tested_there_for_the_key(self):
        self.ship('asks', f'[backend]\naddress = http://127.0.0.1:{self.b.port}\nheader = x-mock-key\ncheck = /auth\n')
        status, out, err = self.run_it('asks')
        self.assertEqual((status, [(p, h['x-mock-key'], sent) for p, h, sent in self.b.got]), (0, [('/auth', self.KEY, b'GET')])); self.assertIn('The backend accepted the key (status 200).', out)
        self.b.status = 400; status, out, err = self.run_it('asks')
        self.assertEqual(status, 1); self.assertIn('The backend refused the key, with status 400.', out)

    def test_a_backend_with_no_such_path_that_refuses_a_request_with_no_span_is_reachable_and_not_reported_as_refusing_the_key(self):
        self.b.status = 400
        status, out, err = self.run_it('mock')
        self.assertEqual(status, 0, out); self.assertIn('responded to a request with no span with status 400. It is reachable.', out); self.assertNotIn('refused the key', out)

    def test_when_the_egress_proxy_or_the_telemetry_proxy_is_not_running_it_says_so(self):
        self.up = False
        te._checked = lambda: self.fail('no entry is waited for when a service is not running')
        status, out, err = self.run_it('mine', '--address', 'https://telemetry.example.com')
        self.assertEqual(status, 1); self.assertIn('The egress proxy is not running', out); self.assertIn('The telemetry proxy is not running', out)

    def test_the_result_is_read_from_the_entry_the_telemetry_proxy_wrote_since_it_was_restarted(self):
        was = (te._journalctl, hosts_cli._property); self.addCleanup(lambda: (setattr(te, '_journalctl', was[0]), setattr(hosts_cli, '_property', was[1])))
        hosts_cli._property = lambda name, which: 'abc123' if which == 'InvocationID' else 'active'
        asked, lines = [], []
        te._journalctl = lambda invocation: (asked.append(invocation), '\n'.join(lines))[1]
        read = self.reader
        def entry(**fields): return json.dumps({'MESSAGE': 'm', **fields})
        lines[:] = ['not json', entry(NOBBY_TELEMETRY='export-check', NOBBY_EXPORT_CHECK='sent', NOBBY_EXPORT_STATUS='200')]
        self.assertEqual((read(), asked[0]), (('sent', 200), 'abc123'))
        lines[:] = [entry(NOBBY_TELEMETRY='export-check', NOBBY_EXPORT_CHECK='refused', NOBBY_EXPORT_STATUS='401')]; self.assertEqual(read(), ('refused', 401))
        lines[:] = [entry(NOBBY_TELEMETRY='export-check', NOBBY_EXPORT_CHECK='later', NOBBY_EXPORT_STATUS='')]; self.assertEqual(read(), ('later', None))
        lines[:] = [json.dumps({'MESSAGE': 'the backend takes a key, and this service holds none', 'NOBBY_TELEMETRY': 'settings'})]
        self.assertEqual(read(), ('settings', 'the backend takes a key, and this service holds none'))
        lines[:] = []; n = len(asked); self.assertEqual(read(wait=0.3, gap=0.1), ('unreported', None)); self.assertGreater(len(asked) - n, 1)
        hosts_cli._property = lambda name, which: None; self.assertEqual(read(wait=0.3, gap=0.1), ('unreported', None))

    def test_what_the_telemetry_proxy_reports_instead_of_a_result_is_printed_and_the_status_is_1(self):
        te._checked = lambda: ('settings', 'nothing is exported, because the settings for it cannot be parsed: the backend "mock" takes a key, and this service holds none it can send')
        status, out, err = self.run_it('mock')
        self.assertEqual(status, 1); self.assertIn('The telemetry proxy reports: nothing is exported, because', out)
        te._checked = lambda: ('unreported', None)
        status, out, err = self.run_it('mock')
        self.assertEqual(status, 1); self.assertIn(f'did not report the result of its test request within {te.REPORT} seconds', out)
        te._checked = lambda: ('later', None)
        status, out, err = self.run_it('mock')
        self.assertEqual(status, 1); self.assertIn('The backend did not respond (no response).', out)

    def test_off_removes_what_was_written_and_keeps_the_backends_own_file(self):
        te._checked = lambda: ('sent', 200)
        self.run_it('mine', '--address', 'https://telemetry.example.com', '--header', 'x-mine'); self.asked.clear()
        status, out, err = self.run_it('off')
        self.assertEqual((status, err), (0, '')); self.assertIn('the export to "mine" is stopped', out)
        self.assertEqual(self.written(), ['etc/telemetry-backends/mine.conf']); self.assertFalse(os.path.exists(os.path.dirname(te.dropin())))
        self.assertEqual(self.asked, [('daemon-reload',), ('restart', te.UNIT)]); self.assertIsNone(tp.export())
        self.assertEqual((self.run_it('off')[0], 'Nothing is exported, and nothing was.' in self.run_it('off')[1]), (0, True))

    def test_what_cannot_be_done_changes_nothing_and_says_why(self):
        for argv, typed, why in ((('nowhere',), None, 'there is no backend named "nowhere"'), (('mock',), '', 'no key was given'), (('mock',), 'kéy', 'one line of printable ASCII characters'),
                                 (('odd', '--address', 'not-an-address'), None, '"address" is the URL where the backend accepts OTLP'), (('Odd',), None, 'is not a backend\'s name'),
                                 (('odd', '--address', 'https://example.com', '--header', 'two:words'), None, '"header" is the name of one header')):
            status, out, err = self.run_it(*argv, typed=typed)
            self.assertEqual(status, 1, argv); self.assertIn(why, err, argv); self.assertEqual(self.written(), [], argv); self.assertEqual(self.b.got, [], argv)
        self.assertIn('Available backends: mock', self.run_it('nowhere')[2])
        self.root = False
        for argv in (('mock',), ('off',)):
            status, out, err = self.run_it(*argv); self.assertEqual(status, 1); self.assertIn('run it with sudo', err); self.assertEqual(self.written(), [])

    def test_an_owners_backend_that_is_defined_again_wrongly_is_left_as_it_was(self):
        te._checked = lambda: ('sent', 200)
        self.run_it('mine', '--address', 'https://telemetry.example.com'); before = self.read(te.own_file('mine'))
        self.assertEqual(self.run_it('mine', '--address', 'ftp://telemetry.example.com')[0], 1); self.assertEqual(self.read(te.own_file('mine')), before)

    def test_host_name_is_added_unless_no_host_name_is_given_and_show_says_which(self):
        status, out, _ = self.run_it('mock')
        self.assertNotIn('host_name', self.read(te.settings())); self.assertIn("host.name this machine's host name is added to each exported request that states none", out)
        self.assertIs(tp.export(os.path.dirname(te.key_file()))['host_name'], True); self.assertIs(te.host_named(), True)
        self.assertIn("host.name, this machine's host name, is added to each exported request that states none.  Not to:  sudo nobby telemetry export mock --no-host-name", self.run_it()[1])
        for argv in (('mock', '--no-host-name'), ('--no-host-name', 'mock')):
            status, out, err = self.run_it(*argv)
            self.assertEqual((status, err), (0, ''), out); self.assertIn('[export]\nbackend = mock\nhost_name = no\n', self.read(te.settings()))
            self.assertIn('host.name is not added to what is exported', out)
            self.assertIs(tp.export(os.path.dirname(te.key_file()))['host_name'], False); self.assertIs(te.host_named(), False)
        self.assertIn('host.name is not added to what is exported.  To add it:  sudo nobby telemetry export mock', self.run_it()[1])
        self.run_it('mock'); self.assertIs(te.host_named(), True)               # set again without the option: added
        status, out, err = self.run_it('own', '--address', f'http://127.0.0.1:{self.b.port}', '--no-host-name')
        self.assertEqual(status, 0, out + err); self.assertIn('host_name = no\n', self.read(te.settings()))
        self.run_it('off'); self.assertIs(te.host_named(), True)                # no settings file: nothing is exported at all

    def test_a_command_line_it_does_not_accept_is_refused_with_the_usage(self):
        for argv in (('a', 'b'), ('--address', 'https://example.com'), ('x', '--header', 'h'), ('off', '--address', 'https://example.com'), ('x', '--address'), ('x', '--other'), ('--no-host-name',), ('off', '--no-host-name'), ('x', '--no-host-name', 'y')):
            status, out, err = self.run_it(*argv); self.assertEqual((status, out), (2, ''), argv); self.assertIn('nobby telemetry export BACKEND', err)

    def test_nobby_telemetry_dispatches_the_subcommand_here_and_the_package_ships_a_backend_that_parses(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(telemetry_cli.main(['export'], out, err), 0); self.assertIn('Nothing is exported.', out.getvalue())
        self.assertIn('nobby telemetry export', telemetry_cli.USAGE)
        os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(REPO, 'examples', 'telemetry-backends')
        try: b = tp.backend('honeycomb')
        finally: os.environ['NOBBY_HARNESS_TELEMETRY_BACKENDS'] = os.path.join(TOP, 'shipped')
        self.assertEqual((b['address'], b['header'], b['check'], b['host'], b['port']), ('https://api.honeycomb.io', 'x-honeycomb-team', '/1/auth', 'api.honeycomb.io', 443))
        with open(os.path.join(REPO, 'packaging', 'debian', 'nobby-agents-harness.install')) as f: self.assertIn('examples/telemetry-backends/*.conf usr/share/nobby-agents-harness/telemetry-backends/', f.read())

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
