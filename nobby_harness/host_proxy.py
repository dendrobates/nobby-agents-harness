# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The way out: the one route to other machines for an agent whose network is limited.

An agent whose unit may reach this machine's own addresses and nothing else (nobby-hosts limit)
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
The last two are nobby-hosts' own, kept here with the rest; the proxy does not go by them.
A name is a host, or "*." and a name of two parts or more for every host under it; never "*" for
everything. A host is reached on ports 443 and 80; another port is written with it. A numeric
address is reached only when it is written out. A name that leads to an address of this machine
or of a private network is refused, so that a listed name cannot be turned into a way in.

While it watches, every host is let through and written down, for the owner to make the list
from; the watch ends by itself. A file that does not read lets nothing through.

One line is written for each request: the agent, the host and port, and whether it was allowed,
watched or refused and why. Never a path, a header or any content.

What it does not prevent: a program that is not an agent under the harness asking at any of the
addresses; an agent sending what it holds to a host on its own list; and, where the owner opened
the name service for an agent, that agent sending a little out in the names it looks up.

run() is the service, nobby-host-proxy.service: it reads [host-proxy] port in
/etc/nobby-agents/host-proxy.conf. nobby-hosts (hosts_cli.py) is the command for a person.
"""
import http.server, ipaddress, os, re, select, socket, socketserver, sys, threading, time, urllib.parse
from . import config, paths

PORT = 9401
PORTS = (443, 80)              # the ports a listed host is reached on, unless the line names one
SETTINGS = 'host-proxy'
LABEL = r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
HOST = re.compile(rf'{LABEL}(\.{LABEL})*\Z')
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
MOST = 300                     # seconds a connection may be silent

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
    if text == '*' or text in ('*.', ''): raise ValueError('"*" would let every host through, and no line can: an agent\'s network is opened with nobby-hosts open')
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
    """An agent's file -> {address, rules, watch}. config.ConfigError when it does not read."""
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
    def __init__(self, port=PORT, log=None, clock=time.time, resolve=None, connect=None, outside=None):
        self.port, self.clock = port, clock
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.resolve = resolve or (lambda host, port: [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)])
        self.connect = connect or (lambda address, port: socket.create_connection((address, port), timeout=30))
        self.outside = outside or _outside      # whether an address is neither this machine's nor a private network's
        self.listeners, self._files, self._lock, self._said = {}, {}, threading.Lock(), {}

    def of(self, agent):
        """An agent's file as it is now, read again when it changed. A file that does not read is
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
            self._said.pop(agent, None); server.note = self.log
            self.listeners[agent] = server
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def close(self):
        for server in self.listeners.values(): server.shutdown(); server.server_close()
        self.listeners = {}

def _relay(a, b):
    """Bytes both ways until either side ends -> (from a, from b)."""
    counts = {a: 0, b: 0}
    try:
        while True:
            ready, _, bad = select.select([a, b], [], [a, b], MOST)
            if bad or not ready: break
            for s in ready:
                data = s.recv(65536)
                if not data: return counts[a], counts[b]
                (b if s is a else a).sendall(data); counts[s] += len(data)
    except OSError: pass
    return counts[a], counts[b]

def _handler(out, agent):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *a): pass

        def refuse(self, why, where):
            body = f'nobby: the agent "{agent}" may not reach this host ({why}). Its list: nobby-hosts list {agent}\n'.encode()
            self.send_response(403); self.send_header('Content-Type', 'text/plain'); self.send_header('Content-Length', str(len(body)))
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
            sent, back = _relay(self.connection, up); up.close()
            out.log(f'agent={agent} host={where} {verdict} in={sent} out={back}')

        def plain(self):
            url = urllib.parse.urlsplit(self.path)
            if url.scheme != 'http' or not url.hostname: return self.refuse('not-a-host', '-')
            got = self.reach(url.hostname, url.port or 80)
            if not got: return
            verdict, up, where = got
            self.close_connection = True
            try:
                size = int(self.headers.get('Content-Length') or 0)
                head = [f'{self.command} {url.path or "/"}{"?" + url.query if url.query else ""} HTTP/1.1']
                head += [f'{k}: {v}' for k, v in self.headers.items() if k.lower() not in ('proxy-connection', 'proxy-authorization', 'connection', 'keep-alive')]
                up.sendall(('\r\n'.join(head + ['Connection: close', '', ''])).encode('latin-1') + (self.rfile.read(size) if size else b''))
                sent, back = _relay(self.connection, up)
            except (OSError, ValueError): sent = back = 0
            up.close()
            out.log(f'agent={agent} host={where} {verdict} in={sent} out={back}')
        do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = plain
    return Handler

class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True; allow_reuse_address = True
    note = None
    def handle_error(self, request, client_address):
        if self.note: self.note(f'agent=- ended={sys.exc_info()[0].__name__}')

def settings():
    """[host-proxy] port in /etc/nobby-agents/host-proxy.conf -> the port; PORT when there is no file."""
    source = paths.etc(SETTINGS + '.conf')
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except FileNotFoundError: return PORT
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    got = config.check(sections.get(SETTINGS, {}), {'port': 'optional'}, source, SETTINGS)
    port = got.get('port') or str(PORT)
    if not port.isdigit() or not 1024 <= int(port) <= 65535: raise config.ConfigError(f'{source} [{SETTINGS}]: "port" is a whole number from 1024 to 65535')
    return int(port)

def run():
    """The service. Exit status 2 when its settings are wrong, and the unit does not start it again."""
    try: out = Out(settings())
    except config.ConfigError as e:
        print(f'host-proxy: {e}', file=sys.stderr); return 2
    out.log(f'the way out, on port {out.port} at each agent\'s own address')
    while True:
        out.scan(); time.sleep(2)

if __name__ == '__main__': sys.exit(run())
