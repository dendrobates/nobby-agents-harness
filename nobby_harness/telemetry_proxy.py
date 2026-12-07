# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The telemetry proxy: what listens where every agent sends its spans, 127.0.0.1:4318, and keeps
each span on this machine as one entry in the journal (docs/design/telemetry-delivery.md).

Every sender in the harness posts OTLP over HTTP to that address: the library (otel.py), the
command nobby-agent, a plugin inside an adopted agent, and a `claude -p` child. Without a listener
every span is dropped. This is the listener the package starts, so that telemetry is kept with
nothing to set up.

What it does with a request:

- A request to /v1/traces whose body is JSON is read. Each span in it becomes one journal entry
  that holds the whole span: the trace, the span's own ids, its name, its start, end and
  duration, how it ended, and every attribute as a field of its own, the values an agent's
  author chose among them. The span as it was sent is in the entry too, as JSON.
- Any other request it knows is answered and counted, and not kept: a body that is protobuf, and
  logs and metrics. A line in the journal says how many, at most once a minute.
- The sender is answered before anything is written, so an agent never waits on the journal.

An entry's fields:

    NOBBY_TELEMETRY=span                 every entry this writes has NOBBY_TELEMETRY
    NOBBY_AGENT, NOBBY_SERVICE           gen_ai.agent.name, and the resource's service.name
    NOBBY_TRACE_ID, NOBBY_SPAN_ID, NOBBY_PARENT_SPAN_ID
    NOBBY_SPAN_NAME, NOBBY_SPAN_KIND
    NOBBY_START_NS, NOBBY_END_NS, NOBBY_DURATION_MS
    NOBBY_STATUS                         ok, error or unset; NOBBY_STATUS_MESSAGE when there is one
    SPAN_<ATTRIBUTE>                     each attribute of the span: gen_ai.usage.input_tokens is
                                         SPAN_GEN_AI_USAGE_INPUT_TOKENS
    RESOURCE_<ATTRIBUTE>                 each attribute of the resource
    NOBBY_SPAN_JSON                      the resource, the scope and the span as they were sent

So `journalctl NOBBY_TELEMETRY=span NOBBY_AGENT=NAME -o json` is one agent's spans, and
`journalctl NOBBY_TRACE_ID=ID` is one run. The journal adds fields of its own that no sender can
set, _SYSTEMD_UNIT among them: an entry that has NOBBY_TELEMETRY and was not written by
nobby-telemetry-proxy.service was not written by this.

A journal field's name is capital letters, digits and `_`, at most 64 characters. An attribute's
name is written that way, so two attributes can come to one name; the first is kept as a field,
and both are in NOBBY_SPAN_JSON. A value longer than VALUE bytes is cut, an entry holds at most
FIELDS attributes, and a span longer than WHOLE bytes as JSON is not copied whole. NOBBY_CUT
says when any of that happened.

What one sender can take from the others is kept small: a request is at most MOST bytes, also
after it is unpacked, has WAIT seconds to arrive, and no more than CONNECTIONS are held at once.

What it does not prevent: any program on this machine sending spans under any agent's name, since
every local port is open to every agent and the request states the name; and an agent filling
the journal, which the journal's own limits bound for this service as a whole.

It holds no key, opens no file and sends nothing on. Sending on to a backend is a later step.

run() is the service, nobby-telemetry-proxy.service. When the port is taken it ends with status
3 and the unit does not start it again: a collector the owner already runs there keeps receiving.
"""
import errno, http.server, json, socket, socketserver, struct, sys, threading, time, zlib

HOST, PORT = '127.0.0.1', 4318
SIGNALS = {'/v1/traces': 'traces', '/v1/logs': 'logs', '/v1/metrics': 'metrics'}
JOURNAL = '/run/systemd/journal/socket'
MOST = 4 * 1024 * 1024         # the bytes of one request, as sent and as unpacked
WAIT = 10                      # seconds a request may take to arrive, and a connection may be silent
CONNECTIONS = 256              # the connections held at once
NAME = 64                      # the characters of a journal field's name
VALUE = 16384                  # the bytes kept of one field's value
FIELDS = 256                   # the attributes kept as fields in one entry
WHOLE = 65536                  # the bytes of a span as JSON, above which it is not copied whole
TELL = 60                      # seconds between lines that count what was not kept
TAKEN = 3                      # run()'s status when the port is in use

def _list(x): return x if isinstance(x, list) else []
def _dict(x): return x if isinstance(x, dict) else {}

def _plain(v):
    """An OTLP value ({'stringValue': ...}, {'intValue': ...}, ...) as a Python value."""
    v = _dict(v)
    for key in ('stringValue', 'boolValue', 'doubleValue', 'bytesValue'):
        if key in v: return v[key]
    if 'intValue' in v:
        try: return int(v['intValue'])
        except (TypeError, ValueError): return str(v['intValue'])
    if 'arrayValue' in v: return [_plain(x) for x in _list(_dict(v['arrayValue']).get('values'))]
    if 'kvlistValue' in v: return {str(_dict(x).get('key')): _plain(_dict(x).get('value')) for x in _list(_dict(v['kvlistValue']).get('values'))}
    return ''

def _text(v):
    """A value as the text of a journal field."""
    if isinstance(v, bool): return 'true' if v else 'false'
    if isinstance(v, str): return v
    if isinstance(v, (int, float)): return str(v)
    try: return json.dumps(v, separators=(',', ':'), ensure_ascii=False)
    except (TypeError, ValueError): return str(v)

def field(prefix, key):
    """The journal field an attribute is written as: `gen_ai.agent.name` -> SPAN_GEN_AI_AGENT_NAME."""
    return (prefix + ''.join(c if c.isascii() and c.isalnum() else '_' for c in str(key)).upper())[:NAME]

def _whole(n):
    try: return int(n)
    except (TypeError, ValueError): return None

BUDGET = 49152                 # the bytes of one entry's fields together, the span as JSON apart
KINDS = {1: 'internal', 2: 'server', 3: 'client', 4: 'producer', 5: 'consumer'}

def _entry(resource, shared, service, scope, span):
    """One span as the fields of one journal entry."""
    cut = set()
    given = _list(span.get('attributes'))
    attrs = {}
    for a in given[:FIELDS]:
        a = _dict(a); attrs.setdefault(field('SPAN_', a.get('key')), _text(_plain(a.get('value'))))
    if len(given) > FIELDS: cut.add('attributes')
    agent = attrs.get('SPAN_GEN_AI_AGENT_NAME', '')
    start, end = _whole(span.get('startTimeUnixNano')), _whole(span.get('endTimeUnixNano'))
    ms = None if start is None or end is None else round(max(0, end - start) / 1e6, 3)
    status = _dict(span.get('status')); code = status.get('code')
    how = 'error' if code in (2, 'STATUS_CODE_ERROR') else 'ok' if code in (1, 'STATUS_CODE_OK') else 'unset'
    name, said = _text(span.get('name') or ''), _text(status.get('message') or '')
    kind = span.get('kind')
    kind = KINDS.get(kind, '') if isinstance(kind, int) else str(kind or '').replace('SPAN_KIND_', '').lower()
    message = f'{agent or "-"}: {name}' + (f', {ms:g} ms' if ms is not None else '') + ((', failed' + (f': {said}' if said else '')) if how == 'error' else '')
    e = {'MESSAGE': message, 'PRIORITY': '4' if how == 'error' else '6', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'span',
         'NOBBY_AGENT': agent, 'NOBBY_SERVICE': service, 'NOBBY_TRACE_ID': _text(span.get('traceId') or ''),
         'NOBBY_SPAN_ID': _text(span.get('spanId') or ''), 'NOBBY_PARENT_SPAN_ID': _text(span.get('parentSpanId') or ''),
         'NOBBY_SPAN_NAME': name, 'NOBBY_SPAN_KIND': kind, 'NOBBY_START_NS': '' if start is None else str(start),
         'NOBBY_END_NS': '' if end is None else str(end), 'NOBBY_DURATION_MS': '' if ms is None else f'{ms:g}',
         'NOBBY_STATUS': how, 'NOBBY_STATUS_MESSAGE': said}
    used = 0
    def fit(k, v, always):
        # The value as it is kept: cut at VALUE bytes, and None when the entry has no room left.
        nonlocal used
        b = v.encode('utf-8', 'replace')
        if len(b) > VALUE: v = b[:VALUE].decode('utf-8', 'ignore'); b = v.encode('utf-8'); cut.add('value')
        if not always and used + len(k) + len(b) > BUDGET: cut.add('size'); return None
        used += len(k) + len(b)
        return v
    for k in list(e): e[k] = fit(k, e[k], True)
    for source in (shared, attrs):                              # the resource's, then the span's own
        for k, v in source.items():
            v = fit(k, v, False)
            if v is not None: e[k] = v
    try: whole = json.dumps({'resource': resource, 'scope': scope, 'span': span}, separators=(',', ':'), ensure_ascii=False)
    except (TypeError, ValueError): whole = ''
    if whole and len(whole.encode('utf-8', 'replace')) <= WHOLE: e['NOBBY_SPAN_JSON'] = whole
    else: cut.add('json')
    if cut: e['NOBBY_CUT'] = ' '.join(sorted(cut))
    return e

def entries(doc):
    """The journal entries for a traces request read as JSON: one for each span it holds."""
    out = []
    for rs in _list(_dict(doc).get('resourceSpans')):
        rs = _dict(rs); resource = _dict(rs.get('resource'))
        shared = {}
        for a in _list(resource.get('attributes'))[:FIELDS]:
            a = _dict(a); shared.setdefault(field('RESOURCE_', a.get('key')), _text(_plain(a.get('value'))))
        for ss in _list(rs.get('scopeSpans')):
            ss = _dict(ss)
            for span in _list(ss.get('spans')):
                if isinstance(span, dict): out.append(_entry(resource, shared, shared.get('RESOURCE_SERVICE_NAME', ''), _dict(ss.get('scope')), span))
    return out

def _framed(key, value):
    """One field as the journal's own socket takes it. A value with a line break is sent with its length."""
    value = value.encode('utf-8', 'replace')
    if b'\n' in value: return key.encode() + b'\n' + struct.pack('<Q', len(value)) + value + b'\n'
    return key.encode() + b'=' + value + b'\n'

class Journal:
    """Entries written to the journal by its own socket, so that a field holds any text."""
    def __init__(self, path=JOURNAL):
        self.path, self.lock = path, threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.sock.settimeout(2)

    def write(self, fields):
        """True when the journal took the entry. Never raises. A field with no value is left out."""
        data = b''.join(_framed(k, v) for k, v in fields.items() if v != '')
        try:
            with self.lock: self.sock.sendto(data, self.path)
            return True
        except OSError: return False

    def close(self): self.sock.close()

def _unpack(body, most):
    """A gzip body unpacked, and no further than `most` bytes. OverflowError when it holds more."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, most + 1)
    if len(out) > most or d.unconsumed_tail: raise OverflowError
    return out

class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def process_request(self, request, client_address):
        p = self.proxy
        with p.lock:
            full = p.held >= p.connections
            if not full: p.held += 1
        if full: self.shutdown_request(request); return          # one more than it holds is dropped at once
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally:
            with self.proxy.lock: self.proxy.held -= 1

    def handle_error(self, request, client_address): pass       # a sender that goes away is not this service's error

def _handler(proxy):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = proxy.wait
        def log_message(self, *a): pass

        def answer(self, status, kind='application/json', body=b'{}', close=False):
            self.send_response(status); self.send_header('Content-Type', kind); self.send_header('Content-Length', str(len(body)))
            if close: self.send_header('Connection', 'close'); self.close_connection = True
            self.end_headers(); self.wfile.write(body); self.wfile.flush()

        def refuse(self, status, why):
            self.answer(status, 'application/json', json.dumps({'message': why}).encode(), close=True)

        def do_POST(self):
            signal = SIGNALS.get(self.path.split('?', 1)[0])
            if not signal: return self.refuse(404, 'this takes /v1/traces, /v1/logs and /v1/metrics')
            length = self.headers.get('Content-Length') or ''
            if self.headers.get('Transfer-Encoding') or not length.isdigit(): return self.refuse(411, 'a request says its length once, with Content-Length')
            if int(length) > proxy.most: return self.refuse(413, f'a request is at most {proxy.most} bytes')
            kind = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            packed = (self.headers.get('Content-Encoding') or '').strip().lower()
            if kind not in ('application/json', 'application/x-protobuf') or packed not in ('', 'identity', 'gzip'):
                return self.refuse(415, 'OTLP as JSON or as protobuf, as it is or as gzip')
            body = self.rfile.read(int(length))
            if len(body) != int(length): self.close_connection = True; return
            if kind != 'application/json' or signal != 'traces':
                proxy.count(signal, 'protobuf' if kind != 'application/json' else 'json')
                return self.answer(200, kind, b'{}' if kind == 'application/json' else b'')
            try:
                if packed == 'gzip': body = _unpack(body, proxy.most)
                doc = json.loads(body)
                if not isinstance(doc, dict): raise ValueError
            except OverflowError: return self.refuse(413, f'a request is at most {proxy.most} bytes when it is unpacked')
            except (ValueError, RecursionError, zlib.error): return self.refuse(400, 'the body does not read as OTLP in JSON')
            try: found = entries(doc)
            except Exception: found = []
            self.answer(200)                                    # the sender is answered before anything is written
            proxy.keep(found)

        def do_GET(self): self.refuse(405, 'this takes POST')
        do_PUT = do_DELETE = do_HEAD = do_PATCH = do_GET
    return Handler

class Proxy:
    """The listener. `write` takes one entry's fields and says whether it was kept."""
    def __init__(self, write, address=(HOST, PORT), most=MOST, connections=CONNECTIONS, wait=WAIT):
        self.write, self.most, self.connections, self.wait = write, most, connections, wait
        self.lock, self.held = threading.Lock(), 0
        self.kept, self.lost, self.unread = 0, 0, {}            # kept since it started; the other two since the last line
        self.server = _Server(address, _handler(self), bind_and_activate=False)
        self.server.proxy = self
        try: self.server.server_bind(); self.server.server_activate()
        except BaseException: self.server.server_close(); raise
        self.address = self.server.server_address

    def keep(self, found):
        """Writes each entry. One the journal does not take whole is written again without the span as JSON."""
        for e in found:
            ok = self.write(e)
            if not ok and 'NOBBY_SPAN_JSON' in e:
                e = {k: v for k, v in e.items() if k != 'NOBBY_SPAN_JSON'}
                e['NOBBY_CUT'] = ' '.join(sorted(set(e.get('NOBBY_CUT', '').split()) | {'json'}))
                ok = self.write(e)
            with self.lock:
                if ok: self.kept += 1
                else: self.lost += 1

    def count(self, signal, form):
        with self.lock: self.unread[(signal, form)] = self.unread.get((signal, form), 0) + 1

    def tell(self):
        """One entry for what was not kept since the last one. None when everything was."""
        with self.lock: unread, lost = self.unread, self.lost; self.unread, self.lost = {}, 0
        if not unread and not lost: return None
        parts = [f'{n} of {signal} as {form}' for (signal, form), n in sorted(unread.items())]
        e = {'MESSAGE': 'not kept on this machine: ' + ', '.join(parts + ([f'{lost} spans the journal did not take'] if lost else [])),
             'PRIORITY': '5', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'not-kept', 'NOBBY_NOT_KEPT_SPANS': str(lost) if lost else ''}
        for (signal, form), n in unread.items(): e[f'NOBBY_NOT_KEPT_{signal}_{form}'.upper()] = str(n)
        self.write(e)
        return e

    def serve(self): self.server.serve_forever(poll_interval=0.5)
    def close(self): self.server.shutdown(); self.server.server_close()

def run(address=(HOST, PORT), journal=None):
    """The service. Status TAKEN when the port is in use, and the unit does not start it again."""
    journal = journal or Journal()
    try: proxy = Proxy(journal.write, address)
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            print(f'telemetry-proxy: {address[0]}:{address[1]} is in use by another program. That program goes on receiving what agents send, and this does not start.', file=sys.stderr)
            return TAKEN
        print(f'telemetry-proxy: cannot listen on {address[0]}:{address[1]} ({e.strerror})', file=sys.stderr); return 1
    line = f'the telemetry proxy, on {proxy.address[0]}:{proxy.address[1]}: each span is kept in the journal, and nothing is sent on'
    if not journal.write({'MESSAGE': line, 'PRIORITY': '6', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'started'}):
        print(f'telemetry-proxy: the journal does not take entries at {journal.path}; spans are answered and not kept', file=sys.stderr)
    threading.Thread(target=proxy.serve, daemon=True).start()
    while True:
        time.sleep(TELL); proxy.tell()

if __name__ == '__main__': sys.exit(run())
