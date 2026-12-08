# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The egress proxy: the one route to other machines for an agent whose network is limited.

An agent whose unit may reach this machine's own addresses and nothing else (nobby network limit)
is told of this proxy by the usual variables, and reaches a host only through it. The proxy lets a
request through when the host is on that agent's list, and refuses it otherwise.

Which agent is asking is known by the address it asked at. Every address that begins 127. is this
machine; each agent has one of its own for the proxy, and its unit may reach that one and no
other agent's. So an agent cannot use another agent's list, and cannot be written down as another.

An agent's file, /etc/nobby-agents/hosts/AGENT.conf, section [hosts]:
    address = 127.0.1.5              the address the proxy listens at for this agent
    names = api.example.com *.example.org example.net:8443
    watch = 1796300000               optional: until this time (seconds), let every host through
    resolver = open                  optional: the agent's unit lets it reach the name service
    kind = openclaw                  optional: the agent is one the harness knows (nobby_harness/agents)
The last two are nobby network' own, kept here with the rest; the proxy does not go by them.
A name is a host, or "*." and a name of two parts or more for every host under it; never "*" for
everything. A host is reached on ports 443 and 80; another port is written with it. A numeric
address is reached only when it is written out. A name that leads to an address of this machine
or of a private network is refused, so that a listed name cannot be turned into a way in.

While it watches, every host is let through and written down, for the owner to make the list
from; the watch ends by itself. A file that cannot be parsed lets nothing through.

One line is written for each request: the agent, the host and port, and whether it was allowed,
watched or refused and why. Never a path, a header or any content.

A connection is relayed for as long as its host is allowed: every few seconds an open connection is
re-checked, against the agent's list and its watch as they are then, and is ended when the
host is no longer allowed. So a host removed from the list, and a watch that has ended, end the
connections made under them; nothing is looked up for that. That holds while the body of a plain
request is passed on, too. The connection is ended within a few seconds; where a write to a side
that does not take it is held up, or the agent sends its body a little at a time, within about
half a minute, which is as long as one read or one write may take.

What one agent can take from the others is kept small. Each agent has its own listener and may
hold a most number of connections at once (128, or `connections` in the settings); one more is
refused at once. All agents together may hold 1024 (`total`), and no more than the open files
the service may have allow, two for each connection; so it takes several agents at their most
to fill it, never one. A connection that is silent for half a minute while its request arrives
is dropped; an agent that sends its request a little at a time holds one of its own connections
and no other agent's. The body of a plain request is passed on in pieces as it arrives and is
never held whole. A plain request says its length once, with Content-Length: one sent in
pieces (Transfer-Encoding), or with two lengths, is refused.

What it does not prevent: a program that is not an agent under the harness asking at any of the
addresses; an agent sending what it holds to a host on its own list; and, where the owner opened
the name service for an agent, that agent sending a little out in the names it looks up.

run() is the service, nobby-host-proxy.service: it reads [host-proxy] port, connections and total
in /etc/nobby-agents/host-proxy.conf. nobby network (hosts_cli.py) is the command for a person.
"""
import http.server, ipaddress, os, re, resource, select, socket, socketserver, sys, threading, time, urllib.parse
from . import config, paths

PORT = 9401
PORTS = (443, 80)              # the ports a listed host is reached on, unless the line names one
SETTINGS = 'host-proxy'
LABEL = r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
HOST = re.compile(rf'{LABEL}(\.{LABEL})*\Z')
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
MOST = 300                     # seconds a connection may be silent
AGAIN = 5                      # seconds between asking whether an open connection's host is still let through
WAIT = 30                      # seconds a request may take to arrive, and a write to be taken
CONNECTIONS = 128              # the connections one agent may hold at once, unless the settings say
TOTAL = 1024                   # the connections all agents together may hold, unless the settings say
PIECE = 65536                  # the bytes held of a request's body at a time

class Refused(Exception):
    def __init__(self, why): super().__init__(why); self.why = why

def folder(): return paths.etc('hosts')
def file_of(agent): return os.path.join(folder(), f'{agent}.conf')

def _address(text):
    try: return ipaddress.ip_address(text)
    except ValueError: return None

def name(text):
    """One name of a list, checked -> (the name in lower case, its port or None). ValueError says
    what is wrong with it."""
    text = text.strip().lower().rstrip('.')
    port = None
    if text.count(':') == 1:
        text, _, p = text.partition(':')
        if not p.isdigit() or not 1 <= int(p) <= 65535: raise ValueError(f'"{text}:{p}": a port is a number from 1 to 65535')
        port = int(p)
    if text == '*' or text in ('*.', ''): raise ValueError('"*" would let every host through, and no line can: an agent\'s network is opened with nobby network open')
    if _address(text): return text, port
    if text.startswith('*.'):
        rest = text[2:]
        if '*' in rest or not HOST.match(rest) or '.' not in rest:
            raise ValueError(f'"{text}": after "*." comes a name of two parts or more, such as *.example.com')
        return text, port
    if '*' in text or not HOST.match(text): raise ValueError(f'"{text}" is not the name of a host')
    return text, port

class Rules:
    """An agent's list. allows(host, port) -> whether a line lets that host and port through."""
    def __init__(self, names=()):
        self.lines = [name(n) for n in names]
    def allows(self, host, port):
        host = host.lower().rstrip('.')
        for line, at in self.lines:
            if (port == at if at is not None else port in PORTS) and (host == line or (line.startswith('*.') and host.endswith(line[1:]))): return True
        return False
    def written_out(self, host):
        """Whether a numeric address is itself on the list."""
        return any(line == host for line, _ in self.lines)

def read(agent):
    """An agent's file -> {address, rules, watch}. config.ConfigError when it cannot be parsed."""
    source = file_of(agent)
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    for s in sections:
        if s != 'hosts': raise config.ConfigError(f'{source}: [{s}] is not a section here; it has [hosts]')
    got = config.check(sections.get('hosts', {}), {'address': 'required', 'names': 'optional', 'watch': 'optional', 'resolver': 'optional', 'kind': 'optional'}, source, 'hosts')
    at = _address(got['address'])
    if at is None or not at.is_loopback or at.version != 4: raise config.ConfigError(f'{source} [hosts]: "address" is an address of this machine, one that begins 127.')
    try: rules = Rules((got.get('names') or '').split())
    except ValueError as e: raise config.ConfigError(f'{source} [hosts]: "names": {e}')
    watch = got.get('watch') or '0'
    if not watch.isdigit(): raise config.ConfigError(f'{source} [hosts]: "watch" is a time in seconds')
    if got.get('resolver') not in (None, '', 'open'): raise config.ConfigError(f'{source} [hosts]: "resolver" is "open" or is left out')
    return {'address': str(at), 'rules': rules, 'watch': int(watch), 'resolver': got.get('resolver') == 'open', 'kind': got.get('kind') or None}

def agents():
    try: found = os.listdir(folder())
    except OSError: return []
    return sorted(n[:-5] for n in found if n.endswith('.conf') and AGENT.match(n[:-5]))

def _outside(address):
    a = ipaddress.ip_address(address)
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified)

class Out:
    """The rules and the listeners. port: the port at each agent's address (0: any, for a test)."""
    def __init__(self, port=PORT, log=None, clock=time.time, resolve=None, connect=None, outside=None, connections=CONNECTIONS, total=TOTAL):
        self.port, self.clock, self.connections = port, clock, connections
        # A connection takes two open files, its own and the one to the host. No more are let in
        # than the files the service may have open allow, with room left for the listeners.
        self.total = max(1, min(total, (resource.getrlimit(resource.RLIMIT_NOFILE)[0] - 320) // 2))
        self.room = threading.BoundedSemaphore(self.total)
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.resolve = resolve or (lambda host, port: [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)])
        self.connect = connect or (lambda address, port: socket.create_connection((address, port), timeout=30))
        self.outside = outside or _outside      # whether an address is neither this machine's nor a private network's
        self.listeners, self._files, self._lock, self._said = {}, {}, threading.Lock(), {}

    def of(self, agent):
        """An agent's file as it is now, read again when it changed. A file that cannot be parsed is
        said once and lets nothing through."""
        try: st = os.stat(file_of(agent)); seen = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError: seen = None
        with self._lock:
            if self._files.get(agent, (0, None))[0] != seen:
                try: got = read(agent) if seen else None
                except config.ConfigError as e:
                    got = None
                    self.log(f'agent={agent} unread={type(e).__name__}')
                self._files[agent] = (seen, got)
            return self._files[agent][1]

    def decide(self, agent, host, port):
        """Whether this agent may reach this host and port now -> ('allowed' or 'watched', the
        address to connect to). Refused with the reason."""
        mine = self.of(agent)
        if mine is None: raise Refused('no-list')
        host = host.lower().rstrip('.')
        numeric = _address(host) is not None
        if not numeric and not HOST.match(host): raise Refused('not-a-host')
        listed = mine['rules'].allows(host, port)
        watching = mine['watch'] > self.clock()
        if numeric:                              # an address is reached only when it is written out, also while watching
            if not mine['rules'].written_out(host): raise Refused('address-not-written-out')
            if not listed: raise Refused('not-listed')
            return 'allowed', host
        if not listed and not watching: raise Refused('not-listed')
        try: found = self.resolve(host, port)
        except OSError: raise Refused('no-such-host') from None
        if not found: raise Refused('no-such-host')
        if not all(self.outside(a) for a in found): raise Refused('leads-inside')
        return ('allowed' if listed else 'watched'), found[0]

    def still(self, agent, host, port):
        """Whether a host that was let through is let through now, by the agent's list and its watch
        as they are now. Nothing is looked up. A file that is gone or cannot be parsed lets nothing through."""
        mine = self.of(agent)
        if mine is None: return False
        host = host.lower().rstrip('.')
        return mine['rules'].allows(host, port) or (_address(host) is None and mine['watch'] > self.clock())

    def scan(self):
        """One listener for each agent that has a file, at its address; none for one that has not."""
        want = {}
        for agent in agents():
            mine = self.of(agent)
            if mine: want[agent] = mine['address']
        for agent in [a for a, s in self.listeners.items() if want.get(a) != s.server_address[0]]:
            server = self.listeners.pop(agent); server.shutdown(); server.server_close()
        for agent, address in want.items():
            if agent in self.listeners: continue
            try: server = _Server((address, self.port), _handler(self, agent))
            except OSError as e:
                if self._said.get(agent) != address: self.log(f'agent={agent} unheard={type(e).__name__}')
                self._said[agent] = address; continue
            self._said.pop(agent, None); server.note, server.agent = self.log, agent
            server.slots, server.room = threading.BoundedSemaphore(self.connections), self.room
            self.listeners[agent] = server
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def close(self):
        for server in self.listeners.values(): server.shutdown(); server.server_close()
        self.listeners = {}

def _relay(a, b, still=None, again=None, silent=None, now=time.monotonic):
    """Bytes both ways until either side ends, both are silent too long, or still() says the host
    is no longer let through; it is asked every `again` seconds, also while bytes flow.
    -> (from a, from b, why it was ended here or None)."""
    counts = {a: 0, b: 0}
    again, silent = AGAIN if again is None else again, MOST if silent is None else silent
    spoke = asked = now()
    try:
        # poll, not select: select takes no file whose number is 1024 or more.
        by, waits = {a.fileno(): a, b.fileno(): b}, select.poll()
        for s in (a, b): waits.register(s, select.POLLIN)
        while True:
            ready = waits.poll(again * 1000)
            if still is not None and now() - asked >= again:
                asked = now()
                if not still(): return counts[a], counts[b], 'no-longer-let-through'
            if not ready:
                if now() - spoke >= silent: return counts[a], counts[b], 'silent'
                continue
            spoke = now()
            for number, what in ready:
                if what & select.POLLNVAL: return counts[a], counts[b], None
                s = by[number]; data = s.recv(65536)
                if not data: return counts[a], counts[b], None
                (b if s is a else a).sendall(data); counts[s] += len(data)
    except (OSError, ValueError): pass
    return counts[a], counts[b], None

def _handler(out, agent):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = WAIT                 # a request that does not arrive in this time is dropped
        def log_error(self, *a): pass  # one that did not arrive: nothing of it is written
        def log_message(self, *a): pass

        def carry(self, verdict, up, where, host, port):
            """Pass bytes both ways for as long as the host is let through, and write the line."""
            try: sent, back, why = _relay(self.connection, up, lambda: out.still(agent, host, port))
            finally: up.close()
            out.log(f'agent={agent} host={where} {verdict} in={sent} out={back}' + (f' ended={why}' if why else ''))

        def refuse(self, why, where, status=403, text=None):
            body = (text or f'nobby: the agent "{agent}" may not reach this host ({why}). Its list: nobby network show {agent}\n').encode()
            self.send_response(status); self.send_header('Content-Type', 'text/plain'); self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close'); self.end_headers(); self.wfile.write(body); self.close_connection = True
            out.log(f'agent={agent} host={where} refused={why}')

        def reach(self, host, port):
            """Decide and connect -> (the verdict, the connection), or None when it was refused."""
            where = f'{host.lower().rstrip(".")}:{port}'
            try: verdict, address = out.decide(agent, host, port)
            except Refused as e: return self.refuse(e.why, where)
            try: return verdict, out.connect(address, port), where
            except OSError: return self.refuse('no-answer', where)

        def do_CONNECT(self):
            host, _, port = self.path.rpartition(':')
            if not host or not port.isdigit(): return self.refuse('not-a-host', self.path[:80].split('/')[0])
            got = self.reach(host.strip('[]'), int(port))
            if not got: return
            verdict, up, where = got
            self.send_response(200, 'Connection established'); self.end_headers(); self.close_connection = True
            self.carry(verdict, up, where, host.strip('[]'), int(port))

        def plain(self):
            url = urllib.parse.urlsplit(self.path)
            if url.scheme != 'http' or not url.hostname: return self.refuse('not-a-host', '-')
            # How long the request is has to be said once and plainly: the proxy passes on that many
            # bytes and no more. One sent in pieces, or with two lengths, is refused, not guessed at.
            lengths = {v.strip() for v in self.headers.get_all('Content-Length') or []}
            if self.headers.get('Transfer-Encoding') or len(lengths) > 1 or any(not v.isdigit() for v in lengths):
                return self.refuse('framing', f'{url.hostname.lower()}:{url.port or 80}', 400,
                                   'nobby: the egress proxy takes a plain request whose length is given once, with Content-Length\n')
            # RFC 9112 section 5.2: a proxy that receives a header line folded over more than one line
            # (obs-fold) rejects the request or replaces the fold. The continuation line would reach
            # the upstream server as received, and a server that reads it as a header line of its own
            # would be given a header the agent chose, a second Host among them (#57).
            if any('\r' in v or '\n' in v for v in self.headers.values()):
                return self.refuse('framing', f'{url.hostname.lower()}:{url.port or 80}', 400,
                                   'nobby: the egress proxy refuses a plain request with a header line folded over more than one line (obs-fold)\n')
            host, port = url.hostname, url.port or 80
            got = self.reach(host, port)
            if not got: return
            verdict, up, where = got
            self.close_connection = True
            size, sent, why, asked = int(next(iter(lengths), 0)), 0, None, time.monotonic()
            try:
                head = [f'{self.command} {url.path or "/"}{"?" + url.query if url.query else ""} HTTP/1.1']
                # RFC 9112 section 3.2.2: a proxy that receives an absolute-form request target ignores the
                # received Host field and sends one built from the request target. That is the host and
                # port decide() authorized, so the upstream server cannot be given another name (#48).
                named = f'[{host}]' if ':' in host else host
                head += [f'Host: {named}' if port == 80 else f'Host: {named}:{port}']
                head += [f'{k}: {v}' for k, v in self.headers.items() if k.lower() not in ('host', 'proxy-connection', 'proxy-authorization', 'connection', 'keep-alive')]
                up.sendall(('\r\n'.join(head + ['Connection: close', '', ''])).encode('latin-1'))
                while sent < size:           # the body in pieces as it arrives, never whole
                    # Re-checked every few seconds, as an open connection is: a body is forwarded only while its host is allowed.
                    if time.monotonic() - asked >= AGAIN:
                        asked = time.monotonic()
                        if not out.still(agent, host, port): why = 'no-longer-let-through'; break
                    data = self.rfile.read1(min(size - sent, PIECE))       # what has arrived, without waiting for a whole piece
                    if not data: why = 'broke-off'; break
                    up.sendall(data); sent += len(data)
            except (OSError, ValueError): why = 'broke-off'
            if why:
                up.close(); out.log(f'agent={agent} host={where} {verdict} in={sent} out=0 ended={why}'); return
            self.carry(verdict, up, where, host, port)
        do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = plain
    return Handler

class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """One agent's listener. slots: the connections it may hold at once; one more is refused at
    once, in a line written at most every ten seconds, so that an agent cannot fill the journal."""
    daemon_threads = True; allow_reuse_address = True
    note, agent, slots, room, _told = None, '-', None, None, 0.0
    def handle_error(self, request, client_address):
        if self.note: self.note(f'agent=- ended={sys.exc_info()[0].__name__}')
    def turn_away(self, request, why):
        try: request.settimeout(1); request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
        except OSError: pass
        self.shutdown_request(request)
        if self.note and time.monotonic() - self._told >= 10:
            self._told = time.monotonic(); self.note(f'agent={self.agent} host=- refused={why}')
    def give_back(self):
        for held in (self.slots, self.room):
            if held is not None: held.release()
    def process_request(self, request, client_address):
        if self.slots is not None and not self.slots.acquire(blocking=False): return self.turn_away(request, 'too-many-connections')
        if self.room is not None and not self.room.acquire(blocking=False):
            if self.slots is not None: self.slots.release()
            return self.turn_away(request, 'too-many-connections-in-all')
        try: super().process_request(request, client_address)
        except BaseException:                 # no thread could be started for it: what it held is given back
            self.give_back(); raise
    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally: self.give_back()

def _settings():
    """[host-proxy] in /etc/nobby-agents/host-proxy.conf -> {port, connections, total}; each as it
    is without a file or a line: PORT, CONNECTIONS for the connections one agent may hold at once,
    and TOTAL for those all agents together may hold."""
    source = paths.etc(SETTINGS + '.conf')
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except FileNotFoundError: return {'port': PORT, 'connections': CONNECTIONS, 'total': TOTAL}
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    got = config.check(sections.get(SETTINGS, {}), {'port': 'optional', 'connections': 'optional', 'total': 'optional'}, source, SETTINGS)
    def number(key, unset, least, most):
        text = got.get(key) or str(unset)
        if not text.isdigit() or not least <= int(text) <= most: raise config.ConfigError(f'{source} [{SETTINGS}]: "{key}" is a whole number from {least} to {most}')
        return int(text)
    return {'port': number('port', PORT, 1024, 65535), 'connections': number('connections', CONNECTIONS, 1, 4096), 'total': number('total', TOTAL, 1, 65536)}

def settings():
    """The port of the egress proxy, from its settings; PORT when there is no file."""
    return _settings()['port']

def run():
    """The service. Exit status 2 when its settings are wrong, and the unit does not restart it."""
    try: s = _settings(); out = Out(s['port'], connections=s['connections'], total=s['total'])
    except config.ConfigError as e:
        print(f'host-proxy: {e}', file=sys.stderr); return 2
    out.log(f'the egress proxy, on port {out.port} at each agent\'s own address, {out.connections} connections at once for each agent, {out.total} for all'
            + (f' ({s["total"]} were asked for; the open files it may have allow no more)' if out.total < s['total'] else ''))
    while True:
        out.scan(); time.sleep(2)

if __name__ == '__main__': sys.exit(run())
