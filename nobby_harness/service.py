# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Shared services that run outside the sandbox, and how an agent calls one. Design: docs/design/services.md.

An agent:

    from nobby_harness import service

    r = service.call('mail-send', 'send', {'to': address, 'body': text})
    if r.ok: use(r.result)
    else:    give_up(r.error)        # an error code: unavailable, denied, timeout, busy, failed, ...

call() never waits longer than its timeout and never raises because a service is stopped, absent
or not granted: that is `unavailable`, and the agent treats it as no.

A service:

    from nobby_harness import service

    SETTINGS = {'host': 'required', 'password': 'required secret'}

    def send(agent, args, settings):
        ...
        return {'id': message_id}

    service.run({'send': send}, settings=SETTINGS)

run() is serve() for a program: settings that are wrong end it with one line and exit status 2,
which tells systemd that restarting it would not help.

serve() creates one socket per agent the owner listed for this service. The agent's name a
function receives is the agent whose systemd unit the calling process is in, which the kernel
reports for the connection (peer.py): agent-NAME.service, or a transient unit of nobby run
NAME. A call is answered only when that agent is the one the socket was created for. It is
never a name the agent stated, and it is not the socket's path: a process that reaches another
agent's socket is answered `denied`, before its request is read. To refuse, a function raises service.Error('denied') with an error code of its own; any
other exception reaches the agent as `failed` and nothing else. No message of an exception is
ever sent to an agent or written to the log: it could hold a secret.

Three files say what exists and who may use it:

  the declaration   <name>.conf under paths.service('declared') or paths.service('added'):
                        [service]
                        summary = Sends mail for agents
                        exec = /usr/lib/example-mail-send/serve
                        private = mail-send
                        settings = mail-send
                        [ops]
                        send = reaches-outside cannot-undo
                    A package's declaration takes precedence over an added one of the same name.
  the owner's file  services.conf, read through config.py:
                        [mail-send]
                        agents = scheduler gmail
                    No file, or no section for a service, serves nobody.
  the settings      the service's own, in a section named after it: its secret (`private`)
                    and its plain file in /etc/nobby-agents (`settings`). A key declared
                    `secret` is accepted only in the secret.

Wire protocol: one connection, one request, one reply, each a single line of JSON.

    {"op": "send", "args": {...}}
    {"ok": true, "result": {...}}      or      {"ok": false, "error": "denied"}

Requests are answered one at a time. A function that runs longer than the limit is answered
`timeout`; it is not stopped, it is left to finish on its own. Until it has finished, every
other call is answered `busy` and nothing is run, so two calls never run together.

Who can connect: any local process. A socket directory has mode 0755 and a socket 0666, so an
agent connects whatever user its unit runs it as. Who is answered is decided by the unit of the
caller alone, as above. A process in no agent unit, another service among them, is answered
`denied`. A directory an earlier release created with mode 0750 for the group nobby-callers is
set to 0755 when the service starts.
"""
import json, os, re, selectors, socket, sys, threading, time
from . import config, paths, peer
from .approval import EFFECTS

OWNERS = 'services'            # the owner's file: which agents each service serves
MAX = 1 << 20                  # the most bytes in one request or one reply
READ = 10                      # seconds a request has to arrive, in all
WORD = re.compile(r'[a-z][a-z0-9_]*\Z')
SOCKET = 'socket'

class Error(Exception):
    """Raised by a service's function to refuse a call. Its one argument is the error code the agent
    gets as `error`: lower case letters, digits and `_`. Anything else is sent as `failed`."""

class Reply:
    """The result of a call. ok and result, or not ok and error, an error code."""
    def __init__(self, ok, result=None, error=None):
        self.ok, self.result, self.error = ok, result, error
    def __repr__(self): return '<reply ok>' if self.ok else f'<reply {self.error}>'

def _name(value, what):
    if not isinstance(value, str) or not config.NAME.match(value) or '.' in value:
        raise config.ConfigError(f'{what} is a name of a-z, 0-9, - and _')
    return value

# ---- what exists: declarations

def declaration(name):
    """The declaration of the service `name`, checked -> {'name', 'summary', 'exec', 'private',
    'settings', 'ops': {op: [effects]}, 'source'}. config.Missing when there is none."""
    _name(name, 'a service')
    for kind in ('declared', 'added'):
        path = paths.service(kind, name + '.conf')
        try:
            with open(path) as f: text = f.read()
        except FileNotFoundError: continue
        except OSError as e: raise config.ConfigError(f'{path}: cannot be read ({e.strerror})')
        return _declared(name, config.parse(text, path), path)
    raise config.Missing(f'no service named "{name}" is declared')

def _declared(name, sections, source):
    for s in sections:
        if s not in ('service', 'ops'): raise config.ConfigError(f'{source}: [{s}] is not a section here')
    head = config.check(sections.get('service', {}), {'summary': 'required', 'exec': 'required', 'private': 'optional', 'settings': 'optional'}, source, 'service')
    if not os.path.isabs(head['exec']): raise config.ConfigError(f'{source} [service]: "exec" is the absolute path of a program')
    for key in ('private', 'settings'):
        if head.get(key) and not config.NAME.match(head[key]): raise config.ConfigError(f'{source} [service]: "{key}" is a settings name')
    ops = {}
    for op, words in sections.get('ops', {}).items():
        if '.' in op: raise config.ConfigError(f'{source} [ops]: "{op}" is a name of a-z, 0-9, - and _')
        ops[op] = words.split()
        for e in ops[op]:
            if e not in EFFECTS: raise config.ConfigError(f'{source} [ops]: "{op}" names "{e}", which is not an effect')
    if not ops: raise config.ConfigError(f'{source}: a service must declare at least one operation in [ops]')
    return {'name': name, 'summary': head['summary'], 'exec': head['exec'], 'private': head.get('private') or None,
            'settings': head.get('settings') or None, 'ops': ops, 'source': source}

def declared():
    """The names of every declared service, sorted."""
    names = set()
    for kind in ('declared', 'added'):
        try: names.update(f[:-5] for f in os.listdir(paths.service(kind)) if f.endswith('.conf'))
        except OSError: pass
    return sorted(names)

# ---- who may use it: the owner's file

def served(name):
    """The agents the owner allows to call the service `name`, in the order written. Nobody unless the
    owner's file says so."""
    try: lines = config.load(OWNERS).get(name)
    except config.Missing: return []
    if lines is None: return []
    source = f'{OWNERS} [{name}]'
    agents = config.check(lines, {'agents': 'required'}, OWNERS, name)['agents'].split()
    for a in agents: _name(a, f'{source}: an agent')
    return list(dict.fromkeys(agents))

# ---- an agent calls

def call(name, op, args=None, timeout=30, agent=None):
    """Call the operation `op` of the service `name` -> Reply. Never raises for a service that is absent,
    stopped or not granted to this agent: that is Reply(False, error='unavailable').

    agent   only for a run outside a sandbox. Inside one, the agent sees exactly one socket directory
            for a service, its own, and that is the one used."""
    _name(name, 'a service'); _name(op, 'an operation')
    args = {} if args is None else args
    if not isinstance(args, dict): raise TypeError('args is a dict')
    line = json.dumps({'op': op, 'args': args}).encode() + b'\n'
    if len(line) > MAX: return Reply(False, error='too_large')
    root = paths.service('run', name)
    if agent is None:
        try: mine = sorted(a for a in os.listdir(root) if os.path.exists(os.path.join(root, a, SOCKET)))
        except OSError: mine = []
        if len(mine) > 1: return Reply(False, error='which_agent')
        if not mine: return Reply(False, error='unavailable')
        agent = mine[0]
    else: _name(agent, 'an agent')
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(os.path.join(root, agent, SOCKET))
        # A service that refuses the caller answers and closes without reading the request, so
        # the request may fail to be written. Its reply is then already here to be read.
        try: s.sendall(line); written = True
        except socket.timeout: raise
        except OSError: written = False
        data = _line(s)
        if not written and not data: return Reply(False, error='unavailable')
    except socket.timeout: return Reply(False, error='timeout')
    except OSError: return Reply(False, error='unavailable')
    finally: s.close()
    try: r = json.loads(data)
    except ValueError: r = None
    if not isinstance(r, dict) or not isinstance(r.get('ok'), bool): return Reply(False, error='bad_reply')
    if r['ok']: return Reply(True, result=r.get('result'))
    return Reply(False, error=r['error'] if isinstance(r.get('error'), str) and WORD.match(r['error']) else 'bad_reply')

def _line(s, wait=None):
    """Bytes up to the first newline, or everything when the peer closes first. It stops
    reading once it holds more than MAX with no newline, so a line longer than MAX comes back
    longer than MAX and the caller can tell. With `wait`, the line has that many seconds to
    arrive in all: the timeout of the socket is a limit for one read, and a peer that sent
    a byte at a time would otherwise be read for as long as it sent. socket.timeout then."""
    data = b''
    until = None if wait is None else time.monotonic() + wait
    while b'\n' not in data and len(data) <= MAX:
        if until is not None:
            left = until - time.monotonic()
            if left <= 0: raise socket.timeout('the request did not arrive in time')
            s.settimeout(left)
        chunk = s.recv(65536)
        if not chunk: break
        data += chunk
    return data.partition(b'\n')[0]

# ---- a service answers

def _caller(conn):
    """The agent whose unit the peer of an accepted connection is in -> (its name or None, the
    peer's unit or None). Tests replace this; nothing else here asks who a caller is."""
    try: p = peer.of(conn)
    except peer.Unknown: return None, None
    return p.agent, p.unit

def _settings(decl, accepts):
    """The service's own settings, from its secret and its plain file, checked."""
    out, name = {}, decl['name']
    d = os.environ.get('CREDENTIALS_DIRECTORY')
    places = ((decl['private'] and d and os.path.join(d, decl['private']), f'secret "{decl["private"]}"', True),
              (decl['settings'] and paths.etc(decl['settings'] + '.conf'), decl['settings'] and paths.etc(decl['settings'] + '.conf'), False))
    for path, source, private in places:
        if not path: continue
        try:
            with open(path) as f: sections = config.parse(f.read(), source)
        except FileNotFoundError: continue
        except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
        for s in sections:
            if s != name: raise config.ConfigError(f'{source}: [{s}] is not a section here; the service reads [{name}]')
        for key, value in sections.get(name, {}).items():
            words = (accepts.get(key, accepts.get('*')) or '').split()
            if 'secret' in words and not private:
                raise config.ConfigError(f'{source} [{name}]: "{key}" is a secret and is accepted only in the secret')
            if key in out: raise config.ConfigError(f'{source} [{name}]: "{key}" is already set in the secret')
            out[key] = value
    return config.check(out, accepts, f'the settings of {name}', name)

def _answer(conn, record):
    try: data = json.dumps(record).encode() + b'\n'
    except (TypeError, ValueError): data = b'{"ok": false, "error": "failed"}\n'    # a result that is not JSON
    if len(data) > MAX: data = b'{"ok": false, "error": "too_large"}\n'
    try: conn.sendall(data)
    except OSError: pass

def _run(function, agent, args, settings, limit):
    """Run one call -> (the reply record, the exception's type if it failed, the thread if it is
    still running past the limit). An exception's message never leaves this function."""
    box = {}
    def work():
        try: box['reply'] = {'ok': True, 'result': function(agent, args, settings)}
        except Error as e:
            word = e.args[0] if e.args and isinstance(e.args[0], str) and WORD.match(e.args[0]) else 'failed'
            box['reply'] = {'ok': False, 'error': word}
        except Exception as e:
            box['reply'], box['kind'] = {'ok': False, 'error': 'failed'}, type(e).__name__
    t = threading.Thread(target=work, daemon=True)
    t.start(); t.join(limit)
    if t.is_alive(): return {'ok': False, 'error': 'timeout'}, None, t
    return box['reply'], box.get('kind'), None

def serve(functions, name=None, settings=None, limit=60, stop=None, ready=None):
    """Answer agents' calls until stopped. Returns when `stop` (a threading.Event) is set.

    functions  {operation: function(agent, args, settings)}. They must be exactly the operations
               the declaration lists.
    name       the service. Unset, it is $NOBBY_SERVICE, which the launcher sets.
    settings   what the service's own settings accept, as config.py declares it. Unset, the
               service takes none and its functions get {}.
    limit      seconds one call may take before the agent is answered `timeout`.
    ready      a threading.Event set once every socket listens; for tests."""
    name = name or os.environ.get('NOBBY_SERVICE') or ''
    decl = declaration(name)
    if set(functions) != set(decl['ops']):
        raise config.ConfigError(f'{decl["source"]}: the declaration lists {", ".join(sorted(decl["ops"])) or "nothing"}; '
                                 f'the service answers {", ".join(sorted(functions)) or "nothing"}')
    mine = _settings(decl, settings or {})
    agents, root = served(name), paths.service('run', name)
    os.makedirs(root, mode=0o755, exist_ok=True)
    for old in os.listdir(root):                 # an agent the owner no longer lists loses its socket
        try: os.unlink(os.path.join(root, old, SOCKET))
        except OSError: pass
        if old not in agents:
            try: os.rmdir(os.path.join(root, old))
            except OSError: pass
    sel, listening, late = selectors.DefaultSelector(), [], []
    try:
        for agent in agents:
            s, path = _listen(root, agent)
            listening.append((s, path))
            sel.register(s, selectors.EVENT_READ, agent)
        # The owner's file is read once more now that every socket exists, and an agent it no longer lists loses the
        # socket made above. `nobby remove` takes the agent's name out of the file and then looks for the agent's
        # directory here (removal.stop_serving()): with one read only, a name taken out between that read and the
        # mkdir was served, and nobby remove, finding no directory yet, did not restart this service. With this read,
        # a name taken out before it is dropped here, and one taken out after it has its directory, which nobby
        # remove finds. Found by an outside review of ded3bbd; not made to happen on a machine.
        still = served(name)
        for s, path in [(s, path) for s, path in listening if os.path.basename(os.path.dirname(path)) not in still]:
            sel.unregister(s); s.close(); listening.remove((s, path))
            for remove, what in ((os.unlink, path), (os.rmdir, os.path.dirname(path))):
                try: remove(what)
                except OSError: pass
        if ready: ready.set()
        while not (stop and stop.is_set()):
            for key, _ in sel.select(0.2):
                try: conn, _ = key.fileobj.accept()
                except OSError: continue
                with conn:
                    agent, unit = _caller(conn)
                    if agent != key.data:
                        # Refused before anything is read, so a caller that is not this agent cannot hold the service.
                        print(f'service {name}: {unit or "a process in no unit"} on the socket of {key.data}: denied', file=sys.stderr, flush=True)
                        _answer(conn, {'ok': False, 'error': 'denied'})
                    else: _one(conn, name, agent, functions, mine, limit, late)
    finally:
        sel.close()
        for s, path in listening:
            s.close()
            try: os.unlink(path)
            except OSError: pass

def _listen(root, agent):
    """Create one agent's directory and socket under `root` -> (the listening socket, its path).
    The directory has mode 0755 and the socket 0666 from the moment each exists: see "Who can
    connect" at the top. A directory kept from an earlier run is set to 0755."""
    folder = os.path.join(root, agent); path = os.path.join(folder, SOCKET)
    if len(path.encode()) > 100: raise config.ConfigError(f'{path} is too long for a socket: shorten the name of the service or the agent')
    old = os.umask(0)
    try:
        try: os.mkdir(folder, 0o755)
        except FileExistsError:             # kept from the last run, so a running agent still sees it
            try: os.chmod(folder, 0o755)    # one an earlier release made was 0750, for a group
            except OSError: pass
        os.umask(0o111)                     # the socket is 0666 from the moment it exists
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try: s.bind(path)
        except OSError: s.close(); raise
    finally: os.umask(old)
    s.listen(16); s.setblocking(False)
    return s, path

def run(functions, settings=None, **more):
    """serve(), for a service's program: what is wrong with a declaration or with settings is
    printed in one line and ends the program with exit status 2."""
    try: serve(functions, settings=settings, **more)
    except config.ConfigError as e:
        print(f'service: {e}', file=sys.stderr); sys.exit(2)

def launch(argv):
    """libexec/run-service NAME: start the program the declaration of NAME names, with
    NOBBY_SERVICE set to NAME. Returns an exit status only when it could not start it: 2."""
    if len(argv) != 1:
        print('usage: run-service NAME', file=sys.stderr); return 2
    try: decl = declaration(argv[0])
    except config.ConfigError as e:
        print(f'run-service: {e}', file=sys.stderr); return 2
    program = decl['exec']
    if not (os.path.isfile(program) and os.access(program, os.X_OK)):
        print(f'run-service: {decl["source"]} [service]: "exec" names {program}, which is not an executable file', file=sys.stderr); return 2
    os.environ['NOBBY_SERVICE'] = decl['name']
    try: os.execv(program, [program])
    except OSError as e:
        print(f'run-service: {program} could not be started ({e.strerror})', file=sys.stderr); return 2

def _one(conn, name, agent, functions, settings, limit, late):
    """Read one request from one agent and answer it. `late` holds the thread of a call that ran
    past its limit: while it is alive nothing else is run, and the agent is answered `busy`."""
    conn.settimeout(READ)
    try: data = _line(conn, READ)                    # one connection is served at a time: a slow sender delays the others by READ seconds at most
    except OSError: return
    kind, op = None, '?'
    if len(data) > MAX: reply = {'ok': False, 'error': 'too_large'}
    else:
        try: req = json.loads(data)
        except (ValueError, RecursionError): req = None     # deeply nested brackets: RecursionError is not a ValueError
        if not isinstance(req, dict) or not isinstance(req.get('op'), str) or not isinstance(req.get('args', {}), dict):
            reply = {'ok': False, 'error': 'bad_request'}
        elif req['op'] not in functions: reply = {'ok': False, 'error': 'unknown_op'}
        else:
            op = req['op']
            if late and late[0].is_alive(): reply = {'ok': False, 'error': 'busy'}
            else:
                reply, kind, running = _run(functions[op], agent, req.get('args', {}), settings, limit)
                late[:] = [running] if running else []
    if not reply['ok']:   # one line for the journal: who, what and an error code. Never an argument, never a message.
        print(f'service {name}: {agent} {op}: {reply["error"]}' + (f' ({kind})' if kind else ''), file=sys.stderr, flush=True)
    _answer(conn, reply)
