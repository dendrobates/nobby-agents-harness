# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The egress proxy: the only route to other machines for an agent whose network is limited.

An agent whose unit may reach loopback addresses and nothing else (nobby network limit) finds
this proxy through the proxy variables, and reaches a host only through it. The proxy forwards
a request when the host is on that agent's list, and refuses it otherwise.

Who the caller is (docs/design/agent-identity.md). The systemd unit of the peer is read from the
kernel when a connection is accepted (peer.py), before anything is read from it. Each agent has
an address of its own in 127.0.0.0/8 for the proxy, and its unit may reach that one and no other
agent's. A connection at the address of the agent NAME is served when it comes from
agent-NAME.service or a transient unit of `nobby run NAME`; a command of `sudo nobby exec NAME`
is a process of that unit. The address of the telemetry proxy's list, nobby-telemetry, is served
for nobby-telemetry-proxy.service alone. Every other connection is answered 403 at once and
closed: one from a process in no agent's unit, and one from the unit of another agent than the
address's. So the address no longer identifies the caller, and a process that can reach an
agent's address cannot use that agent's list.

An agent's file, /etc/nobby-agents/hosts/AGENT.conf, section [hosts]:
    address = 127.0.1.5              the address the proxy listens at for this agent
    names = api.example.com *.example.org example.net:8443
    watch = 1796300000               optional: until this time (seconds), allow every host
    resolver = open                  optional: the agent's unit lets it reach systemd-resolved
    kind = openclaw                  optional: the agent is one the harness knows (nobby_harness/agents)
The last two belong to nobby network, stored here with the rest; the proxy ignores them.
A name is a host, or "*." and a name of two labels or more for every host under it; never "*"
for everything. A host is reached on ports 443 and 80; another port is written with it. A port
is 1 to 65535 in ASCII digits; a request with another port is refused as not-a-host. A
numeric address is reached only when it is listed literally. An IPv4 address is written in dotted
decimal with four parts: a host of one to four parts that are each a decimal, octal (leading 0)
or hexadecimal (0x) number, the forms inet_aton() reads as an address, is refused as not-a-host
in a request, and in a list it is an entry that cannot be parsed. A name that resolves to a loopback
or private address is refused, so that a listed name cannot be used for DNS rebinding into the
local network.

While it watches, every host is allowed and logged, for the owner to build the list from; the
watch ends by itself. A file that cannot be parsed allows nothing.

One line is logged for each request: the agent, the host and port, and whether it was allowed,
watched or refused and why. Never a path, a header or any content.

A connection is relayed for as long as its host is allowed: every few seconds an open connection
is re-checked, against the agent's list and its watch as they are then, and is closed when the
host is no longer allowed. So a host removed from the list, and a watch that has ended, close
the connections made under them; no name is resolved for that. That applies while the body of a
plain request is forwarded, too. The connection is closed within a few seconds; where a write
to a peer that has stopped reading is blocked, or the agent sends its body slowly, within about half
a minute, which is the timeout of one read or one write.

What one agent can take from the others is bounded. Each agent has its own listener and a limit
of connections at once (128, or `connections` in the settings); one more is refused immediately.
All agents together may hold 1024 (`total`), and no more than the service's open file limit
allows, three file descriptors for each connection: its own, the one to the host, and one that
the lookup of its caller's unit opens for a moment. So it takes several agents at their limit to
fill it, never one. BACKLOG connections wait to be accepted at each address. A connection that is silent for half a minute while its request arrives is
dropped; an agent that sends its request slowly occupies one of its own connections and no
other agent's. The body of a plain request is forwarded in chunks as it arrives and is never
buffered whole. After the request only the response is relayed: what the client sends after the
body does not reach the host, and Upgrade, TE and Trailer are not forwarded. A plain request gives its length once, with Content-Length: one with
Transfer-Encoding, with two different Content-Length values, or with a folded header line is
refused.

Connections turned away before a request is read are logged as counts, one line for each agent,
reason and unit at most every TELL seconds, so that a program that connects in a loop cannot fill
the journal.

One span is sent for each request of an agent unit (docs/design/proxy-spans.md), to
nobby-telemetry-proxy.service through harness_spans.Sender: when the connection closes, when
the request is refused, and for a connection in progress when the service stops. It has the
host and port, the verdict and the bytes relayed, and never a path, a header or any content.
A connection turned away before a request is read has no span, and neither has one of the
telemetry proxy's own list. A refusal past REFUSALS for one agent in WINDOW seconds
(harness_spans.py) has no span and is counted in a line.

What it does not prevent: an agent sending what it holds to a host on its own list; a process
that root or the agent's own unit starts inside that unit using the agent's list: it is the
agent; and, where the owner allowed DNS for an agent, that agent exfiltrating data in DNS queries.

run() is the service, nobby-host-proxy.service: it reads [host-proxy] port, connections and total
in /etc/nobby-agents/host-proxy.conf. Before it serves it looks up one connection of its own;
when that fails it exits with status UNIDENTIFIED, and the unit has failed and is not restarted.
nobby network (hosts_cli.py) is the command for a person.
"""
import http.server, ipaddress, os, re, resource, select, signal, socket, socketserver, sys, threading, time, urllib.parse
from . import __version__, config, harness_spans as hs, paths, peer as peers

PORT = 9401
PORTS = (443, 80)              # the ports a listed host is reached on, unless the entry names one
SETTINGS = 'host-proxy'
LABEL = r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
HOST = re.compile(rf'{LABEL}(\.{LABEL})*\Z')
PART = r'(0x[0-9a-f]*|[0-9]+)'
NUMBER = re.compile(rf'{PART}(\.{PART}){{0,3}}\Z')   # one to four parts, each decimal, octal or hexadecimal: what inet_aton() and getaddrinfo() may read as an IPv4 address
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
MOST = 300                     # seconds a connection may be silent
AGAIN = 5                      # seconds between checks that an open connection's host is still allowed
WAIT = 30                      # seconds a request may take to arrive, and the timeout of one write
CONNECTIONS = 128              # the connections one agent may hold at once, unless the settings set another number
TOTAL = 1024                   # the connections all agents together may hold, unless the settings set another number
PIECE = 65536                  # the bytes of a request's body buffered at a time
BACKLOG = 128                  # the connections that wait to be accepted at one agent's address
LINGER = 1                     # seconds a connection that is turned away has to read its answer
CLOSING = 16                   # connections that are turned away and wait those seconds, for all agents; one more is closed at once
TELL = 10                      # seconds between lines that count the connections turned away
KINDS = 16                     # the distinct lines of one such interval; the rest are counted in one
UNIDENTIFIED = 4               # run()'s status when it cannot determine the unit of a connection's peer
STOP = 3                       # seconds the spans of the connections in progress have to be sent when the service stops
ENDS = ('no-longer-allowed', 'silent')     # why the proxy closed a connection, as nobby.end on its span
SERVICES = {'nobby-telemetry': 'nobby-telemetry-proxy.service'}    # a list that is no agent's -> the one unit it is served for

class Refused(Exception):
    def __init__(self, why): super().__init__(why); self.why = why

def directory(): return paths.etc('hosts')
def file_of(agent): return os.path.join(directory(), f'{agent}.conf')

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
        if not (p.isascii() and p.isdigit()) or not 1 <= int(p) <= 65535: raise ValueError(f'"{text}:{p}": a port is a number from 1 to 65535')
        port = int(p)
    if text == '*' or text in ('*.', ''): raise ValueError('"*" would allow every host, and no entry can: remove an agent\'s limit with nobby network open')
    if _address(text): return text, port
    if NUMBER.match(text): raise ValueError(f'"{text}": an IPv4 address is written in dotted decimal with four parts, such as 192.0.2.10')
    if text.startswith('*.'):
        rest = text[2:]
        if '*' in rest or not HOST.match(rest) or '.' not in rest:
            raise ValueError(f'"{text}": after "*." comes a name of two labels or more, such as *.example.com')
        return text, port
    if '*' in text or not HOST.match(text): raise ValueError(f'"{text}" is not the name of a host')
    return text, port

class Rules:
    """An agent's list. allows(host, port) -> whether an entry allows that host and port."""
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

def read(agent, source=None):
    """An agent's file -> {address, rules, watch}. config.ConfigError when it cannot be parsed.
    source: the file's path, for a caller that does not take the directory from paths.etc()."""
    source = source or file_of(agent)
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    for s in sections:
        if s != 'hosts': raise config.ConfigError(f'{source}: [{s}] is not a section here; it has [hosts]')
    got = config.check(sections.get('hosts', {}), {'address': 'required', 'names': 'optional', 'watch': 'optional', 'resolver': 'optional', 'kind': 'optional'}, source, 'hosts')
    at = _address(got['address'])
    if at is None or not at.is_loopback or at.version != 4: raise config.ConfigError(f'{source} [hosts]: "address" is an IPv4 loopback address, in 127.0.0.0/8')
    try: rules = Rules((got.get('names') or '').split())
    except ValueError as e: raise config.ConfigError(f'{source} [hosts]: "names": {e}')
    watch = got.get('watch') or '0'
    if not (watch.isascii() and watch.isdigit()): raise config.ConfigError(f'{source} [hosts]: "watch" is a time in seconds')
    if got.get('resolver') not in (None, '', 'open'): raise config.ConfigError(f'{source} [hosts]: "resolver" is "open" or is left out')
    return {'address': str(at), 'rules': rules, 'watch': int(watch), 'resolver': got.get('resolver') == 'open', 'kind': got.get('kind') or None}

def agents():
    try: found = os.listdir(directory())
    except OSError: return []
    return sorted(n[:-5] for n in found if n.endswith('.conf') and AGENT.match(n[:-5]))

def _outside(address):
    """Whether an address a name resolved to is one of the public Internet: globally reachable by the
    registries of special-purpose addresses, and neither multicast nor reserved. An IPv4-mapped IPv6
    address is judged as its IPv4 address. The earlier form listed what an address must not be, and
    100.64.0.0/10 (shared address space, RFC 6598, which overlay networks and cloud networks assign)
    was in none of those ranges."""
    a = ipaddress.ip_address(address)
    a = getattr(a, 'ipv4_mapped', None) or a
    return a.is_global and not (a.is_multicast or a.is_reserved)

class Out:
    """The rules and the listeners. port: the port at each agent's address (0: any, for a test)."""
    def __init__(self, port=PORT, log=None, clock=time.time, resolve=None, connect=None, outside=None, connections=CONNECTIONS, total=TOTAL, peer=None, spans=None, units=None):
        self.port, self.clock, self.connections = port, clock, connections
        # spans: a harness_spans.Sender, or None to send no span. units: what a span needs of an agent unit.
        self.spans, self.units, self.limit = spans, units or hs.Units(), hs.Limit()
        self._active, self._ticket, self._spans_told = {}, 0, time.monotonic()    # the requests in progress, for stop()
        self.peer = peer or peers.of            # a connection -> peer.Peer, or peer.Unknown
        self._turned, self._more, self._told = {}, 0, 0.0
        # A connection takes three file descriptors: its own, the one to the host, and for a moment the
        # one that looks up its caller's unit. No more are accepted than the service's open file limit
        # allows, with room left for the listeners.
        self.total = max(1, min(total, (resource.getrlimit(resource.RLIMIT_NOFILE)[0] - 320) // 3))
        self.room = threading.BoundedSemaphore(self.total)
        self.closing = threading.BoundedSemaphore(CLOSING)
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.resolve = resolve or (lambda host, port: [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)])
        self.connect = connect or (lambda address, port: socket.create_connection((address, port), timeout=30))
        self.outside = outside or _outside      # whether an address is neither loopback nor private
        self.listeners, self._files, self._lock, self._said = {}, {}, threading.Lock(), {}

    def of(self, agent):
        """An agent's file as it is now, re-read when it changed. A file that cannot be parsed is
        logged once and allows nothing."""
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

    def caller(self, agent, connection):
        """The peer of a connection accepted at this agent's address -> the peer.Peer. Refused unless
        it is in this agent's unit, or, for a list in SERVICES, in that unit."""
        try: who = self.peer(connection)
        except Exception: raise Refused('unidentified') from None       # peer.Unknown, and any other failure of the lookup
        if agent in SERVICES: mine = who.unit == SERVICES[agent]
        else: mine = who.agent == agent
        if mine: return who
        e = Refused('unit-of-another-agent' if who.agent is not None else 'no-agent-unit'); e.unit = who.unit or '-'; raise e

    def turned(self, agent, why, unit=None):
        """Counts one connection turned away before a request was read."""
        key = (agent, why, unit)
        with self._lock:
            if key in self._turned or len(self._turned) < KINDS: self._turned[key] = self._turned.get(key, 0) + 1
            else: self._more += 1

    def tell(self, now=False):
        """Logs the connections turned away since the last lines, when TELL seconds have passed or now is set."""
        with self._lock:
            if not (self._turned or self._more) or (not now and time.monotonic() - self._told < TELL): return
            turned, more, self._turned, self._more, self._told = self._turned, self._more, {}, 0, time.monotonic()
        for (agent, why, unit), n in sorted(turned.items(), key=str):
            self.log(f'agent={agent} host=- refused={why} n={n}' + (f' unit={unit}' if unit else ''))
        if more: self.log(f'agent=- host=- refused=turned-away n={more}')

    def decide(self, agent, host, port):
        """Whether this agent may reach this host and port now -> ('allowed' or 'watched', the
        address to connect to). Refused with the reason."""
        mine = self.of(agent)
        if mine is None: raise Refused('no-list')
        host = host.lower().rstrip('.')
        numeric = _address(host) is not None
        # A host of the form NUMBER that is not dotted decimal with four parts (3221225994, 0xc000020a, 192.0.522, 0300.0.2.10)
        # has the form of a host name, and getaddrinfo() would return the address it denotes with no query (#108).
        if not numeric and (not HOST.match(host) or NUMBER.match(host)): raise Refused('not-a-host')
        listed = mine['rules'].allows(host, port)
        watching = mine['watch'] > self.clock()
        if numeric:                              # an address is reached only when it is listed literally, also while watching
            if not mine['rules'].written_out(host): raise Refused('ip-address-not-allowed')
            if not listed: raise Refused('host-not-allowed')
            return 'allowed', host
        if not listed and not watching: raise Refused('host-not-allowed')
        try: found = self.resolve(host, port)
        except OSError: raise Refused('no-such-host') from None
        if not found: raise Refused('no-such-host')
        if not all(self.outside(a) for a in found): raise Refused('resolves-to-private-address')
        return ('allowed' if listed else 'watched'), found[0]

    def still(self, agent, host, port):
        """Whether a host that was allowed is allowed now, by the agent's list and its watch
        as they are now. No name is resolved. A file that is missing or cannot be parsed allows nothing."""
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
            server._lock, server._others = threading.Lock(), set()
            server.slots, server.room = threading.BoundedSemaphore(self.connections), self.room
            self.listeners[agent] = server
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def begin(self, **request):
        """A request is in progress -> its ticket. request: the arguments of span() known at its start."""
        with self._lock: self._ticket += 1; self._active[self._ticket] = request; return self._ticket

    def end(self, ticket):
        """The request is over -> what begin() was given, or None when stop() has sent its span or it has ended before."""
        with self._lock: return self._active.pop(ticket, None)

    def span(self, who, began, method, where, verdict, tally=None, error=None, end=None):
        """Send the span of one request (docs/design/proxy-spans.md). who: the peer.Peer. began: its
        start, nanoseconds since the epoch. where: HOST:PORT as in the logged line. verdict:
        allowed, watched or refused. tally: [bytes from the agent, bytes to it], as they are when
        this is called. error: error.type, the reason of a refusal. end: nobby.end. No span for a
        caller that is no agent's unit. Never raises."""
        if self.spans is None or who is None or who.agent is None: return
        try:
            mode, off = self.units.of(who.unit, who.invocation_id)
            if off: return
            trace, parent = hs.context(None, who.unit, who.invocation_id, mode)
            host, _, port = where.rpartition(':')
            known = bool(host) and port.isascii() and port.isdigit()
            attrs = {'http.request.method': method, 'server.address': host if known else None, 'server.port': int(port) if known else None,
                     'nobby.network.verdict': verdict, 'nobby.network.bytes_sent': tally[0] if tally else None,
                     'nobby.network.bytes_received': tally[1] if tally else None, 'nobby.end': end,
                     'gen_ai.agent.name': who.agent, 'nobby.unit': who.unit, 'nobby.run_id': who.invocation_id,
                     'nobby.version': __version__, 'error.type': error}
            self.spans.put(hs.span(method or 'request', trace, began, time.time_ns(), attrs, parent=parent, error=error))
        except Exception as e: self.log(f'agent={who.agent} span-not-built={type(e).__name__}')

    def tick(self, now=False):
        """Log the refusals that had no span, and every hs.TELL seconds the spans that were not sent."""
        for agent, n in sorted(self.limit.skipped().items()): self.log(f'agent={agent} spans-not-sent=refusal-limit n={n}')
        if self.spans is not None and (now or time.monotonic() - self._spans_told >= hs.TELL):
            self._spans_told = time.monotonic()
            line = hs.line(self.spans.said())
            if line: self.log(f'agent=- {line}')

    def stop(self, wait=STOP):
        """The service stops: the span of each request in progress is sent with nobby.end, and the
        sender has `wait` seconds for what is queued."""
        with self._lock: left, self._active = self._active, {}
        for request in left.values(): self.span(end=hs.STOPPED, **request)
        if self.spans is not None: self.spans.close(wait)
        self.tick(now=True)

    def close(self):
        for server in self.listeners.values(): server.shutdown(); server.server_close()
        self.listeners = {}
        self.tell(now=True)

def _relay(a, b, still=None, again=None, silent=None, now=time.monotonic, tally=None, oneway=False):
    """Relay bytes both ways until either side closes, both are silent too long, or still() says the host
    is no longer allowed; it is called every `again` seconds, also while bytes flow.
    -> (from a, from b, why it was closed here or None). tally: a list [from a, from b] that is
    added to as bytes are relayed, for a reader in another thread.
    oneway: relay from b to a only and never read a. That is the relay after a plain request: the request was
    forwarded with its Content-Length, so whatever the client sends after it, a second request with another
    Host among it, is not part of what the proxy authorized and does not reach the upstream server."""
    counts = {a: 0, b: 0}
    again, silent = AGAIN if again is None else again, MOST if silent is None else silent
    spoke = asked = now()
    try:
        # poll, not select: select takes no file descriptor of 1024 or more.
        by, waits = {a.fileno(): a, b.fileno(): b}, select.poll()
        for s in ((b,) if oneway else (a, b)): waits.register(s, select.POLLIN)
        while True:
            ready = waits.poll(again * 1000)
            if still is not None and now() - asked >= again:
                asked = now()
                if not still(): return counts[a], counts[b], 'no-longer-allowed'
            if not ready:
                if now() - spoke >= silent: return counts[a], counts[b], 'silent'
                continue
            spoke = now()
            for number, what in ready:
                if what & select.POLLNVAL: return counts[a], counts[b], None
                s = by[number]; data = s.recv(65536)
                if not data: return counts[a], counts[b], None
                (b if s is a else a).sendall(data); counts[s] += len(data)
                if tally is not None: tally[0 if s is a else 1] += len(data)
    except (OSError, ValueError): pass
    return counts[a], counts[b], None

def _handler(out, agent):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = WAIT                 # a request that does not arrive in this time is dropped
        def log_error(self, *a): pass  # a request that did not arrive: nothing of it is logged
        def log_message(self, *a): pass

        def setup(self):
            # Whether the caller is this address's agent, once for the connection and before anything is read from it.
            super().setup()
            self.early, self.who, self.began, self.ticket, self.tally = None, None, time.time_ns(), None, [0, 0]
            try: self.who = out.caller(agent, self.connection)
            except Refused as e: self.early = e

        def done(self, why=None):
            """The request is over: its span is sent, unless stop() has sent it. why: why the proxy closed it."""
            request = out.end(self.ticket) if self.ticket is not None else None
            if request: out.span(end=why if why in ENDS else None, **request)

        def finish(self):
            try: self.done()                    # a request that ended with an exception still has its span
            finally: super().finish()

        def handle(self):
            if self.early is None: return super().handle()
            # Turned away before a request is read. The answer is written, the sending side is closed, and
            # what the peer sends in the next LINGER seconds is discarded: closing with bytes unread would
            # reset the connection, and the peer would not receive the answer.
            e = self.early
            said = {'unidentified': 'the egress proxy could not determine the systemd unit this connection comes from',
                    'no-agent-unit': f'this connection does not come from the unit of the agent "{agent}", whose address this is. To run a command inside an agent: sudo nobby exec AGENT -- COMMAND',
                    'unit-of-another-agent': f'this connection comes from the unit of another agent than "{agent}", whose address this is'}[e.why]
            body = f'nobby: {said}\n'.encode()
            out.turned(agent, e.why, getattr(e, 'unit', None))
            # It holds none of this agent's connections and none of the proxy's while it is answered: a caller that is
            # turned away could otherwise keep every agent from the proxy by opening connections (issue 109). At most
            # CLOSING such connections wait to be read from; one more is answered and closed at once, and its peer
            # may then get a reset in place of the answer.
            self.server.turned_away(self.connection)
            waits = out.closing.acquire(blocking=False)
            try:
                self.connection.settimeout(LINGER)
                self.connection.sendall(b'HTTP/1.1 %d Refused\r\nContent-Type: text/plain\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % (503 if e.why == 'unidentified' else 403, len(body)) + body)
                if waits:
                    self.connection.shutdown(socket.SHUT_WR)
                    until = time.monotonic() + LINGER             # one deadline: each read gets what is left of it
                    while True:
                        left = until - time.monotonic()
                        if left <= 0: break
                        self.connection.settimeout(left)
                        if not self.connection.recv(65536): break
            except OSError: pass
            finally:
                if waits: out.closing.release()

        def carry(self, verdict, up, where, host, port, oneway=False):
            """Relay bytes both ways, or with oneway from the host only, for as long as the host is allowed, and log the line."""
            why = None
            try: sent, back, why = _relay(self.connection, up, lambda: out.still(agent, host, port), tally=self.tally, oneway=oneway)
            finally: up.close(); self.done(why)
            out.log(f'agent={agent} host={where} {verdict} in={sent} out={back}' + (f' ended={why}' if why else ''))

        def refuse(self, why, where, status=403, text=None):
            body = (text or f'nobby: the agent "{agent}" may not reach this host ({why}). Its list: nobby network show {agent}\n').encode()
            self.send_response(status); self.send_header('Content-Type', 'text/plain'); self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close'); self.end_headers(); self.wfile.write(body); self.close_connection = True
            out.log(f'agent={agent} host={where} refused={why}')
            if self.who is not None and self.who.agent is not None and out.limit.allow(agent):
                out.span(self.who, self.began, self.command, where, 'refused', error=why)

        def reach(self, host, port):
            """Decide and connect -> (the verdict, the connection), or None when it was refused."""
            where = f'{host.lower().rstrip(".")}:{port}'
            try: verdict, address = out.decide(agent, host, port)
            except Refused as e: return self.refuse(e.why, where)
            # The host is one the agent may reach, and the connection to it failed. That is answered
            # 502, or 504 when it timed out, and never 403: a client of a plain HTTP request
            # would read a 403 as the host's own answer.
            try: up = out.connect(address, port)
            except TimeoutError: return self.refuse('no-answer', where, 504, f'nobby: the agent "{agent}" may reach {where}, and the host did not accept the connection before the timeout.\n')
            except OSError as e: return self.refuse('no-answer', where, 502, f'nobby: the agent "{agent}" may reach {where}, and the connection to the host failed ({e.strerror or type(e).__name__}).\n')
            self.ticket = out.begin(who=self.who, began=self.began, method=self.command, where=where, verdict=verdict, tally=self.tally)
            return verdict, up, where

        def do_CONNECT(self):
            host, _, port = self.path.rpartition(':')
            if not host or not (port.isascii() and port.isdigit()) or not 1 <= int(port) <= 65535: return self.refuse('not-a-host', self.path[:80].split('/')[0])
            got = self.reach(host.strip('[]'), int(port))
            if not got: return
            verdict, up, where = got
            self.send_response(200, 'Connection established'); self.end_headers(); self.close_connection = True
            self.carry(verdict, up, where, host.strip('[]'), int(port))

        def plain(self):
            try: url = urllib.parse.urlsplit(self.path)
            except ValueError: return self.refuse('not-a-host', '-')     # urlsplit() raises for a target such as http://[x/
            try: port = 80 if url.port is None else url.port
            except ValueError: port = 0         # url.port raises for a port that is no number of ASCII digits, or is above 65535
            if url.scheme != 'http' or not url.hostname or not port: return self.refuse('not-a-host', '-')
            # The request's length has to be given once and unambiguously: the proxy forwards that many
            # bytes and no more. One with Transfer-Encoding, or with two lengths, is refused, not interpreted.
            lengths = {v.strip() for v in self.headers.get_all('Content-Length') or []}
            if 'Transfer-Encoding' in self.headers or len(lengths) > 1 or any(not (v.isascii() and v.isdigit()) for v in lengths):
                return self.refuse('framing', f'{url.hostname.lower()}:{url.port or 80}', 400,
                                   'nobby: the egress proxy accepts a plain request with one Content-Length and no Transfer-Encoding\n')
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
                # Upgrade, TE and Trailer go with Connection: the connection to the host is closed after one response and
                # carries the response only, so no upgrade to another protocol and no trailer is offered to the host.
                head += [f'{k}: {v}' for k, v in self.headers.items()
                         if k.lower() not in ('host', 'proxy-connection', 'proxy-authorization', 'connection', 'keep-alive', 'upgrade', 'te', 'trailer')]
                up.sendall(('\r\n'.join(head + ['Connection: close', '', ''])).encode('latin-1'))
                while sent < size:           # the body in chunks as it arrives, never buffered whole
                    # Re-checked every few seconds, as an open connection is: a body is forwarded only while its host is allowed.
                    if time.monotonic() - asked >= AGAIN:
                        asked = time.monotonic()
                        if not out.still(agent, host, port): why = 'no-longer-allowed'; break
                    data = self.rfile.read1(min(size - sent, PIECE))       # what has arrived, without waiting for a whole chunk
                    if not data: why = 'broke-off'; break
                    up.sendall(data); sent += len(data); self.tally[0] += len(data)
            except (OSError, ValueError): why = 'broke-off'
            if why:
                up.close(); out.log(f'agent={agent} host={where} {verdict} in={sent} out=0 ended={why}'); self.done(why); return
            # The response only: bytes the client sends after the request it gave a length for are not relayed (issue 108).
            self.carry(verdict, up, where, host, port, oneway=True)
        do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = plain
    return Handler

class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """One agent's listener. slots: the connections it may hold at once; one more is refused
    immediately, with a line logged at most every ten seconds, so that an agent cannot fill the journal."""
    daemon_threads = True; allow_reuse_address = True
    request_queue_size = BACKLOG
    note, agent, slots, room, _told = None, '-', None, None, 0.0
    def handle_error(self, request, client_address):
        if self.note: self.note(f'agent=- ended={sys.exc_info()[0].__name__}')
    def turn_away(self, request, why):
        try: request.settimeout(1); request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
        except OSError: pass
        self.shutdown_request(request)
        if self.note and time.monotonic() - self._told >= 10:
            self._told = time.monotonic(); self.note(f'agent={self.agent} host=- refused={why}')
    def give_back(self, request=None):
        """The connection holds none of the agent's connections and none of the proxy's any more. Called when its
        thread ends; for one that turned_away() already released it does nothing."""
        with self._lock:
            if request in self._others: self._others.discard(request); return
        for held in (self.slots, self.room):
            if held is not None: held.release()
    def turned_away(self, request):
        """A connection that is turned away because its caller is not this address's agent gives both back at once,
        before it is answered: a process outside the agent holds none of the agent's connections, and none of the
        connections all agents share."""
        with self._lock:
            if request in self._others: return
            self._others.add(request)
        for held in (self.slots, self.room):
            if held is not None: held.release()
    def process_request(self, request, client_address):
        if self.slots is not None and not self.slots.acquire(blocking=False): return self.turn_away(request, 'too-many-connections')
        if self.room is not None and not self.room.acquire(blocking=False):
            if self.slots is not None: self.slots.release()
            return self.turn_away(request, 'too-many-connections-total')
        try: super().process_request(request, client_address)
        except BaseException:                 # no thread could be started for it: its slot is released
            self.give_back(request); raise
    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally: self.give_back(request)

def _settings():
    """[host-proxy] in /etc/nobby-agents/host-proxy.conf -> {port, connections, total}; each with its default
    when there is no file or no line: PORT, CONNECTIONS for the connections one agent may hold at once,
    and TOTAL for those all agents together may hold."""
    source = paths.etc(SETTINGS + '.conf')
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except FileNotFoundError: return {'port': PORT, 'connections': CONNECTIONS, 'total': TOTAL}
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    got = config.check(sections.get(SETTINGS, {}), {'port': 'optional', 'connections': 'optional', 'total': 'optional'}, source, SETTINGS)
    def number(key, unset, least, most):
        text = got.get(key) or str(unset)
        if not (text.isascii() and text.isdigit()) or not least <= int(text) <= most: raise config.ConfigError(f'{source} [{SETTINGS}]: "{key}" is a whole number from {least} to {most}')
        return int(text)
    return {'port': number('port', PORT, 1024, 65535), 'connections': number('connections', CONNECTIONS, 1, 4096), 'total': number('total', TOTAL, 1, 65536)}

def settings():
    """The port of the egress proxy, from its settings; PORT when there is no file."""
    return _settings()['port']

def run():
    """The service. Exit status 2 when its settings are wrong, UNIDENTIFIED when it cannot determine the
    unit of a connection's peer. The unit restarts it after neither."""
    try: s = _settings(); out = Out(s['port'], connections=s['connections'], total=s['total'])
    except config.ConfigError as e:
        print(f'host-proxy: {e}', file=sys.stderr); return 2
    why = peers.check()
    if why is not None:
        print(f'host-proxy: the unit of a connection\'s peer cannot be determined ({why}), so no connection could be accepted, and this service does not start', file=sys.stderr)
        return UNIDENTIFIED
    out.log(f'the egress proxy, on port {out.port} at each agent\'s own address, {out.connections} connections at once for each agent, {out.total} for all'
            + (f' ({s["total"]} were requested; its open file limit allows no more)' if out.total < s['total'] else ''))
    out.spans = hs.Sender()
    # systemd stops the unit with SIGTERM. The spans of the connections in progress are sent before the process ends.
    try: signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    except ValueError: pass                                     # not the main thread
    try:
        while True:
            out.scan(); out.tell(); out.tick(); time.sleep(2)
    finally: out.stop()

if __name__ == '__main__': sys.exit(run())
