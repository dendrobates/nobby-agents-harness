# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The key proxy: it holds the keys of model services, so that an agent holds none.

An agent's own client is pointed at http://127.0.0.1:PORT/SERVICE, where SERVICE is a model
service (docs/model-access.md), and is given a token in place of the key. The proxy receives a
request for /SERVICE/..., looks the token up, and forwards the request to the service's own
URL with the real key added by the service's API module. The agent never holds the real key: what
it stores is a token that this proxy alone accepts, on this machine alone, from the unit of one
agent and, when it was issued for one, for one model service.

Who the caller is (docs/design/agent-identity.md). The systemd unit of the peer is read from the
kernel when a connection is accepted (peer.py), before anything is read from it. The caller is
the agent NAME when that unit is agent-NAME.service or a transient unit of `nobby run NAME`; a
command of `sudo nobby exec NAME` is a process of that unit. The token no longer identifies the
caller: it is a second thing the request must carry, and it must be a token of that agent.

What it does:
  - A connection that does not come from the unit of an agent that has a token is answered 403
    at once and closed. Nothing is read from it but what it sends in the next LINGER seconds,
    which is discarded so that the answer arrives.
  - A request without a token the proxy issued is refused, and nothing is forwarded. So is one
    whose token was issued to another agent than the caller, and one for a model service other
    than the one the token was issued for.
  - A request goes only to the URL in the service's file, and only under that URL's path.
  - Each agent may have a daily request limit; past it, requests are refused. A request is
    counted before it is forwarded. One the service answers with 404 or 405, an unknown path
    or method, is subtracted: an agent's client that probes for the endpoints a service offers
    does not consume its daily limit that way.
  - One line is logged for each request: the agent, the service, the path, the status, the sizes
    and the time. Never a key, a token, a header or any content.
  - A token is stored only as its SHA-256. The token itself is shown once, when it is created.
  - What one agent can take from the others is bounded. An agent has a limit of requests in
    progress at once (16, or `requests` in the settings); one more is refused immediately and
    is not counted. An agent has a limit of connections (32, or `agent_connections`), counted
    from the moment one is accepted, and the proxy has a limit for all agents together (256, or
    `connections`); one more is refused immediately. A connection is counted until its response
    is written, or until it is closed without one. A `connections` that needs more open files
    than the unit may have is refused when the service starts (fits()). The request line and headers, which carry the token, have a minute to
    arrive from the moment the connection is accepted, however slowly they are sent: a
    connection whose headers have not arrived by then is closed. A connection carries one
    request and is closed after its response. The body of a request is forwarded as it arrives
    and is never buffered whole; an agent that sends its body slowly occupies one of its own
    request slots and no other agent's.
  - A request gives its length once, with Content-Length. One with Transfer-Encoding, with two
    different Content-Length values, or with a folded header line is refused.

What it does not prevent: the agent spending the key through the proxy, up to its limit; and
an agent bypassing the proxy to reach any host, which it can do until its network is limited.
Nor a process that root or the agent's own unit starts inside that unit using the agent's token:
it is the agent. An agent can hold its own connections open without sending a request, a minute
each, up to its own limit and no other agent's. The count of a day's requests is stored in the file
"counts" in the proxy's state directory, so that a restart of the proxy does not reset it;
where that file cannot be written the count is held in memory only, and a log line says so.

It runs as a service of its own, nobby-key-proxy.service, as its own user. run() is that
service: it reads its settings, [key-proxy] in /etc/nobby-agents/key-proxy.conf (port, services
and, optionally, cap, requests, agent_connections and connections), and its tokens, the file
"tokens" in its state directory. Before it serves it looks up one connection of its own; when
that fails it exits with status UNIDENTIFIED, and the unit has failed and is not restarted. The keys reach it as systemd credentials of its unit. nobby keys (keys_cli.py) is the
command for a person.

    python3 -m nobby_harness.key_proxy serve --port PORT --tokens FILE [--cap N] SERVICE...
    python3 -m nobby_harness.key_proxy issue --tokens FILE AGENT [PREFIX]
    python3 -m nobby_harness.key_proxy revoke --tokens FILE AGENT
"""
import hashlib, http.client, http.server, json, os, re, resource, secrets, signal, socket, socketserver, sys, threading, time, urllib.parse
from . import __version__, config, harness_spans as hs, model, paths, peer as peers, telemetry_proxy as tp, usage

MAX_BODY = 32 << 20          # the most bytes in one request
WAIT = 60                    # seconds a request's headers may take to arrive, and the timeout of one write
REQUESTS = 16                # the requests one agent may have in progress at once, unless the settings set another number
CONNECTIONS = 256            # the connections the proxy holds at once, unless the settings set another number
AGENT_CONNECTIONS = 32       # the connections one agent may have at once, unless the settings set another number
BACKLOG = 128                # the connections that wait to be accepted
LINGER = 1                   # seconds a connection that is turned away has to read its answer
CLOSING = 16                 # connections that are turned away and wait those seconds; one more is closed at once
TELL = 10                    # seconds between lines that count the connections turned away
KINDS = 16                   # the distinct lines of one such interval; the rest are counted in one
UNIDENTIFIED = 4             # run()'s status when it cannot determine the unit of a connection's peer
FILES = (3, 32)              # the open files a connection needs at most, and those the process needs besides
NOT_COUNTED = (404, 405)     # the statuses the service returns for an unknown path or method
STOP = 3                     # seconds the spans of the requests in progress have to be sent when the service stops
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
# Headers of the agent's request that are not forwarded: the ones that name the agent's token, the
# ones that belong to its connection to the proxy, and the trace context, which is for this
# proxy's span (docs/design/proxy-spans.md) and can carry content in baggage.
NOT_SENT = {'host', 'authorization', 'x-api-key', 'api-key', 'proxy-authorization', 'content-length', 'connection',
            'keep-alive', 'transfer-encoding', 'accept-encoding', 'te', 'upgrade', 'traceparent', 'tracestate', 'baggage'}
NOT_RETURNED = {'transfer-encoding', 'content-length', 'connection', 'keep-alive'}

STATE = os.environ.get('NOBBY_KEY_PROXY_STATE') or '/var/lib/nobby-agents-harness/key-proxy'
SETTINGS = 'key-proxy'         # its settings file, and the one section in it
ACCEPTS = {'port': 'required', 'services': 'required', 'cap': 'optional', 'requests': 'optional', 'connections': 'optional', 'agent_connections': 'optional', 'usage_off': 'optional'}

def tokens_file(): return os.path.join(STATE, 'tokens')

def settings():
    """The proxy's settings, checked -> {port, services, cap, requests, connections, agent_connections, usage_off, source, given}.
    usage_off: the model services whose responses are not read for the usage fields (docs/design/proxy-spans.md).
    given: the lines for requests, connections, agent_connections and usage_off that the file holds, as written, for add to
    keep. config.ConfigError when the file does not exist, cannot be parsed, or has a value the
    proxy cannot use."""
    source = paths.etc(SETTINGS + '.conf')
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except FileNotFoundError: raise config.Missing(f'{source}: there is no such file. Run: sudo nobby keys add SERVICE...')
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    for s in sections:
        if s != SETTINGS: raise config.ConfigError(f'{source}: [{s}] is not a section here; the proxy reads [{SETTINGS}]')
    got = config.check(sections.get(SETTINGS, {}), ACCEPTS, source, SETTINGS)
    def number(key, least, most):
        if not got[key].isdigit() or not least <= int(got[key]) <= most:
            raise config.ConfigError(f'{source} [{SETTINGS}]: "{key}" is a whole number from {least} to {most}')
        return int(got[key])
    names = got['services'].split()
    for n in names:
        if not config.NAME.match(n): raise config.ConfigError(f'{source} [{SETTINGS}]: "services" names model services, with spaces between; "{n}" is not a name')
    if not names: raise config.ConfigError(f'{source} [{SETTINGS}]: "services" names no model service')
    off = (got.get('usage_off') or '').split()
    for n in off:
        if n not in names: raise config.ConfigError(f'{source} [{SETTINGS}]: "usage_off" names model services of "services", with spaces between; "{n}" is not one of them')
    return {'port': number('port', 1024, 65535), 'services': names, 'cap': number('cap', 1, 10 ** 9) if got.get('cap') else None,
            'requests': number('requests', 1, 4096) if got.get('requests') else REQUESTS,
            'connections': number('connections', 1, 65536) if got.get('connections') else CONNECTIONS,
            'agent_connections': number('agent_connections', 1, 65536) if got.get('agent_connections') else AGENT_CONNECTIONS,
            'usage_off': off, 'source': source, 'given': {k: got[k] for k in ('requests', 'connections', 'agent_connections', 'usage_off') if got.get(k)}}

def fits(connections, files=None):
    """None when this process may open the files that so many connections need, else the reason it may
    not. A request in progress holds two, the agent's connection and the one to the model service, and
    the lookup of a caller's unit opens a third for a moment. files: the limit, RLIMIT_NOFILE unless given.
    Past the limit the proxy could not open a connection to a model service, write the day's
    counts or look up a caller (docs/trials/agent-identity.md)."""
    if files is None: files = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    if files == resource.RLIM_INFINITY or connections * FILES[0] + FILES[1] <= files: return None
    return (f'"connections = {connections}" needs {connections * FILES[0] + FILES[1]} open files, and this service may have {files} (LimitNOFILE= of its unit). '
            f'The most connections it can serve is {max(0, (files - FILES[1]) // FILES[0])}')

def run():
    """The service: nobby-key-proxy.service starts this. Exit status 2 when its settings, a model
    service or a key is wrong, UNIDENTIFIED when it cannot determine the unit of a connection's
    peer. The unit restarts it after neither."""
    try:
        s = settings()
        proxy = Proxy(s['services'], tokens_file(), cap=s['cap'], counts_file=os.path.join(STATE, 'counts'), requests=s['requests'], connections=s['agent_connections'], spans=hs.Sender(), usage_off=s['usage_off'])
        why = fits(s['connections'])
        if why is not None: raise config.ConfigError(f'{s["source"]} [{SETTINGS}]: {why}')
        why = peers.check()
        if why is not None:
            print(f'key-proxy: the unit of a connection\'s peer cannot be determined ({why}), so no request could be accepted, and this service does not start', file=sys.stderr)
            return UNIDENTIFIED
        listening = server(proxy, s['port'], s['connections'])
    except (config.ConfigError, model.Error) as e:
        print(f'key-proxy: {e}', file=sys.stderr); return 2
    except OSError as e:
        print(f'key-proxy: cannot listen ({e.strerror})', file=sys.stderr); return 2
    proxy.log(f'serving {" ".join(s["services"])} on 127.0.0.1:{s["port"]}' + (f', {s["cap"]} requests a day for each agent' if s['cap'] else '')
              + f', {s["requests"]} requests at once and {s["agent_connections"]} connections for each agent, {s["connections"]} connections')
    # systemd stops the unit with SIGTERM. The spans of the requests in progress are sent before the process ends.
    try: signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    except ValueError: pass                                     # not the main thread
    try: listening.serve_forever()
    finally: proxy.stop()

class Refused(Exception):
    def __init__(self, status, kind, why):
        super().__init__(why); self.status, self.kind, self.why = status, kind, why

def _hash(token): return hashlib.sha256(token.encode()).hexdigest()

def issue(path, agent, prefix='', service=None, owner=None):
    """Create a token for an agent and store its SHA-256 -> the token, which is shown once. A
    prefix makes it look like the service's own keys, for a client that checks a key's prefix.
    service: the one model service the token is valid for; without it, every one the proxy serves.
    owner: the (uid, gid) of the tokens file; without it, those of the file that exists, or of this
    process when none exists. The file is written whole as FILE.new, with its owner and mode 0600
    set, and renamed over FILE: under the name FILE there is never a file that its owner cannot
    read (issue 112). When the owner cannot be set, OSError, and FILE is unchanged."""
    if not AGENT.match(agent or ''): raise ValueError('an agent\'s name is lower-case letters, digits and "-"')
    if service is not None and not config.NAME.match(service): raise ValueError('a model service\'s name is a settings name')
    token = prefix + secrets.token_urlsafe(48)
    try:
        with open(path) as f: text = f.read()
        if owner is None: st = os.stat(path); owner = (st.st_uid, st.st_gid)
    except FileNotFoundError: text = ''
    if text and not text.endswith('\n'): text += '\n'
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        os.fchmod(fd, 0o600)
        if owner is not None: os.fchown(fd, *owner)
        f.write(text + f'{_hash(token)} {agent}' + (f' {service}' if service else '') + '\n')
    os.replace(path + '.new', path)
    return token

def revoke(path, agent, only=None, service=None, keep=None):
    """Revoke tokens of an agent -> how many. Every one of them, unless: only, the one token
    given; service, those made for that model service; keep, not the token given."""
    try:
        with open(path) as f: lines = f.read().splitlines()
    except FileNotFoundError: return 0
    def goes(line):
        parts = line.split()
        if parts[1:2] != [agent]: return False
        if only is not None and parts[0] != _hash(only): return False
        if service is not None and parts[2:3] != [service]: return False
        return keep is None or parts[0] != _hash(keep)
    kept = [l for l in lines if not goes(l)]
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f: f.write(''.join(l + '\n' for l in kept))
    # The new file gets the owner of the old one: root writes it and the proxy's user reads it.
    try: st = os.stat(path); os.chown(path + '.new', st.st_uid, st.st_gid)
    except OSError: pass
    os.replace(path + '.new', path)
    return len(lines) - len(kept)

def _lines(path, fails=False):
    """The tokens file -> [(SHA-256, agent, service or None)]. A line that cannot be parsed grants nothing.
    A file that does not exist has no line. One that exists and cannot be read has none either, unless
    fails: then its OSError is raised."""
    out = []
    try:
        with open(path) as f:
            for line in f:
                parts = line.split()
                if len(parts) in (2, 3) and re.fullmatch(r'[0-9a-f]{64}', parts[0]) and AGENT.match(parts[1]) and (len(parts) == 2 or config.NAME.match(parts[2])):
                    out.append((parts[0], parts[1], parts[2] if len(parts) == 3 else None))
    except FileNotFoundError: pass
    except OSError:
        if fails: raise
    return out

def known(path, fails=False):
    """The tokens file -> {SHA-256: agent}. fails: a file that exists and cannot be read raises its
    OSError, PermissionError for a user who may not read it; without it such a file has no token."""
    return {h: agent for h, agent, _ in _lines(path, fails)}

def made_for(path):
    """The tokens file -> {SHA-256: the model service the token is valid for, or None for every one}."""
    return {h: service for h, _, service in _lines(path)}

class Proxy:
    """The rules, apart from the sockets. services: the names of the model services it serves;
    their keys are read once, here. cap: the most requests an agent may make in a day, or None."""
    def __init__(self, services, tokens_file, cap=None, log=None, clock=time.time, counts_file=None, requests=REQUESTS, connections=AGENT_CONNECTIONS, peer=None, spans=None, units=None, usage_off=()):
        # spans: an hs.Sender, or None to send no span. units: an hs.Units. The requests in progress,
        # for stop(); the limit on spans for refusals; when the sender's counts were last logged.
        # usage_off: the model services whose responses are not read for the usage fields.
        self.spans, self.units, self.limit, self.usage_off = spans, units or hs.Units(), hs.Limit(), frozenset(usage_off)
        self._active, self._ticket, self._told = {}, 0, time.monotonic()
        self.services, self.keys = {}, {}
        for name in services:
            svc = model.service(name)
            self.services[name], self.keys[name] = svc, model.key(svc)
        self.tokens_file, self.cap, self.clock = tokens_file, cap, clock
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self._tokens, self._seen, self._lock = {}, None, threading.Lock()
        self.requests, self._under_way = requests, {}
        self.peer = peer or peers.of                    # a connection -> peer.Peer, or peer.Unknown
        self.connections, self._open = connections, {}  # the connections one agent may have at once, and how many each has
        # The day and each agent's count for it. They are stored separately: "day" is a name an agent can have.
        self._day, self._counts = None, {}
        # The day's counts as they were left, so that a restart does not reset them. A
        # file that cannot be parsed counts as none, and the day in it decides whether it still applies.
        # Its form is {"day": DAY, "counts": {AGENT: N}}. The form before had the agents beside
        # "day" in one table; a file left in that form is read too.
        self.counts_file, self._unsaved = counts_file, False
        if counts_file:
            try:
                with open(counts_file) as f: kept = json.load(f)
                if isinstance(kept, dict) and isinstance(kept.get('day'), str):
                    counts = kept['counts'] if isinstance(kept.get('counts'), dict) else {k: v for k, v in kept.items() if k != 'day'}
                    if all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0 for k, v in counts.items()):
                        self._day, self._counts = kept['day'], dict(counts)
            except (OSError, ValueError, RecursionError): pass

    def _read(self):
        """The tokens, read again whenever the file's inode, size or modification time changes: a token
        that was revoked is refused at the next request, also when it was revoked within one clock tick.
        The file is read once: a token's agent and its service come from the same lines. Read twice, a
        token revoked between the two reads was still its agent's and valid for every service.
        A file that exists and cannot be read grants no token, and its inode, size and modification
        time are not stored: it is read again at the next request. A change of its owner or mode
        changes none of the three (issue 112).
        Called with the lock held."""
        try: st = os.stat(self.tokens_file); seen = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError: seen = None
        if seen != self._seen:
            try: self._tokens, self._seen = {h: (agent, service) for h, agent, service in _lines(self.tokens_file, True)}, seen
            except OSError: self._tokens, self._seen = {}, None

    def agent(self, headers):
        """The agent a request's token was issued to, and the model service the token is valid for
        (None: every one) -> (agent, service). Refused when there is none."""
        token = headers.get('x-api-key') or headers.get('api-key') or ''
        auth = headers.get('authorization') or ''
        if not token and auth[:7].lower() == 'bearer ': token = auth[7:].strip()
        if not token: raise Refused(401, 'missing-token', 'this request carries no key')
        with self._lock:
            self._read()
            agent, only = self._tokens.get(_hash(token), (None, None))
        if not agent: raise Refused(401, 'invalid-token', 'this key is not a token the proxy issued')
        return agent, only

    def caller(self, connection):
        """The peer of an accepted connection, when it is in the unit of an agent, with one more
        connection counted for that agent -> the peer.Peer; its `agent` is the agent. Refused when
        the unit cannot be determined, is no agent's, is that of an agent with no token, or the
        agent is at its limit of connections. gone() ends the count."""
        try: who = self.peer(connection)
        except peers.Unknown as e: raise Refused(503, 'unidentified', 'the key proxy could not determine the systemd unit this connection comes from') from None
        if who.agent is None:
            e = Refused(403, 'no-agent-unit', 'this connection does not come from the unit of an agent. The key proxy serves an agent\'s own unit only. '
                                               'To run a command inside an agent: sudo nobby exec AGENT -- COMMAND')
            e.unit = who.unit or '-'; raise e
        with self._lock:
            self._read()
            if not any(agent == who.agent for agent, _ in self._tokens.values()):
                e = Refused(403, 'no-token', f'the agent "{who.agent}" has no token. Give it one: sudo nobby keys grant {who.agent} SERVICE'); e.agent = who.agent; raise e
            n = self._open.get(who.agent, 0)
            if n >= self.connections:
                e = Refused(429, 'connection-limit-exceeded', 'this agent has reached its limit of connections'); e.agent = who.agent; raise e
            self._open[who.agent] = n + 1
        return who

    def gone(self, agent):
        """One connection of this agent fewer."""
        with self._lock:
            n = self._open.get(agent, 0) - 1
            if n > 0: self._open[agent] = n
            else: self._open.pop(agent, None)

    def enter(self, agent):
        """One more request of this agent is in progress. Refused when it is at its limit."""
        with self._lock:
            n = self._under_way.get(agent, 0)
            if n >= self.requests: raise Refused(429, 'concurrency-limit-exceeded', 'this agent has reached its limit of requests in progress')
            self._under_way[agent] = n + 1

    def leave(self, agent):
        with self._lock:
            n = self._under_way.get(agent, 0) - 1
            if n > 0: self._under_way[agent] = n
            else: self._under_way.pop(agent, None)

    def route(self, path):
        """/SERVICE/rest -> (the service, the URL to request). Refused when the service is not
        served here or the path is not under the path of the service's own URL."""
        parts = urllib.parse.urlsplit(path)
        name, _, rest = parts.path.lstrip('/').partition('/')
        svc = self.services.get(name)
        if svc is None: raise Refused(404, 'no-service', 'there is no such model service here')
        url = urllib.parse.urlsplit(svc['url'])
        rest, base = '/' + rest, url.path.rstrip('/')
        # The check reads the path as a model service would: decoded until it no longer changes, with
        # a backslash treated as a slash. What is forwarded is the path as received.
        seen = rest
        for _ in range(8):
            once = urllib.parse.unquote(seen)
            if once == seen: break
            seen = once
        else: raise Refused(404, 'path-not-allowed', 'that path is not under the URL of this model service')
        dots = any(piece in ('.', '..') for piece in seen.replace('\\', '/').split('/'))
        if dots or (base and not (rest == base or rest.startswith(base + '/'))):
            raise Refused(404, 'path-not-allowed', 'that path is not under the URL of this model service')
        return svc, url, rest + ('?' + parts.query if parts.query else '')

    def count(self, agent):
        """One more request by this agent today -> the day. Refused past its limit."""
        day = time.strftime('%Y-%m-%d', time.gmtime(self.clock()))
        with self._lock:
            if self._day != day: self._day, self._counts = day, {}
            n = self._counts.get(agent, 0)
            if self.cap is not None and n >= self.cap: raise Refused(429, 'daily-limit-exceeded', 'this agent has reached its daily request limit')
            self._counts[agent] = n + 1
            self._keep()
        return day

    def uncount(self, agent, day):
        """Subtract one request of that day from the agent's count: the service had no such path."""
        with self._lock:
            if self._day == day and self._counts.get(agent, 0) > 0:
                self._counts[agent] -= 1
                self._keep()

    def _keep(self):
        """Write the counts to their file. Called with the lock held."""
        if not self.counts_file: return
        try:
            fd = os.open(self.counts_file + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as f: json.dump({'day': self._day, 'counts': self._counts}, f)
            os.replace(self.counts_file + '.new', self.counts_file); self._unsaved = False
        except OSError as e:
            if not self._unsaved: self.log(f'agent=- unsaved={type(e).__name__}')   # once, not for each request
            self._unsaved = True

    def begin(self, **request):
        """A request is in progress -> its ticket. request: the arguments of span() known at its start."""
        with self._lock: self._ticket += 1; self._active[self._ticket] = request; return self._ticket

    def end(self, ticket):
        """The request is over -> whether it was still in progress: False when stop() has sent its span, or it has ended before."""
        with self._lock: return self._active.pop(ticket, None) is not None

    def reader(self, svc, path, status, content_type):
        """A usage.Reader for the response to a model call -> the reader, or None: no span is sent,
        the model service is in usage_off, the path is no model call, the status is 400 or above,
        or the response's type is one that is not read."""
        module = svc['module']
        if self.spans is None or svc['name'] in self.usage_off or status >= 400 or not hasattr(module, 'USAGE_PATHS'): return None
        if not hasattr(module, 'operation') or module.operation(path) != 'chat': return None
        reader = usage.Reader(module, content_type)
        return reader if reader.reads else None

    def span(self, who, began, method, path, svc=None, header=None, status=None, sizes=(None, None), error=None, refused=False, end=None, read=None):
        """Send the span of one request (docs/design/proxy-spans.md). who: the peer.Peer. began: its
        start, nanoseconds since the epoch. path: the request path, with or without a query.
        header: its traceparent header. status: the HTTP status the agent was answered with.
        sizes: the bytes of the request body and of the response body. error: error.type.
        refused: this proxy refused it. end: nobby.end. read: the attributes of a usage.Reader.
        Never raises."""
        if self.spans is None or who is None: return
        try:
            mode, off = self.units.of(who.unit, who.invocation_id)
            if off: return
            trace, parent = hs.context(header, who.unit, who.invocation_id, mode)
            module, url = (svc['module'], urllib.parse.urlsplit(svc['url'])) if svc else (None, None)
            operation = module.operation(path) if module is not None and hasattr(module, 'operation') else None
            attrs = {'gen_ai.operation.name': operation, 'gen_ai.provider.name': getattr(module, 'PROVIDER', None) if operation else None,
                     'nobby.model.service': svc['name'] if svc else None, 'gen_ai.agent.name': who.agent, 'nobby.unit': who.unit, 'nobby.run_id': who.invocation_id,
                     'nobby.version': __version__, 'server.address': url.hostname if url else None,
                     'server.port': (url.port or (443 if url.scheme == 'https' else 80)) if url else None,
                     'http.request.method': method, 'url.path': path.partition('?')[0], 'http.response.status_code': status,
                     'http.request.body.size': sizes[0], 'http.response.body.size': sizes[1], 'nobby.end': end,
                     'nobby.key_proxy.refused': True if refused else None, 'error.type': error}
            name = operation or method or 'request'
            if read:
                attrs.update(read)                                  # gen_ai.response.*, gen_ai.usage.* and nobby.usage.unread only
                if operation and read.get('gen_ai.response.model'): name = f'{operation} {read["gen_ai.response.model"]}'
            self.spans.put(hs.span(name, trace, began, time.time_ns(), attrs, parent=parent, error=error))
        except Exception as e: self.log(f'agent={who.agent} span-not-built={type(e).__name__}')

    def tick(self, now=False):
        """Log the refusals that had no span, and every hs.TELL seconds the spans that were not sent."""
        for agent, n in sorted(self.limit.skipped().items()): self.log(f'agent={agent} spans-not-sent=refusal-limit n={n}')
        if self.spans is not None and (now or time.monotonic() - self._told >= hs.TELL):
            self._told = time.monotonic()
            line = hs.line(self.spans.said())
            if line: self.log(f'agent=- {line}')

    def stop(self, wait=STOP):
        """The service stops: the span of each request in progress is sent with nobby.end, and the
        sender has `wait` seconds for what is queued."""
        with self._lock: left, self._active = self._active, {}
        for request in left.values(): self.span(end=hs.STOPPED, **request)
        if self.spans is not None: self.spans.close(wait)
        self.tick(now=True)

    def headers(self, svc, sent):
        """The headers to forward: the agent's own, without its token, and the service's key."""
        out = {k: v for k, v in sent.items() if k.lower() not in NOT_SENT}
        key = self.keys[svc['name']]
        have = {k.lower() for k in out}
        for k, v in svc['module'].headers(key).items():
            if k.lower() == 'authorization' or k.lower() not in have: out[k] = v
        for k, v in svc['headers'].items():
            if '{key}' in v and key and k.lower() != 'authorization': out.pop('Authorization', None)
            out[k] = v.replace('{key}', key or '')
        return out

class _Body:
    """The body of an agent's request, read as it is forwarded and never buffered whole."""
    def __init__(self, f, size): self.f, self.left = f, size
    def read(self, n=-1):
        if self.left <= 0: return b''
        data = self.f.read(min(n, self.left) if n and n > 0 else self.left)
        if not data: raise ConnectionError('the request ended before its body did')
        self.left -= len(data)
        return data

def _handler(proxy):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = WAIT                 # the longest one read or one write may take
        def log_message(self, *a): pass
        def log_error(self, *a): pass  # a request that did not arrive: nothing of it is logged

        def setup(self):
            # Who the caller is, once for the connection and before anything is read from it.
            super().setup()
            self.caller, self.early, self.who, self.ticket = None, None, None, None
            self.began, self.svc, self.rest, self.context = time.time_ns(), None, None, None     # of the request, for its span: set again in forward()
            try: self.who = proxy.caller(self.connection); self.caller = self.who.agent
            except Refused as e: self.early = e
            except Exception as e: self.early = Refused(503, 'unidentified', 'the key proxy could not determine the systemd unit this connection comes from')

        def handle(self):
            if self.early is None: return super().handle()
            # Turned away before a request is read. The answer is written, the sending side is closed, and
            # what the peer sends in the next LINGER seconds is discarded: closing with bytes unread would
            # reset the connection, and the peer would not receive the answer.
            e = self.early
            body = json.dumps({'type': 'error', 'error': {'type': 'nobby_key_proxy', 'message': f'nobby key proxy: {e.why}'}}).encode()
            self.server.turned(getattr(e, 'agent', '-'), e.kind, e.status, getattr(e, 'unit', None))    # counted before it is answered
            # It holds none of the proxy's connections while it is answered: an agent with no token, or at its own
            # limit, could otherwise have every other agent answered too-many-connections by opening connections
            # (issue 109). At most CLOSING such connections wait to be read from; one more is answered and closed at
            # once, and its peer may then get a reset in place of the answer.
            self.server.free(self.connection)
            waits = self.server.closing.acquire(blocking=False)
            try:
                self.connection.settimeout(LINGER)
                self.connection.sendall(b'HTTP/1.1 %d Refused\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % (e.status, len(body)) + body)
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
                if waits: self.server.closing.release()

        def finish(self):
            try: super().finish()
            finally: self.over()

        def over(self):
            """The connection is no longer counted: its response is written, or it is closed."""
            if self.caller is not None: proxy.gone(self.caller); self.caller = None
            self.server.free(self.connection)

        def handle_one_request(self):
            # The request line and headers have until then to arrive, however slowly it is sent: the
            # timeout above is for one read, and headers sent a byte at a time would never exceed it.
            self.server.expect(self.connection)
            try: super().handle_one_request()
            finally: self.server.arrived(self.connection)

        def refuse(self, e, agent='-'):
            body = json.dumps({'type': 'error', 'error': {'type': 'nobby_key_proxy', 'message': f'nobby key proxy: {e.why}'}}).encode()
            self.send_response(e.status); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body))); self.send_header('Connection', 'close'); self.end_headers()
            self.wfile.write(body); self.close_connection = True
            proxy.log(f'agent={agent} refused={e.kind} {self.command} {urllib.parse.urlsplit(self.path).path} {e.status}' + getattr(e, 'more', ''))
            self.over()
            # Its span. The model service not responding is no refusal: it has a span whatever the limit.
            served = e.kind == 'no-response'
            if served or proxy.limit.allow(agent):
                proxy.span(self.who, self.began, self.command, self.rest or self.path, svc=self.svc, header=self.context, status=e.status, error=e.kind, refused=not served)

        def forward(self):
            self.server.arrived(self.connection)          # its headers have arrived
            self.close_connection = True                  # one request for each connection
            started, agent = time.monotonic(), self.caller          # the agent is its unit's, whatever the token says
            self.began, self.svc, self.rest = time.time_ns(), None, None
            try:
                sent = {k.lower(): v for k, v in self.headers.items()}
                self.context = sent.get('traceparent')
                of, only = proxy.agent(sent)
                if of != agent:
                    e = Refused(403, 'token-of-another-agent', 'this token was issued to another agent than the one whose unit sent the request')
                    e.more = f' token-of={of}'; raise e
                svc, url, rest = proxy.route(self.path)
                self.svc, self.rest = svc, rest
                if only is not None and only != svc['name']: raise Refused(403, 'wrong-service', 'this token was issued for another model service')
                # How long the request is has to be said once and plainly: that many bytes are forwarded.
                lengths = {v.strip() for v in self.headers.get_all('Content-Length') or []}
                if 'Transfer-Encoding' in self.headers or len(lengths) > 1 or any(not v.isdigit() for v in lengths):
                    raise Refused(400, 'framing', 'the proxy accepts a request with one Content-Length and no Transfer-Encoding')
                # RFC 9112 section 5.2: a proxy that receives a header line folded over more than one line
                # (obs-fold) rejects the request or replaces the fold. http.client would send the
                # continuation line to the model service as received (#57).
                if any('\r' in v or '\n' in v for v in self.headers.values()):
                    raise Refused(400, 'framing', 'the proxy refuses a request with a header line folded over more than one line (obs-fold)')
                size = int(next(iter(lengths), 0))
                if size > MAX_BODY: raise Refused(413, 'body-too-large', 'the request body is larger than the proxy accepts')
                proxy.enter(agent)
            except Refused as e: return self.refuse(e, agent)
            except ValueError: return self.refuse(Refused(400, 'bad-request', 'the request cannot be parsed'), agent)
            try: self.send_on(agent, svc, url, rest, size, started)
            finally: proxy.leave(agent); proxy.end(self.ticket)

        def send_on(self, agent, svc, url, rest, size, started):
            try: day = proxy.count(agent)
            except Refused as e: return self.refuse(e, agent)
            request = dict(who=self.who, began=self.began, method=self.command, path=rest, svc=svc, header=self.context)
            self.ticket = proxy.begin(sizes=(size, None), **request)
            connect = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
            up, out, begun, reader = connect(url.netloc, timeout=600), 0, False, None
            try:
                headers = proxy.headers(svc, dict(self.headers.items()))
                if size: headers['Content-Length'] = str(size)
                up.request(self.command, rest, _Body(self.rfile, size) if size else None, headers)
                r = up.getresponse()
                if r.status in NOT_COUNTED: proxy.uncount(agent, day)
                self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in NOT_RETURNED: self.send_header(k, v)
                self.send_header('Transfer-Encoding', 'chunked'); self.send_header('Connection', 'close'); self.end_headers(); begun = True
                reader = proxy.reader(svc, rest, r.status, r.getheader('Content-Type'))
                while True:
                    chunk = r.read1(65536)
                    if not chunk: break
                    self.wfile.write(b'%x\r\n%s\r\n' % (len(chunk), chunk)); self.wfile.flush(); out += len(chunk)
                    if reader is not None: reader.feed(chunk)       # after the chunk is relayed: the agent does not wait for the read
                self.wfile.write(b'0\r\n\r\n'); self.wfile.flush(); status = r.status
                self.over()
            except (OSError, http.client.HTTPException) as e:
                status = f'failed:{type(e).__name__}'; self.close_connection = True
                if not begun:            # a response that has started is aborted, not started a second time
                    if not proxy.end(self.ticket): return                                     # stop() has sent its span
                    try: self.refuse(Refused(502, 'no-response', 'the model service did not respond'), agent)
                    except OSError:                                                           # the agent has disconnected too: one line is still logged
                        proxy.log(f'agent={agent} ended={type(e).__name__}')
                        proxy.span(sizes=(size, None), error=type(e).__name__, **request)
                    return
            finally: up.close()
            proxy.log(f'agent={agent} service={svc["name"]} {self.command} {urllib.parse.urlsplit(rest).path} {status} '
                      f'in={size} out={out} ms={int((time.monotonic() - started) * 1000)}')
            if proxy.end(self.ticket):
                failed = status.partition(':')[2] if isinstance(status, str) else (f'http_{status}' if status >= 400 else None)
                proxy.span(status=status if isinstance(status, int) else None, sizes=(size, out), error=failed, read=reader.attributes() if reader is not None else None, **request)
        do_GET = do_POST = forward
    return Handler

class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """slots: the connections it holds at once; one more is refused immediately, with a line logged at
    most every ten seconds, so that the journal cannot be filled that way."""
    daemon_threads = True; allow_reuse_address = True
    request_queue_size = BACKLOG
    note, slots, _told, tick = None, None, 0.0, None
    def handle_error(self, request, client_address):
        # An agent that closes its connection early, or anything else that goes wrong in one
        # request: one line with the kind of fault, and never the request or a traceback.
        if self.note: self.note(f'agent=- ended={sys.exc_info()[0].__name__}')
    def process_request(self, request, client_address):
        if self.slots is not None and not self.slots.acquire(blocking=False):
            try: request.settimeout(1); request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
            except OSError: pass
            self.shutdown_request(request)
            if self.note and time.monotonic() - self._told >= 10:
                self._told = time.monotonic(); self.note('agent=- refused=too-many-connections - / 503')
            return
        with self._heads: self._held.add(request)
        try: super().process_request(request, client_address)
        except BaseException:                 # no thread could be started for it: its slot is released
            self.free(request)
            raise
    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally: self.free(request)
    def free(self, request):
        """The connection no longer holds one of the proxy's slots. Called when its response is written,
        and again when its thread ends: the second call does nothing. A client that has its response
        opens its next connection before this one's thread has ended."""
        with self._heads:
            if request not in self._held: return
            self._held.discard(request)
        if self.slots is not None: self.slots.release()

    def turned(self, agent, kind, status, unit=None):
        """Counts one connection turned away before a request was read. A line for each distinct agent,
        reason and unit is logged at most every TELL seconds, with the count, so that a program that
        opens connections in a loop cannot fill the journal."""
        key = (agent, kind, status, unit)
        with self._heads:
            if key in self._turned or len(self._turned) < KINDS: self._turned[key] = self._turned.get(key, 0) + 1
            else: self._more += 1
    def tell(self, now=False):
        """Logs the connections turned away since the last lines, when TELL seconds have passed or now is set."""
        with self._heads:
            if not (self._turned or self._more) or (not now and time.monotonic() - self._said < TELL): return
            turned, more, self._turned, self._more, self._said = self._turned, self._more, {}, 0, time.monotonic()
        if not self.note: return
        for (agent, kind, status, unit), n in sorted(turned.items(), key=str):
            self.note(f'agent={agent} refused={kind} - / {status} n={n}' + (f' unit={unit}' if unit else ''))
        if more: self.note(f'agent=- refused=turned-away - / 403 n={more}')

    # Connections whose request line and headers have not arrived, each with its deadline. The caller is
    # not identified before the headers arrive, so this is the only bound on how long one program can hold the
    # proxy's connections.
    def expect(self, connection):
        with self._heads: self._until[connection] = time.monotonic() + WAIT
    def arrived(self, connection):
        with self._heads: self._until.pop(connection, None)
    def _late(self):
        while not self._shut.wait(min(1.0, WAIT / 4)):
            self.tell()
            if self.tick: self.tick()
            with self._heads: late = [c for c, until in self._until.items() if until <= time.monotonic()]
            for c in late:
                self.arrived(c)
                try: c.shutdown(socket.SHUT_RDWR)        # its thread, blocked in a read, sees EOF and releases its slot
                except OSError: pass
    def server_close(self):
        self._shut.set(); self.tell(now=True); super().server_close()

def server(proxy, port, connections=CONNECTIONS):
    """The proxy's server, on 127.0.0.1 only. serve_forever() runs it."""
    s = _Server(('127.0.0.1', port), _handler(proxy)); s.note, s.slots, s.tick = proxy.log, threading.BoundedSemaphore(connections), proxy.tick
    s._heads, s._until, s._shut = threading.Lock(), {}, threading.Event()
    s.closing = threading.BoundedSemaphore(CLOSING)
    s._held, s._turned, s._more, s._said = set(), {}, 0, 0.0
    threading.Thread(target=s._late, daemon=True).start()
    return s

def main(argv):
    def option(name, default=None):
        if name in argv:
            i = argv.index(name); value = argv[i + 1]; del argv[i:i + 2]; return value
        return default
    try:
        cmd, argv = argv[0], list(argv[1:])
        tokens_file = option('--tokens')
        if not tokens_file: raise IndexError
        if cmd == 'issue' and 1 <= len(argv) <= 2: print(issue(tokens_file, argv[0], *argv[1:])); return 0
        if cmd == 'revoke' and len(argv) == 1: print(f'{revoke(tokens_file, argv[0])} revoked'); return 0
        if cmd == 'serve':
            port, cap = int(option('--port')), option('--cap')
            if not argv or any(a.startswith('-') for a in argv): raise IndexError
            proxy = Proxy(argv, tokens_file, cap=int(cap) if cap else None)
            server(proxy, port).serve_forever()
        raise IndexError
    except (IndexError, TypeError):
        print(__doc__.split('\n\n')[-1], file=sys.stderr); return 2
    except ValueError as e:
        print(f'key-proxy: {e}', file=sys.stderr); return 2
    except model.Error as e:
        print(f'key-proxy: {e}', file=sys.stderr); return 2

if __name__ == '__main__': sys.exit(main(sys.argv[1:]))
