# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The egress proxy (nobby_harness/host_proxy.py). The hosts an agent asks for are mocks on this
machine: names are resolved by a mock that returns public addresses, and connections go
to a mock server here. Nothing leaves the machine. So these test what the proxy allows
and refuses, not that a real host is reached."""
import http.client, http.server, json, os, shutil, socket, sys, tempfile, threading, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix='nobby-host-proxy-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
sys.path.insert(0, REPO)
from nobby_harness import config, harness_spans as hs, host_proxy, peer
import systemd_mock

class There(http.server.BaseHTTPRequestHandler):
    """The mock host: returns the request it received."""
    protocol_version = 'HTTP/1.1'
    def log_message(self, *a): pass
    def answer(self):
        import hashlib
        sent = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        body = f'{self.command} {self.path} host={self.headers.get("Host")} proxy={self.headers.get("Proxy-Authorization")} hosts={len(self.headers.get_all("Host") or [])}'.encode()
        if sent: body += f' body={len(sent)} {hashlib.sha256(sent).hexdigest()}'.encode()
        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
    do_GET = do_POST = answer

class Names(unittest.TestCase):
    def test_a_name_a_name_with_a_port_every_host_under_a_name_and_an_address_listed_literally(self):
        self.assertEqual([host_proxy.name(n) for n in ('API.Example.com.', 'example.net:8443', '*.example.org', '203.0.113.9')],
                         [('api.example.com', None), ('example.net', 8443), ('*.example.org', None), ('203.0.113.9', None)])

    def test_no_entry_allows_every_host_and_what_is_not_a_name_is_refused(self):
        for bad in ('*', '*.', '*.com', 'a.*.example.com', '*example.com', 'exa mple.com', 'example.com:0', 'example.com:port', '', '-a.example.com', 'http://example.com'):
            with self.assertRaises(ValueError, msg=bad): host_proxy.name(bad)

    # Forms of 192.0.2.10 and 192.0.0.10 other than dotted decimal with four parts, and two strings of the same form that are no address.
    FORMS = ('3221225994', '0xc000020a', '0XC000020A', '192.0.522', '192.10', '0300.0.2.10', '192.0.2.0xa', '192.0.2.010', '0', '256.0.2.10', '0x', '08.0.2.10')

    def test_an_ipv4_address_in_a_form_other_than_dotted_decimal_with_four_parts_is_no_entry_of_a_list(self):
        for bad in self.FORMS + ('3221225994:8443', '192.0.522.'):
            with self.assertRaises(ValueError, msg=bad): host_proxy.name(bad)
        self.assertEqual([host_proxy.name(n) for n in ('192.0.2.10', '192.0.2.10:8443', '2001:db8::1')], [('192.0.2.10', None), ('192.0.2.10', 8443), ('2001:db8::1', None)])

    def test_every_form_inet_aton_reads_as_an_address_is_an_address_or_matches_number_and_a_host_name_does_not(self):
        # socket.inet_aton() parses a string and sends nothing. NUMBER has to match every string it accepts that ipaddress does not.
        for form in self.FORMS + ('192.0.2.10', '1.2.3.4.5', 'example.com', '10.example.com', 'example.10', '0x10.example', 'a0.0x1', '0xg', '1-2.3', '4a.4'):
            try: socket.inet_aton(form); read = True
            except OSError: read = False
            flagged = host_proxy._address(form) is not None or bool(host_proxy.NUMBER.match(form.lower()))
            if read: self.assertTrue(flagged, form)
        for real in ('1.2.3.4.5', 'example.com', '10.example.com', 'example.10', '0x10.example', 'a0.0x1', '0xg', '1-2.3', '4a.4', '3com.example', '0x0.st'):
            self.assertIsNone(host_proxy.NUMBER.match(real), real); self.assertEqual(host_proxy.name(real), (real, None))

    def test_a_listed_host_is_reached_on_443_and_80_and_another_port_only_when_written(self):
        r = host_proxy.Rules(['example.com', 'example.net:8443', '*.example.org'])
        self.assertEqual([r.allows('example.com', p) for p in (443, 80, 22, 8443)], [True, True, False, False])
        self.assertEqual([r.allows('example.net', p) for p in (8443, 443)], [True, False])
        self.assertEqual([r.allows(h, 443) for h in ('a.example.org', 'a.b.example.org', 'example.org', 'badexample.org', 'example.org.evil.test')], [True, True, False, False, False])
        self.assertTrue(r.allows('EXAMPLE.com.', 443))

class Base(unittest.TestCase):
    def setUp(self):
        self.there = http.server.ThreadingHTTPServer(('127.0.0.1', 0), There)
        self.addCleanup(self.there.server_close); threading.Thread(target=self.there.serve_forever, daemon=True).start(); self.addCleanup(self.there.shutdown)
        shutil.rmtree(host_proxy.directory(), ignore_errors=True); os.makedirs(host_proxy.directory())
        self.lines, self.now, self.looked_up, self.inside = [], [1000.0], [], set()
        def resolve(host, port):
            self.looked_up.append(host)
            if host == 'gone.test': raise socket.gaierror('none')
            return ['10.0.0.7' if host in self.inside else '203.0.113.5']     # a documentation address (TEST-NET-3) represents a public one
        def connect(address, port): return socket.create_connection(self.there.server_address, timeout=10)
        # The caller's unit is a value the test sets. Unless `who` names another, a connection comes from
        # the unit of the agent whose address it arrived at. None is a caller in no agent's unit.
        self.who, self.addresses = ..., {}
        self.out = host_proxy.Out(port=0, log=self.lines.append, clock=lambda: self.now[0], resolve=resolve, connect=connect,
                                  outside=lambda a: a.startswith('203.0.113.'), peer=self.unit_of)
        self.addCleanup(self.out.close)
        self.agent('bot', '127.0.1.21', 'site.test *.wide.test other.test:8443 203.0.113.9')
        self.agent('narrow', '127.0.1.22', 'only.test')

    def unit_of(self, conn):
        who = self.addresses.get(conn.getsockname()[0]) if self.who is ... else self.who
        if isinstance(who, Exception): raise who
        if who is None: return peer.Peer('user@1000.service', None, 1000, '/user.slice/user-1000.slice/user@1000.service', None)
        if who.endswith('.service'): return peer.Peer(who, peer.agent_of(who), 980, f'/system.slice/{who}', None)
        return peer.Peer(f'agent-{who}.service', who, 980, f'/system.slice/agent-{who}.service', None)

    def agent(self, name, address, names='', watch=None):
        self.addresses[address] = name
        with open(host_proxy.file_of(name), 'w') as f: f.write(f'[hosts]\naddress = {address}\nnames = {names}\n' + (f'watch = {watch}\n' if watch else ''))
        self.out.scan()

    def at(self, agent): return self.out.listeners[agent].server_address

    def get(self, agent, url):
        """A plain request through the agent's own address -> (status, text)."""
        c = http.client.HTTPConnection(*self.at(agent), timeout=10)
        c.request('GET', url, headers={'Proxy-Authorization': 'Basic c2VjcmV0'}); r = c.getresponse(); text = r.read().decode(); c.close()
        return r.status, text

    def tunnel(self, agent, where):
        """CONNECT through the agent's own address -> (status, the data received through the tunnel)."""
        s = socket.create_connection(self.at(agent), timeout=10)
        s.sendall(f'CONNECT {where} HTTP/1.1\r\nHost: {where}\r\n\r\n'.encode())
        head = b''
        while b'\r\n\r\n' not in head:
            more = s.recv(4096)
            if not more: raise AssertionError(f'the proxy closed the connection with no response to CONNECT {where}: {head!r}')
            head += more
        status = int(head.split()[1])
        text = ''
        if status == 200:
            s.sendall(b'GET /through HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
            data = b''
            while True:
                more = s.recv(4096)
                if not more: break
                data += more
            text = data.decode()
        s.close()
        return status, text

    def said(self, n=1):
        for _ in range(50):
            if len(self.lines) >= n: break
            time.sleep(0.05)
        return list(self.lines)

class LetsThrough(Base):
    def test_a_listed_host_is_reached_through_a_tunnel_and_the_line_names_the_agent_and_the_host_only(self):
        status, text = self.tunnel('bot', 'site.test:443')
        self.assertEqual(status, 200); self.assertIn('GET /through', text)
        self.assertRegex(self.said()[0], r'^agent=bot host=site\.test:443 allowed in=\d+ out=\d+$')
        self.assertNotIn('through', '\n'.join(self.lines))

    def test_a_plain_request_is_forwarded_without_the_proxy_headers_and_its_path_is_not_logged(self):
        status, text = self.get('bot', 'http://site.test/a/secret?q=1')
        self.assertEqual(status, 200); self.assertIn('GET /a/secret?q=1 host=site.test proxy=None', text)
        self.assertRegex(self.said()[0], r'^agent=bot host=site\.test:80 allowed in=\d+ out=\d+$')
        for word in ('secret', 'q=1', 'c2VjcmV0'): self.assertNotIn(word, '\n'.join(self.lines))

    def test_every_host_under_a_name_a_port_that_is_written_and_an_address_that_is_listed_literally(self):
        self.assertEqual([self.tunnel('bot', w)[0] for w in ('a.wide.test:443', 'b.c.wide.test:443', 'other.test:8443', '203.0.113.9:443')], [200, 200, 200, 200])
        self.assertNotIn('203.0.113.9', self.looked_up, 'an address is not looked up')

class HostHeader(Base):
    """Issue #48: the Host header of the upstream request is built from the request target that was
    authorized. A Host header from the client is never forwarded."""
    def ask(self, agent, target, hosts=()):
        """A GET for an absolute-form request target, with these Host header lines -> the response."""
        s = socket.create_connection(self.at(agent), timeout=10)
        s.sendall((f'GET {target} HTTP/1.1\r\n' + ''.join(f'{h}\r\n' for h in hosts) + '\r\n').encode())
        data = b''
        while True:
            more = s.recv(4096)
            if not more: break
            data += more
        s.close()
        return data.decode()

    def test_the_upstream_request_has_one_host_header_naming_the_request_target(self):
        for hosts in (['Host: only.test'], ['Host: only.test', 'Host: site.test'], ['hOsT: only.test'], ['Host: site.test'], []):
            text = self.ask('bot', 'http://site.test/x', hosts)
            self.assertIn('GET /x host=site.test proxy=None hosts=1', text, hosts)
            self.assertNotIn('only.test', text, hosts)
        self.assertEqual(len(self.said(5)), 5)
        for line in self.lines: self.assertRegex(line, r'^agent=bot host=site\.test:80 allowed in=\d+ out=\d+$')

    def test_a_port_other_than_80_is_in_the_host_header(self):
        self.assertIn('GET /x host=other.test:8443 proxy=None hosts=1', self.ask('bot', 'http://other.test:8443/x', ['Host: site.test']))
        self.assertIn('GET / host=203.0.113.9 proxy=None hosts=1', self.ask('bot', 'http://203.0.113.9', ['Host: site.test']))

    def test_a_request_target_that_is_not_allowed_is_refused_whatever_its_host_header(self):
        self.assertTrue(self.ask('narrow', 'http://site.test/x', ['Host: only.test']).startswith('HTTP/1.1 403'))

class FoldedHeader(Base):
    """Issue #57: a plain request with a header line folded over more than one line (obs-fold) is
    refused, and no upstream connection is made."""
    def test_a_folded_header_line_is_refused_with_400_and_no_host_is_resolved(self):
        for fold in ('X-B: b\r\n\tHost: only.test', 'X-B: b\r\n Host: only.test'):
            s = socket.create_connection(self.at('bot'), timeout=5)
            s.sendall(f'GET http://site.test/x HTTP/1.1\r\nHost: site.test\r\n{fold}\r\n\r\n'.encode())
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 400 '), fold); s.close()
        self.assertEqual(self.looked_up, [])
        self.assertEqual(self.said(2), ['agent=bot host=site.test:80 refused=framing'] * 2)

    def test_a_request_with_no_folded_line_is_forwarded(self):
        status, text = self.get('bot', 'http://site.test/x')
        self.assertEqual(status, 200); self.assertIn('GET /x host=site.test', text)

class Refuses(Base):
    def no(self, agent, where, why):
        before = len(self.lines)
        self.assertEqual(self.tunnel(agent, where)[0], 403, where)
        want = f'agent={agent} host={where.lower()} refused={why}'
        for _ in range(50):                       # its line is written after the response is sent, and another may come first
            if want in self.lines[before:]: break
            time.sleep(0.05)
        self.assertIn(want, self.lines[before:])

    def test_a_host_that_is_not_listed_a_port_that_is_not_written_and_the_name_above_a_wide_one(self):
        self.no('bot', 'elsewhere.test:443', 'host-not-allowed'); self.no('bot', 'site.test:22', 'host-not-allowed')
        self.no('bot', 'wide.test:443', 'host-not-allowed'); self.no('bot', 'other.test:443', 'host-not-allowed')

    def test_an_address_that_is_not_listed_literally_also_when_its_name_is_listed(self):
        self.no('bot', '203.0.113.5:443', 'ip-address-not-allowed'); self.no('bot', '127.0.0.1:443', 'ip-address-not-allowed')

    def test_a_listed_name_that_resolves_to_a_loopback_or_private_address(self):
        self.inside.add('site.test'); self.no('bot', 'site.test:443', 'resolves-to-private-address')

    def test_a_name_that_does_not_resolve_and_what_is_not_a_host(self):
        self.agent('bot', '127.0.1.21', 'gone.test')
        self.no('bot', 'gone.test:443', 'no-such-host')
        self.assertEqual(self.get('bot', '/not-through-a-proxy')[0], 403)

    def test_an_ipv4_address_in_a_form_other_than_dotted_decimal_with_four_parts_is_refused_and_not_resolved_also_while_watching(self):
        self.agent('bot', '127.0.1.21', 'site.test 203.0.113.9', watch=2000)
        self.out.connect = lambda address, port: self.fail('connect was called')
        for form in ('3405803785', '0xcb007109', '0XCB007109', '203.0.28937', '203.28937', '0313.0.113.9', '203.0.113.011', '203.0.113.0x9'):   # forms of 203.0.113.9, which is listed
            self.no('bot', f'{form}:443', 'not-a-host'); self.assertEqual(self.tunnel('bot', f'{form}.:443')[0], 403, form)
            self.assertEqual(self.get('bot', f'http://{form}/x')[0], 403, form)
        self.assertEqual(self.looked_up, [])
        self.out.connect = lambda address, port: socket.create_connection(self.there.server_address, timeout=10)
        self.assertEqual([self.tunnel('bot', w)[0] for w in ('203.0.113.9:443', '10.wide.test:443')], [200, 200])    # the address as listed, and a name while watching

    def test_an_agent_file_with_an_address_entry_in_such_a_form_cannot_be_parsed_and_allows_nothing(self):
        with open(host_proxy.file_of('bot'), 'w') as f: f.write('[hosts]\naddress = 127.0.1.21\nnames = site.test 3405803785\n')
        with self.assertRaises(config.ConfigError): host_proxy.read('bot')
        self.no('bot', 'site.test:443', 'no-list')

    def test_one_agent_does_not_get_anothers_list(self):
        self.assertEqual(self.tunnel('narrow', 'only.test:443')[0], 200)
        self.no('narrow', 'site.test:443', 'host-not-allowed'); self.no('bot', 'only.test:443', 'host-not-allowed')
        self.assertNotEqual(self.at('bot')[0], self.at('narrow')[0])

    def test_a_file_that_cannot_be_parsed_allows_nothing_and_is_reported_once(self):
        with open(host_proxy.file_of('bot'), 'w') as f: f.write('[hosts]\naddress = 127.0.1.21\nnames = site.test *\n')
        self.no('bot', 'site.test:443', 'no-list'); self.no('bot', 'site.test:443', 'no-list')
        self.assertEqual(len([l for l in self.lines if 'unread' in l]), 1)

class HostThatDoesNotAccept(Base):
    def fails(self, error):
        def connect(address, port): raise error
        self.out.connect = connect

    def test_a_listed_host_that_refuses_the_connection_is_answered_502_and_the_text_says_the_host_is_allowed(self):
        self.fails(ConnectionRefusedError(111, 'Connection refused'))
        status, text = self.get('bot', 'http://site.test/x')
        self.assertEqual(status, 502); self.assertIn('may reach site.test:80, and the connection to the host failed (Connection refused)', text)
        self.assertNotIn('may not reach', text)
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 502)
        self.assertEqual(self.said(2), ['agent=bot host=site.test:80 refused=no-answer', 'agent=bot host=site.test:443 refused=no-answer'])

    def test_a_listed_host_that_does_not_accept_before_the_timeout_is_answered_504(self):
        self.fails(socket.timeout('timed out'))
        status, text = self.get('bot', 'http://site.test/x')
        self.assertEqual(status, 504); self.assertIn('did not accept the connection before the timeout', text)
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 504)

    def test_a_host_that_is_not_listed_is_still_answered_403_and_no_connection_is_attempted(self):
        self.fails(AssertionError('connect was called'))
        self.assertEqual(self.get('bot', 'http://only.test/x')[0], 403); self.assertEqual(self.tunnel('bot', 'only.test:443')[0], 403)

class Watches(Base):
    def test_while_it_watches_every_host_is_allowed_and_logged_as_watched_and_then_it_ends_by_itself(self):
        self.agent('narrow', '127.0.1.22', 'only.test', watch=2000)
        self.assertEqual([self.tunnel('narrow', w)[0] for w in ('anything.test:443', 'only.test:443')], [200, 200])
        lines = sorted(self.said(2))
        self.assertRegex(lines[0], r'^agent=narrow host=anything\.test:443 watched '); self.assertRegex(lines[1], r'^agent=narrow host=only\.test:443 allowed ')
        self.now[0] = 2001.0
        self.assertEqual(self.tunnel('narrow', 'anything.test:443')[0], 403)

    def test_while_it_watches_a_name_that_resolves_to_a_private_address_and_an_address_not_listed_literally_are_still_refused(self):
        self.agent('narrow', '127.0.1.22', '', watch=2000); self.inside.add('inner.test')
        self.assertEqual([self.tunnel('narrow', w)[0] for w in ('inner.test:443', '203.0.113.77:443')], [403, 403])

class StaysOpen(Base):
    """A connection is relayed for as long as its host is allowed. The proxy re-checks every few
    seconds; here, every tenth of a second."""
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, host_proxy, 'AGAIN', host_proxy.AGAIN); host_proxy.AGAIN = 0.1

    def held(self, agent, where):
        """A tunnel that is left open -> its socket."""
        s = socket.create_connection(self.at(agent), timeout=5); self.addCleanup(s.close)
        s.sendall(f'CONNECT {where} HTTP/1.1\r\nHost: {where}\r\n\r\n'.encode())
        head = b''
        while b'\r\n\r\n' not in head: head += s.recv(4096)
        self.assertEqual(int(head.split()[1]), 200)
        return s
    def works(self, s):
        s.sendall(b'GET /still HTTP/1.1\r\nHost: x\r\n\r\n')
        got = b''
        try:
            while b'GET /still' not in got:          # the response's headers and body can arrive separately
                more = s.recv(4096)
                if not more: return False
                got += more
        except socket.timeout: return False
        return True
    def ended(self, s):
        try: return s.recv(4096) == b''
        except socket.timeout: return False

    def test_a_host_removed_from_the_list_closes_the_connections_made_to_it_and_no_other(self):
        gone, stays = self.held('bot', 'site.test:443'), self.held('bot', 'www.wide.test:443')
        self.assertTrue(self.works(gone))
        self.agent('bot', '127.0.1.21', '*.wide.test')
        self.assertTrue(self.ended(gone)); self.assertTrue(self.works(stays))
        self.assertTrue(any(l.startswith('agent=bot host=site.test:443 allowed ') and l.endswith(' ended=no-longer-allowed') for l in self.said(1)))

    def test_a_watch_that_ends_closes_the_connections_made_under_it_and_leaves_those_to_listed_hosts(self):
        self.agent('narrow', '127.0.1.22', 'only.test', watch=2000)
        watched, listed = self.held('narrow', 'anything.test:443'), self.held('narrow', 'only.test:443')
        self.assertTrue(self.works(watched))
        self.now[0] = 2001.0
        self.assertTrue(self.ended(watched)); self.assertTrue(self.works(listed))
        self.assertTrue(any(l.startswith('agent=narrow host=anything.test:443 watched ') and l.endswith(' ended=no-longer-allowed') for l in self.said(1)))

    def test_the_body_of_a_plain_request_is_forwarded_only_while_its_host_is_allowed(self):
        self.there.handle_error = lambda *a: None                   # the connection to the mock host is closed half way, as intended
        s = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(s.close)
        s.sendall(b'POST http://site.test/put HTTP/1.1\r\nHost: site.test\r\nContent-Length: 1000000\r\n\r\n' + b'x' * 100)
        time.sleep(0.3)
        self.agent('bot', '127.0.1.21', '*.wide.test')              # site.test is removed from the list while the body is in progress
        sent = 100
        try:
            for _ in range(100):                                    # a little at a time, as an agent that means to go on would
                s.sendall(b'x' * 10); sent += 10; time.sleep(0.02)
            self.assertEqual(s.recv(4096), b'')
        except OSError: pass                                        # closed while it was still sending
        self.assertLess(sent, 1100, 'it was cut off')
        lines = self.said(1)
        self.assertTrue(any(l.startswith('agent=bot host=site.test:80 allowed in=') and l.endswith(' ended=no-longer-allowed') for l in lines), lines)

    def test_a_list_that_is_missing_or_cannot_be_parsed_closes_every_connection_of_its_agent(self):
        one, two = self.held('bot', 'site.test:443'), self.held('narrow', 'only.test:443')
        with open(host_proxy.file_of('bot'), 'w') as f: f.write('[hosts]\naddress = nowhere\n')
        os.unlink(host_proxy.file_of('narrow'))
        self.assertTrue(self.ended(one)); self.assertTrue(self.ended(two))

    def test_a_connection_that_is_silent_too_long_is_closed(self):
        self.addCleanup(setattr, host_proxy, 'MOST', host_proxy.MOST); host_proxy.MOST = 0.3
        s = self.held('bot', 'site.test:443')
        self.assertTrue(self.ended(s))
        self.assertTrue(any(l.endswith(' ended=silent') for l in self.said(1)))

class OneAgentAndTheOthers(Base):
    """What one agent can take from the others is bounded."""
    def again(self, **settings):
        """The listeners created again, with other settings."""
        self.out.close()
        for name, value in settings.items():
            if name == 'connections': self.out.connections = value
            elif name == 'total': self.out.room = threading.BoundedSemaphore(value)
            else: self.addCleanup(setattr, host_proxy, name, getattr(host_proxy, name)); setattr(host_proxy, name, value)
        self.out.scan()

    def test_an_agent_holds_no_more_connections_than_it_may_and_another_agent_is_not_delayed(self):
        self.again(connections=2)
        held = [socket.create_connection(self.at('bot'), timeout=5) for _ in range(2)]
        time.sleep(0.2)
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 503)
        self.assertEqual(self.tunnel('narrow', 'only.test:443')[0], 200)
        self.assertIn('agent=bot host=- refused=too-many-connections', self.said(2))
        for s in held: s.close()
        for _ in range(40):
            if self.tunnel('bot', 'site.test:443')[0] == 200: break
            time.sleep(0.05)
        else: self.fail('a connection that ended did not make room for another')

    def test_a_request_that_does_not_arrive_is_dropped_and_makes_room(self):
        self.again(connections=1, WAIT=0.3)
        s = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(s.close)
        s.sendall(b'CONNECT site.test:443 HTT')                     # and no more of it
        self.assertEqual(s.recv(4096), b'')
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 200)

    def test_the_body_of_a_plain_request_arrives_whole_and_is_never_buffered_whole(self):
        import hashlib
        self.again(PIECE=1024)
        body = os.urandom(300_000)
        c = http.client.HTTPConnection(*self.at('bot'), timeout=10)
        c.request('POST', 'http://site.test/put', body=body); r = c.getresponse(); text = r.read().decode(); c.close()
        self.assertEqual(r.status, 200); self.assertTrue(text.endswith(f' body=300000 {hashlib.sha256(body).hexdigest()}'), text)

    def test_the_settings_say_how_many_connections_an_agent_may_hold(self):
        source = os.path.join(os.environ['NOBBY_AGENTS_ETC'], 'host-proxy.conf'); self.addCleanup(lambda: os.path.exists(source) and os.unlink(source))
        self.assertEqual(host_proxy._settings(), {'port': 9401, 'connections': 128, 'total': 1024})
        with open(source, 'w') as f: f.write('[host-proxy]\nconnections = 16\ntotal = 64\n')
        self.assertEqual(host_proxy._settings(), {'port': 9401, 'connections': 16, 'total': 64}); self.assertEqual(host_proxy.settings(), 9401)
        for wrong in ('connections = 0', 'connections = many', 'connections = 5000', 'total = 0', 'total = all'):
            with open(source, 'w') as f: f.write(f'[host-proxy]\n{wrong}\n')
            with self.assertRaises(config.ConfigError): host_proxy._settings()

    def test_no_more_connections_are_accepted_than_its_open_file_limit_allows(self):
        import resource
        files = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
        self.assertEqual(host_proxy.Out(port=0, total=10 ** 6).total, (files - 320) // 3, 'three files for each connection, and room for the listeners')
        self.assertEqual(host_proxy.Out(port=0, total=7).total, 7)

    def test_all_agents_together_hold_no_more_connections_than_they_may(self):
        self.again(total=2)
        held = [socket.create_connection(self.at(a), timeout=5) for a in ('bot', 'narrow')]
        time.sleep(0.2)
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 503)
        self.assertIn('agent=bot host=- refused=too-many-connections-total', self.said(1))
        for s in held: s.close()
        for _ in range(40):
            if self.tunnel('narrow', 'only.test:443')[0] == 200: break
            time.sleep(0.05)
        else: self.fail('a connection that ended did not make room for another')

    def test_a_connection_no_thread_could_be_started_for_releases_its_slot(self):
        import socketserver
        self.again(connections=1, total=1)
        real, failed = socketserver.ThreadingMixIn.process_request, []
        def no_thread(server, request, client_address):
            if isinstance(server, host_proxy._Server) and not failed: failed.append(1); raise RuntimeError("can't start new thread")
            return real(server, request, client_address)
        self.addCleanup(setattr, socketserver.ThreadingMixIn, 'process_request', real); socketserver.ThreadingMixIn.process_request = no_thread
        s = socket.create_connection(self.at('bot'), timeout=5); self.assertEqual(s.recv(64), b''); s.close()
        self.assertEqual(failed, [1]); self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 200)

    def test_a_plain_request_with_transfer_encoding_or_two_content_lengths_is_refused_and_no_host_is_resolved(self):
        # The last: headers.get() returns the first header of a name, which is empty, and the second reached the upstream server.
        for head in ('Transfer-Encoding: chunked', 'Content-Length: 4\r\nContent-Length: 40', 'Content-Length: four', 'Content-Length: -4',
                     'Transfer-Encoding:\r\nTransfer-Encoding: chunked\r\nContent-Length: 4'):
            s = socket.create_connection(self.at('bot'), timeout=5)
            s.sendall(f'POST http://site.test/put HTTP/1.1\r\nHost: site.test\r\n{head}\r\n\r\nbody'.encode())
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 400 '), head); s.close()
        self.assertEqual(self.looked_up, []); self.assertTrue(all(l == 'agent=bot host=site.test:80 refused=framing' for l in self.said(5)))

class DigitsThatAreNotAscii(Base):
    """str.isdigit() is true for superscript digits, which int() rejects, and for the digits of other scripts, which int() reads."""
    def test_a_connect_port_or_a_content_length_of_superscript_digits_is_refused_and_no_host_is_resolved_or_connected(self):
        made = []
        def connect(address, port): made.append(address); return socket.create_connection(self.there.server_address, timeout=10)
        self.out.connect = connect
        for request, status in ((b'CONNECT site.test:\xb2\xb3 HTTP/1.1\r\nHost: site.test\r\n\r\n', b'HTTP/1.1 403 '),
                                (b'POST http://site.test/put HTTP/1.1\r\nHost: site.test\r\nContent-Length: \xb9\r\n\r\nb', b'HTTP/1.1 400 ')):
            s = socket.create_connection(self.at('bot'), timeout=5); s.sendall(request)
            self.assertTrue(s.recv(4096).startswith(status), request); s.close()
        self.assertEqual((self.looked_up, made), ([], []))
        # Each request has its own connection and thread, so the two lines are written in either order.
        self.assertEqual(sorted(self.said(2)), ['agent=bot host=site.test:80 refused=framing', 'agent=bot host=site.test:\xb2\xb3 refused=not-a-host'])

    def test_a_port_of_an_entry_a_watch_time_and_a_setting_of_digits_that_are_not_ascii_are_not_numbers(self):
        for bad in ('example.com:\xb2', 'example.com:\u0664\u0664\u0663'):          # superscript two; 443 in Arabic-Indic digits
            with self.assertRaisesRegex(ValueError, 'a port is a number from 1 to 65535', msg=bad): host_proxy.name(bad)
        for watch in ('\xb2', '\u0663'):
            with open(host_proxy.file_of('odd'), 'w') as f: f.write(f'[hosts]\naddress = 127.0.1.9\nwatch = {watch}\n')
            with self.assertRaises(config.ConfigError, msg=watch): host_proxy.read('odd')
        source = os.path.join(os.environ['NOBBY_AGENTS_ETC'], 'host-proxy.conf'); self.addCleanup(lambda: os.path.exists(source) and os.unlink(source))
        for line in ('port = \xb2\xb3\xb2\xb3', 'connections = \u0663'):
            with open(source, 'w') as f: f.write(f'[host-proxy]\n{line}\n')
            with self.assertRaises(config.ConfigError, msg=line): host_proxy._settings()

class PortOutOfRange(Base):
    def test_a_port_that_is_not_1_to_65535_is_refused_in_a_tunnel_and_in_a_plain_request_also_while_watching_and_nothing_is_connected(self):
        self.agent('bot', '127.0.1.21', 'site.test', watch=2000)
        made = []
        def connect(address, port): made.append(port); return socket.create_connection(self.there.server_address, timeout=10)
        self.out.connect = connect
        for port in ('0', '65536', '99999', '4294967739', '-1'):
            self.assertEqual(self.tunnel('bot', f'site.test:{port}')[0], 403, port)
            self.assertEqual(self.get('bot', f'http://site.test:{port}/x')[0], 403, port)
        s = socket.create_connection(self.at('bot'), timeout=5); s.sendall(b'GET http://site.test:\xb2/x HTTP/1.1\r\nHost: site.test\r\n\r\n')   # a port that is no number
        self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 403 ')); s.close()
        self.assertEqual((self.looked_up, made), ([], []))
        lines = self.said(11)
        self.assertEqual(len(lines), 11); self.assertTrue(all(l.endswith(' refused=not-a-host') for l in lines), lines)
        self.assertEqual([self.tunnel('bot', 'site.test:65535')[0], self.tunnel('bot', 'site.test:1')[0], self.get('bot', 'http://site.test:65535/x')[0]], [200, 200, 200])   # the limits, while watching
        self.assertEqual(made, [65535, 1, 65535])

    def test_a_request_target_that_urlsplit_cannot_parse_is_refused_as_not_a_host_and_nothing_is_resolved(self):
        self.agent('bot', '127.0.1.22', 'site.test', watch=2000)
        for target in ('http://[x/', 'http://[::1/x'):
            s = socket.create_connection(self.at('bot'), timeout=5); s.sendall(f'GET {target} HTTP/1.1\r\nHost: site.test\r\n\r\n'.encode())   # http.client refuses such a target itself
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 403 '), target); s.close()
        self.assertEqual(self.looked_up, [])
        lines = self.said(2)
        self.assertEqual(len(lines), 2); self.assertTrue(all(l.endswith(' refused=not-a-host') for l in lines), lines)

class AfterAPlainRequest(Base):
    """Issue 108: after a plain request the proxy relays the response only. The host here is a listener that records every
    byte it is sent for a while after the request, then answers and closes."""
    def setUp(self):
        super().setUp()
        self.agent('bot', '127.0.1.31', 'site.test')
        self.listener = socket.socket(); self.listener.bind(('127.0.0.1', 0)); self.listener.listen(4); self.addCleanup(self.listener.close)
        self.got = []
        def host():
            try: c, _ = self.listener.accept()
            except OSError: return
            c.settimeout(0.8); data = b''
            try:
                while True:
                    more = c.recv(65536)
                    if not more: break
                    data += more
            except OSError: pass                                  # nothing more for 0.8 s
            self.got.append(data)
            try: c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok'); c.close()
            except OSError: pass
        threading.Thread(target=host, daemon=True).start()
        self.out.connect = lambda address, port: socket.create_connection(self.listener.getsockname(), timeout=10)

    def test_bytes_the_client_sends_after_the_request_do_not_reach_the_host_and_the_client_gets_the_response(self):
        s = socket.create_connection(self.at('bot'), timeout=5)
        s.sendall(b'POST http://site.test/a HTTP/1.1\r\nHost: site.test\r\nContent-Length: 1\r\n\r\nb')
        time.sleep(0.3)                                           # the request is forwarded by now, and the relay runs
        s.sendall(b'GET /admin HTTP/1.1\r\nHost: other.test\r\n\r\n')
        answer = b''
        while True:
            more = s.recv(4096)
            if not more: break
            answer += more
        s.close()
        self.assertTrue(answer.startswith(b'HTTP/1.1 200 OK') and answer.endswith(b'ok'), answer)
        self.assertEqual(len(self.got), 1)
        self.assertTrue(self.got[0].startswith(b'POST /a HTTP/1.1\r\nHost: site.test\r\n') and self.got[0].endswith(b'\r\n\r\nb'), self.got[0])
        self.assertNotIn(b'/admin', self.got[0]); self.assertNotIn(b'other.test', self.got[0])
        self.assertRegex(self.said()[0], r'^agent=bot host=site\.test:80 allowed in=0 out=\d+$')            # in: the bytes relayed after the request, none

    def test_upgrade_te_and_trailer_are_not_forwarded_and_the_other_headers_are(self):
        s = socket.create_connection(self.at('bot'), timeout=5)
        s.sendall(b'GET http://site.test/a HTTP/1.1\r\nHost: site.test\r\nUpgrade: websocket\r\nTE: trailers\r\nTrailer: X-Sum\r\nConnection: Upgrade\r\nAccept: text/plain\r\n\r\n')
        while s.recv(4096): pass
        s.close()
        head = self.got[0].lower()
        for name in (b'upgrade', b'te:', b'trailer', b'websocket'): self.assertNotIn(name, head)
        self.assertIn(b'accept: text/plain', head); self.assertIn(b'connection: close', head)

def until(what, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what(): return True
        time.sleep(0.02)
    return False

class Caller(Base):
    """Who the caller is: the unit of the connection's peer (docs/design/agent-identity.md). The unit is a
    value the test sets, so these test what the proxy does with a unit, not that the kernel reports
    the right one (tests/test_peer.py, and the runs in docs/trials/agent-identity.md)."""
    def raw(self, agent, send=b''):
        """One connection to the agent's address -> what it is answered, to the end of the connection."""
        s = socket.create_connection(self.at(agent), timeout=5); self.addCleanup(s.close)
        if send: s.sendall(send)
        got = b''
        while True:
            more = s.recv(65536)
            if not more: return got
            got += more

    def turned(self):
        self.out.tell(now=True); return [l for l in self.lines if ' n=' in l]

    def test_a_connection_from_no_agents_unit_is_answered_403_before_it_sends_anything_and_reaches_no_host(self):
        self.who = None; began = time.monotonic()
        got = self.raw('bot'); self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'sudo nobby exec AGENT -- COMMAND', got); self.assertLess(time.monotonic() - began, 3)
        got = self.raw('bot', b'CONNECT site.test:443 HTTP/1.1\r\nHost: site.test:443\r\n\r\n' + b'x' * 4000)     # a host on the list, a whole request: the answer still arrives
        self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'does not come from the unit of the agent "bot"', got)
        self.assertEqual(self.looked_up, [])
        self.assertEqual(self.turned(), ['agent=bot host=- refused=no-agent-unit n=2 unit=user@1000.service'])

    def test_a_connection_from_the_unit_of_another_agent_is_refused_and_the_line_names_its_unit(self):
        self.who = 'narrow'                                                     # narrow has a list of its own; bot's address is not its
        got = self.raw('bot', b'CONNECT site.test:443 HTTP/1.1\r\n\r\n')
        self.assertTrue(got.startswith(b'HTTP/1.1 403 ')); self.assertIn(b'comes from the unit of another agent than "bot"', got)
        self.assertEqual(self.looked_up, [])
        self.assertEqual(self.turned(), ['agent=bot host=- refused=unit-of-another-agent n=1 unit=agent-narrow.service'])

    def test_the_agents_own_unit_and_its_transient_units_are_served(self):
        for unit in ('agent-bot.service', 'agent-bot.run-0123456789abcdef.service', 'agent-bot.cmd-0123456789abcdef.service'):
            self.who = unit; self.assertEqual(self.get('bot', 'http://site.test/a')[0], 200, unit)
        self.assertEqual(self.turned(), [])

    def test_the_telemetry_proxys_list_is_served_for_its_unit_and_for_no_agent(self):
        self.agent('nobby-telemetry', '127.0.1.23', 'site.test')
        self.who = 'nobby-telemetry-proxy.service'; self.assertEqual(self.get('nobby-telemetry', 'http://site.test/a')[0], 200)
        for who in ('agent-nobby-telemetry.service', 'bot', None, 'nobby-key-proxy.service'):
            self.who = who; self.assertTrue(self.raw('nobby-telemetry').startswith(b'HTTP/1.1 403 '), who)
        self.who = 'nobby-telemetry-proxy.service'; self.assertTrue(self.raw('bot').startswith(b'HTTP/1.1 403 '))    # and its unit at no agent's address

    def test_a_caller_whose_unit_cannot_be_determined_is_answered_503(self):
        for failure in (peer.Unknown('the peer\'s socket was not found'), RuntimeError('x')):
            self.who = failure; got = self.raw('bot'); self.assertTrue(got.startswith(b'HTTP/1.1 503 ')); self.assertIn(b'could not determine the systemd unit', got)
        self.assertEqual(self.turned(), ['agent=bot host=- refused=unidentified n=2'])

    def test_a_caller_that_is_turned_away_holds_none_of_the_agents_connections(self):
        self.out.close(); self.out.connections = 1; self.out.scan()             # one connection at once for each agent
        self.who = None
        s = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(s.close)       # turned away, and it does not close
        self.assertTrue(s.recv(100).startswith(b'HTTP/1.1 403 '))
        self.who = ...; self.assertEqual(self.get('bot', 'http://site.test/a')[0], 200)
        s.close(); self.assertTrue(until(lambda: self.out.listeners['bot'].slots._value == 1 and not self.out.listeners['bot']._others))
        self.assertEqual(self.get('bot', 'http://site.test/a')[0], 200)

    def test_a_caller_that_is_turned_away_holds_none_of_the_connections_all_agents_share(self):
        # Issue 109: it held one of them for the time it has to read its answer, so a process that opened connections kept every agent out.
        self.out.close(); self.out.room = threading.BoundedSemaphore(1); self.out.scan()         # one connection at once for all agents
        self.who = None
        s = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(s.close)       # turned away, and it does not close
        self.assertTrue(s.recv(100).startswith(b'HTTP/1.1 403 '))
        self.who = ...; self.assertEqual(self.get('bot', 'http://site.test/a')[0], 200)          # at once, while the first still waits
        s.close(); self.assertTrue(until(lambda: self.out.room._value == 1 and self.out.closing._value == host_proxy.CLOSING))

    def closed_after(self, s, began, most):
        """Seconds from `began` until a write to the connection fails, which is when the proxy has closed it; None when it has not in `most`."""
        while time.monotonic() - began < most:
            try: s.sendall(b'x')
            except OSError: return time.monotonic() - began
            time.sleep(0.02)

    def test_no_more_than_the_limit_wait_to_be_read_from_and_one_more_is_answered_and_closed_at_once(self):
        self.out.closing = threading.BoundedSemaphore(1); self.who = None
        first = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(first.close)
        self.assertTrue(first.recv(100).startswith(b'HTTP/1.1 403 '))                              # it waits, for LINGER seconds
        second = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(second.close); began = time.monotonic()
        self.assertTrue(second.recv(100).startswith(b'HTTP/1.1 403 '))                             # answered all the same
        took = self.closed_after(second, began, 2 * host_proxy.LINGER)
        self.assertIsNotNone(took); self.assertLess(took, host_proxy.LINGER / 2)                   # and closed with no wait

    def test_the_time_to_read_the_answer_is_one_deadline_and_a_caller_that_sends_until_just_before_it_does_not_get_it_again(self):
        # Each read had the whole time again, so bytes sent just before the end kept the connection for nearly twice as long.
        self.who = None
        s = socket.create_connection(self.at('bot'), timeout=5); self.addCleanup(s.close); began = time.monotonic()
        self.assertTrue(s.recv(100).startswith(b'HTTP/1.1 403 '))
        while time.monotonic() - began < 0.85 * host_proxy.LINGER: s.sendall(b'x'); time.sleep(0.05)
        self.assertTrue(until(lambda: not self.out.listeners['bot']._others, seconds=3))          # its thread has ended
        self.assertLess(time.monotonic() - began, host_proxy.LINGER + 0.5)

    def test_connections_turned_away_are_logged_as_counts_and_the_kinds_above_the_limit_as_one(self):
        for i in range(host_proxy.KINDS + 3): self.out.turned('bot', 'no-agent-unit', f'u{i:02}.service')
        for _ in range(4): self.out.turned('bot', 'no-agent-unit', 'u00.service')
        self.out.tell(); self.assertEqual(len(self.lines), host_proxy.KINDS + 1)
        self.assertEqual(self.lines[0], 'agent=bot host=- refused=no-agent-unit n=5 unit=u00.service'); self.assertEqual(self.lines[-1], 'agent=- host=- refused=turned-away n=3')
        self.out.turned('bot', 'no-agent-unit', 'u.service'); self.out.tell()
        self.assertEqual(len(self.lines), host_proxy.KINDS + 1, 'no more lines until the interval has passed')
        self.out.tell(now=True); self.assertEqual(len(self.lines), host_proxy.KINDS + 2)

    def test_the_caller_is_the_kernels_answer_unless_a_test_gives_another_and_the_service_does_not_start_without_it(self):
        import contextlib, io
        self.assertIs(host_proxy.Out(port=0).peer, peer.of); self.assertEqual(host_proxy._Server.request_queue_size, 128)
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'units', 'nobby-host-proxy.service')) as f: unit = f.read()
        self.assertIn('\nRestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK\n', unit); self.assertIn(f'\nRestartPreventExitStatus=2 {host_proxy.UNIDENTIFIED}\n', unit)
        self.addCleanup(setattr, host_proxy.peers, 'check', host_proxy.peers.check); host_proxy.peers.check = lambda: 'NETLINK_SOCK_DIAG: Address family not supported by protocol'
        said = io.StringIO()
        with contextlib.redirect_stderr(said): self.assertEqual(host_proxy.run(), host_proxy.UNIDENTIFIED)
        self.assertIn('cannot be determined (NETLINK_SOCK_DIAG', said.getvalue()); self.assertIn('does not start', said.getvalue())

class Inside(unittest.TestCase):
    def test_loopback_and_private_addresses_are_not_public(self):
        for a in ('127.0.0.1', '127.0.1.5', '10.1.2.3', '172.16.0.1', '192.168.1.1', '169.254.169.254', '0.0.0.0', '::1', 'fe80::1', 'fd00::1', '224.0.0.1'):
            self.assertFalse(host_proxy._outside(a), a)
        self.assertTrue(host_proxy._outside('100.0.0.1'))

    def test_shared_address_space_is_not_public_and_an_ipv4_mapped_address_is_judged_as_its_ipv4_address(self):
        # 100.64.0.0/10 (RFC 6598), which overlay networks and cloud networks assign, was in none of the ranges the earlier
        # form excluded: a listed name that resolved there was reached (the security review of 0.8.6).
        for a in ('100.64.0.1', '100.100.100.100', '100.127.255.254', '::ffff:100.64.0.1', '::ffff:10.0.0.1', '::ffff:127.0.0.1', '192.0.0.1', '198.18.0.1',
                  '240.0.0.1', '255.255.255.255', 'ff02::1', '::', '64:ff9b::a00:1', '2001:db8::1', '203.0.113.9'):
            self.assertFalse(host_proxy._outside(a), a)
        for a in ('8.8.8.8', '100.63.255.255', '100.128.0.1', '::ffff:8.8.8.8', '2606:4700::1'):
            self.assertTrue(host_proxy._outside(a), a)

class Listeners(Base):
    def test_an_agent_whose_file_is_missing_is_no_longer_listened_for_and_one_whose_address_changed_is_listened_for_at_the_new_one(self):
        old = self.at('narrow')
        os.unlink(host_proxy.file_of('narrow')); self.out.scan()
        self.assertNotIn('narrow', self.out.listeners)
        with self.assertRaises(OSError): socket.create_connection(old, timeout=2)
        self.agent('bot', '127.0.1.31', 'site.test')
        self.assertEqual(self.at('bot')[0], '127.0.1.31'); self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 200)

    def test_an_address_that_is_not_loopback_and_a_file_with_another_section_cannot_be_parsed(self):
        for body in ('[hosts]\naddress = 192.0.2.1\n', '[hosts]\naddress = nowhere\n', '[other]\nx = 1\n', '[hosts]\naddress = 127.0.1.9\nwatch = soon\n'):
            with open(host_proxy.file_of('odd'), 'w') as f: f.write(body)
            with self.assertRaises(config.ConfigError, msg=body): host_proxy.read('odd')

RUN = '4bf92f3577b34da6a3ce929d0e0e4736'           # the run ID of the agent units in Spans

def values(span):
    """The attributes of a span -> {key: value}."""
    def of(v): return v.get('stringValue', v.get('boolValue', int(v['intValue']) if 'intValue' in v else v.get('arrayValue')))
    return {a['key']: of(a['value']) for a in span['attributes']}

class Collected:
    """In place of hs.Sender: keeps each span given to put()."""
    def __init__(self): self.got, self.closed = [], None
    def put(self, one): self.got.append(one)
    def said(self): return {'sent': len(self.got), 'dropped': 0, 'failed': 0, 'why': '', 'waiting': 0}
    def close(self, wait): self.closed = wait; return True

class Spans(StaysOpen):
    """The span of each request (docs/design/proxy-spans.md, implementation step 4). The sender is
    Collected, and the unit's ExecStart= and Environment= are values the test sets: these test the
    span the proxy builds, not that the telemetry proxy stores it or what systemctl returns."""
    def setUp(self):
        super().setUp()
        self.spans = Collected()
        self.shown = {'ExecStart': '{ path=/x ; argv[]=/usr/libexec/nobby-agents-harness/sandbox --code /c -- /c/a.py ; ignore_errors=no }', 'TriggeredBy': 'agent-bot.timer', 'Restart': 'no', 'Environment': 'NOBBY_AGENT=bot'}
        self.out.spans, self.out.units = self.spans, hs.Units(show=lambda unit, *properties: dict(self.shown), commands=lambda unit: systemd_mock.commands_of(self.shown.get('ExecStart')))

    def unit_of(self, conn):
        who = super().unit_of(conn)
        return who._replace(invocation_id=RUN) if who.agent else who

    def sent(self, n=1):
        """The spans, when there are n of them and no more arrive."""
        self.assertTrue(until(lambda: len(self.spans.got) >= n), self.spans.got)
        time.sleep(0.1); self.assertEqual(len(self.spans.got), n, self.spans.got)
        return self.spans.got

    def test_a_tunnel_of_a_scheduled_agent_unit_has_one_span_in_the_runs_trace_under_the_run_span(self):
        status, text = self.tunnel('bot', 'site.test:443')
        self.assertEqual(status, 200)
        s = self.sent()[0]
        self.assertEqual((s['name'], s['kind'], s['traceId'], s['parentSpanId'], s['status']), ('CONNECT', 3, RUN, RUN[:16], {}))
        self.assertLess(int(s['startTimeUnixNano']), int(s['endTimeUnixNano']))
        self.assertEqual(values(s), {'http.request.method': 'CONNECT', 'server.address': 'site.test', 'server.port': 443, 'nobby.network.verdict': 'allowed',
                                     'nobby.network.bytes_sent': len(b'GET /through HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n'),
                                     'nobby.network.bytes_received': len(text.encode()), 'gen_ai.agent.name': 'bot', 'nobby.unit': 'agent-bot.service',
                                     'nobby.run_id': RUN, 'nobby.version': host_proxy.__version__, 'nobby.source': 'harness'})

    def test_a_plain_request_has_a_span_named_by_its_method_with_no_path_no_query_and_no_header(self):
        status, text = self.get('bot', 'http://site.test/private-path?q=hidden')
        self.assertEqual(status, 200)
        s = self.sent()[0]; a = values(s)
        self.assertEqual((s['name'], a['http.request.method'], a['server.address'], a['server.port'], a['nobby.network.verdict'], a['nobby.network.bytes_sent']),
                         ('GET', 'GET', 'site.test', 80, 'allowed', 0))
        self.assertGreater(a['nobby.network.bytes_received'], len(text))            # the response's head and its body
        for hidden in ('private-path', 'hidden', 'c2VjcmV0'): self.assertNotIn(hidden, json.dumps(s))

    def test_the_body_of_a_plain_request_is_counted_as_bytes_sent(self):
        c = http.client.HTTPConnection(*self.at('bot'), timeout=10)
        c.request('POST', 'http://site.test/in', body=b'x' * 70000); r = c.getresponse(); r.read(); c.close()
        self.assertEqual(r.status, 200)
        self.assertEqual(values(self.sent()[0])['nobby.network.bytes_sent'], 70000)

    def test_a_daemon_agent_unit_has_each_span_as_the_root_span_of_a_trace_of_its_own(self):
        self.shown['ExecStart'] = self.shown['ExecStart'].replace('sandbox --code', 'sandbox --daemon --code')
        self.tunnel('bot', 'site.test:443'); self.tunnel('bot', 'site.test:443')
        one, two = self.sent(2)
        self.assertNotIn(RUN, (one['traceId'], two['traceId'])); self.assertNotEqual(one['traceId'], two['traceId'])
        self.assertNotIn('parentSpanId', one); self.assertNotIn('parentSpanId', two)
        self.assertEqual(values(one)['nobby.run_id'], RUN)

    def test_a_refused_request_has_a_span_with_status_error_the_reason_and_no_byte_counts(self):
        self.assertEqual(self.tunnel('bot', 'nowhere.test:443')[0], 403)
        s = self.sent()[0]
        self.assertEqual((s['name'], s['traceId'], s['parentSpanId'], s['status']), ('CONNECT', RUN, RUN[:16], {'code': 2, 'message': 'host-not-allowed'}))
        self.assertEqual(values(s), {'http.request.method': 'CONNECT', 'server.address': 'nowhere.test', 'server.port': 443, 'nobby.network.verdict': 'refused',
                                     'error.type': 'host-not-allowed', 'gen_ai.agent.name': 'bot', 'nobby.unit': 'agent-bot.service', 'nobby.run_id': RUN,
                                     'nobby.version': host_proxy.__version__, 'nobby.source': 'harness'})

    def test_what_is_not_a_host_has_a_span_with_no_address(self):
        self.assertEqual(self.get('bot', 'ftp://site.test/a')[0], 403)
        a = values(self.sent()[0])
        self.assertEqual(a['error.type'], 'not-a-host'); self.assertNotIn('server.address', a); self.assertNotIn('server.port', a)

    def test_a_host_reached_while_the_proxy_watches_has_the_verdict_watched(self):
        self.agent('narrow', '127.0.1.22', 'only.test', watch=2000)
        self.assertEqual(self.tunnel('narrow', 'anything.test:443')[0], 200)
        a = values(self.sent()[0])
        self.assertEqual((a['nobby.network.verdict'], a['gen_ai.agent.name'], a['server.address']), ('watched', 'narrow', 'anything.test'))

    def test_refusals_past_the_limit_have_no_span_and_are_counted_in_one_line_and_each_is_still_logged(self):
        for _ in range(20): self.assertEqual(self.tunnel('bot', 'nowhere.test:443')[0], 403)
        self.assertEqual(len(self.sent(hs.REFUSALS)), 16)
        self.out.tick()
        self.assertIn('agent=bot spans-not-sent=refusal-limit n=4', self.lines)
        self.assertEqual(self.lines.count('agent=bot host=nowhere.test:443 refused=host-not-allowed'), 20)
        self.assertEqual(self.tunnel('narrow', 'nowhere.test:443')[0], 403)        # another agent's refusals have their own limit
        self.assertEqual(values(self.sent(17)[-1])['gen_ai.agent.name'], 'narrow')

    def test_a_unit_that_sets_nobby_otel_off_is_served_and_has_no_span(self):
        self.shown['Environment'] = 'NOBBY_AGENT=bot NOBBY_OTEL=off'
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 200); self.assertEqual(self.tunnel('bot', 'nowhere.test:443')[0], 403)
        self.assertTrue(until(lambda: len(self.lines) >= 2)); time.sleep(0.2)
        self.assertEqual(self.spans.got, [])

    def test_a_connection_the_proxy_closes_has_why_in_nobby_end_and_no_error(self):
        gone = self.held('bot', 'site.test:443'); self.assertTrue(self.works(gone))
        self.agent('bot', '127.0.1.21', '*.wide.test')
        self.assertTrue(self.ended(gone))
        s = self.sent()[0]; a = values(s)
        self.assertEqual((a['nobby.end'], a['nobby.network.verdict'], s['status']), ('no-longer-allowed', 'allowed', {}))
        self.assertGreater(a['nobby.network.bytes_sent'], 0); self.assertGreater(a['nobby.network.bytes_received'], 0)

    def test_when_the_service_stops_a_connection_in_progress_has_one_span_with_the_bytes_so_far(self):
        held = self.held('bot', 'site.test:443'); self.assertTrue(self.works(held))
        self.out.stop(wait=1)
        s = self.sent()[0]; a = values(s)
        self.assertEqual((a['nobby.end'], a['server.address'], s['status'], self.spans.closed), ('service-stopped', 'site.test', {}, 1))
        self.assertEqual(a['nobby.network.bytes_sent'], len(b'GET /still HTTP/1.1\r\nHost: x\r\n\r\n'))
        held.close(); time.sleep(0.3)
        self.assertEqual(len(self.spans.got), 1)                                    # its end sends no second span

    def test_a_caller_turned_away_and_the_telemetry_proxys_own_list_have_no_span(self):
        self.agent('nobby-telemetry', '127.0.1.23', 'site.test')
        self.who = 'nobby-telemetry-proxy.service'; self.assertEqual(self.get('nobby-telemetry', 'http://site.test/a')[0], 200)
        for who in ('narrow', None):
            self.who = who; self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 403)
        self.assertEqual(self.looked_up, ['site.test'])                             # the two were turned away before a host was resolved
        time.sleep(0.3)
        self.assertEqual(self.spans.got, [])

    def test_with_no_sender_nothing_is_built_and_requests_are_served(self):
        self.out.spans = None
        self.assertEqual(self.tunnel('bot', 'site.test:443')[0], 200); self.assertEqual(self.tunnel('bot', 'nowhere.test:443')[0], 403)
        self.out.stop(wait=0); self.out.tick(now=True)

class Tally(unittest.TestCase):
    def test_the_relay_adds_to_a_list_another_thread_can_read_while_it_runs(self):
        a, b = socket.socketpair(); c, d = socket.socketpair()
        for x in (a, b, c, d): self.addCleanup(x.close)
        tally, out = [5, 0], []
        t = threading.Thread(target=lambda: out.append(host_proxy._relay(b, c, tally=tally)), daemon=True); t.start()
        a.sendall(b'12345'); self.assertEqual(d.recv(16), b'12345'); d.sendall(b'123'); self.assertEqual(a.recv(16), b'123')
        self.assertTrue(until(lambda: tally == [10, 3]), tally)                    # read while the relay is still running
        a.close(); t.join(5)
        self.assertEqual(out, [(5, 3, None)])

if __name__ == '__main__':
    try: unittest.main()
    finally: shutil.rmtree(TOP, ignore_errors=True)
