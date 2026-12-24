# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Spans a harness service sends for the requests it serves (docs/design/proxy-spans.md).

nobby-key-proxy.service and nobby-host-proxy.service build one span for a request or a
connection of an agent unit with span(), and give it to a Sender. The Sender POSTs OTLP/JSON to
nobby-telemetry-proxy.service on the Unix domain socket telemetry_proxy.SOCKET, from one thread
of its own. That socket accepts the two units by name (telemetry_proxy.ADMITTED).

    put()     returns at once and never raises: no request of an agent waits for a send.
    Queue     at most QUEUE spans. On overflow the oldest span is dropped and counted.
    Request   at most BATCH spans, POST /v1/traces. One socket operation may take SEND seconds.
    Failure   a request that is not answered 200 is counted and not sent again.
    said()    the counts since the last call. line() makes the text of one journald entry of them.
    close()   sends what is queued, for at most the seconds given, when the service stops.

context() gives a span its trace ID and parent span ID (docs/design/proxy-spans.md, "Trace ID
and parent span"). Units reads what that rule needs of an agent unit, once for each run ID.
Limit bounds the spans a service sends for refusals: REFUSALS for each agent in WINDOW seconds.

Every span has the attribute nobby.source=harness (telemetry_proxy.SOURCE), which the telemetry
proxy accepts on that socket and rejects on TCP port 4318.

Python standard library only.
"""
import collections, http.client, json, os, re, socket, threading, time
from . import agent_config, peer as peers, run_span, telemetry_proxy as tp

QUEUE = 1024                   # the spans that wait to be sent
BATCH = 64                     # the spans of one request
SEND = 2                       # seconds one socket operation of a send may take
TELL = 60                      # seconds between journald entries that count the spans not sent
TEXT = 256                     # the characters sent of a text attribute's value
RUNS = 1024                    # the run IDs whose unit settings are remembered
REFUSALS, WINDOW = 16, 10      # the spans for refusals of one agent in that many seconds
STOPPED = 'service-stopped'    # nobby.end on the span of a request or connection in progress when the service stops
KIND_CLIENT, STATUS_ERROR = 3, 2
TRACEPARENT = re.compile(r'00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}\Z')     # W3C Trace Context, version 00
SCOPE, SERVICE = 'nobby-agents', 'agents'      # the instrumentation scope's name, and service.name, as libexec/run-span sends them

def trace_id(): return os.urandom(16).hex()
def span_id(): return os.urandom(8).hex()

def traceparent(value):
    """A traceparent header -> (trace ID, parent span ID), or None when it is absent, not version
    00, or names a trace ID or a span ID of zeros."""
    m = TRACEPARENT.match((value or '').strip())
    if not m or not m.group(1).strip('0') or not m.group(2).strip('0'): return None
    return m.group(1), m.group(2)

def context(header, unit, run_id, mode):
    """The trace ID and the parent span ID of a span for a request of an agent unit -> (trace ID,
    parent span ID or None). header: the request's traceparent header, or None. run_id: the
    unit's systemd invocation ID, or None. mode: Units.of()'s.

        a valid header                                          the header's trace ID and parent
        the transient unit of `nobby run NAME`                  the run ID; the run span
        the transient unit of `nobby run NAME -- COMMAND`       the run ID; no parent: no run span is sent for it
        an agent unit a run of which ends (agent_config.ENDS)   the run ID; the run span
        a daemon agent unit, or mode or run ID unknown          a new trace ID; no parent

    The run span's ID is the first 16 hexadecimal digits of the run ID (nobby_harness/run_span.py)."""
    got = traceparent(header)
    if got: return got
    if run_id:
        manual = peers.manual(unit)
        if manual: return run_id, (run_id[:16] if manual[1] == 'run' else None)
        if mode in agent_config.ENDS: return run_id, run_id[:16]
    return trace_id(), None

class Units:
    """What a span needs of an agent unit, read with `systemctl show` and `busctl` once for each run ID."""
    def __init__(self, show=None, most=RUNS, commands=None):
        self.show, self.most = show or run_span._show, most      # (unit, *properties) -> {property: value}, {} on failure
        self.commands = commands or (lambda unit: agent_config.commands(unit, run_span.SEND))    # (unit) -> the commands of ExecStart=, None on failure
        self.known, self.lock = collections.OrderedDict(), threading.Lock()

    def of(self, unit, run_id):
        """-> (mode, off). mode: how the unit runs, from what systemd has loaded (agent_config.how()): 'daemon',
        'scheduled', 'triggered' or 'manual'; None when a property or the commands of ExecStart= cannot be read.
        off: the unit sets NOBBY_OTEL=off, so no span is sent for it, as no run span is. With no run ID nothing
        is read: (None, False)."""
        if not unit or not run_id: return None, False
        with self.lock:                                           # one child process at a time
            if (unit, run_id) in self.known: self.known.move_to_end((unit, run_id)); return self.known[(unit, run_id)]
            try: got, found = self.show(unit, 'TriggeredBy', 'Restart', 'Environment'), self.commands(unit)
            except Exception: got, found = {}, None
            mode = agent_config.how(got, found)[0]
            off = 'NOBBY_OTEL=off' in (got.get('Environment') or '').split()
            if mode is not None:                                  # a failed read is retried at the next request
                self.known[(unit, run_id)] = (mode, off)
                while len(self.known) > self.most: self.known.popitem(last=False)
            return mode, off

class Limit:
    """At most `most` events for each key in `seconds`. The events over the limit are counted."""
    def __init__(self, most=REFUSALS, seconds=WINDOW, clock=time.monotonic):
        self.most, self.seconds, self.clock = most, seconds, clock
        self.at, self.over, self.lock = {}, {}, threading.Lock()   # key -> [the window's start, events in it]; key -> events over the limit, not yet reported

    def allow(self, key):
        """Whether one more event of this key is within the limit. One that is not is counted."""
        now = self.clock()
        with self.lock:
            w = self.at.get(key)
            if w is None or now - w[0] >= self.seconds: w = self.at[key] = [now, 0]
            if w[1] < self.most: w[1] += 1; return True
            self.over[key] = self.over.get(key, 0) + 1
            return False

    def skipped(self):
        """The events over the limit since the last call -> {key: count}."""
        now = self.clock()
        with self.lock:
            out, self.over = self.over, {}
            self.at = {k: w for k, w in self.at.items() if now - w[0] < self.seconds}
        return out

def _attr(key, value):
    if isinstance(value, bool): return {'key': key, 'value': {'boolValue': value}}
    if isinstance(value, int): return {'key': key, 'value': {'intValue': str(value)}}
    if isinstance(value, float): return {'key': key, 'value': {'doubleValue': value}}
    if isinstance(value, (list, tuple)): return {'key': key, 'value': {'arrayValue': {'values': [{'stringValue': str(v)[:TEXT]} for v in value]}}}
    return {'key': key, 'value': {'stringValue': str(value)[:TEXT]}}

def span(name, trace, start_ns, end_ns, attributes, parent=None, error=None, ident=None):
    """One OTLP/JSON span of kind CLIENT -> dict. trace: 32 hexadecimal digits. parent: the parent's
    span ID, or None for a root span. attributes: {key: value}, with a str, bool, int, float or
    list value; a key whose value is None is omitted. error: the status message of a span with
    status ERROR, or None for a span with no status. ident: the span ID, else a random one."""
    attrs = [_attr(k, v) for k, v in attributes.items() if v is not None and k != tp.SOURCE] + [_attr(tp.SOURCE, tp.HARNESS)]
    one = {'traceId': trace, 'spanId': ident or span_id(), 'name': str(name)[:TEXT], 'kind': KIND_CLIENT,
           'startTimeUnixNano': str(start_ns), 'endTimeUnixNano': str(max(start_ns, end_ns)), 'attributes': attrs,
           'status': {} if error is None else {'code': STATUS_ERROR, 'message': str(error)[:TEXT]}}
    if parent: one['parentSpanId'] = parent
    return one

def request(spans):
    """The OTLP/JSON body of one POST /v1/traces -> dict."""
    return {'resourceSpans': [{'resource': {'attributes': [_attr('service.name', SERVICE)]}, 'scopeSpans': [{'scope': {'name': SCOPE}, 'spans': list(spans)}]}]}

class _Unix(http.client.HTTPConnection):
    """An HTTP connection over a Unix domain socket."""
    def __init__(self, path, wait): super().__init__('localhost', timeout=wait); self.unix = path
    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(self.timeout)
        try: s.connect(self.unix)
        except BaseException: s.close(); raise
        self.sock = s

class Sender:
    """The queue and the one thread that sends it. path: the socket of the telemetry proxy."""
    def __init__(self, path=None, most=QUEUE, batch=BATCH, wait=SEND, start=True):
        self.path, self.most, self.batch, self.wait = path or tp.SOCKET, most, batch, wait
        self.items, self.lock, self.ready, self.ended = collections.deque(), threading.Lock(), threading.Event(), False
        self.sent, self.dropped, self.failed, self.why = 0, 0, 0, ''    # since the last said(): spans sent; dropped from a full queue; in requests not answered 200, and the first reason
        self.thread = threading.Thread(target=self._run, daemon=True)
        if start: self.thread.start()

    def put(self, one):
        """Queue one span, from span(). After close() the span is counted as dropped."""
        with self.lock:
            if self.ended: self.dropped += 1; return
            self.items.append(one)
            if len(self.items) > self.most: self.items.popleft(); self.dropped += 1
        self.ready.set()

    def _post(self, spans):
        """Send one request -> 200, another HTTP status, or the class name of the failure. Never raises."""
        c = _Unix(self.path, self.wait)
        try:
            c.request('POST', '/v1/traces', json.dumps(request(spans), separators=(',', ':')).encode(), {'Content-Type': 'application/json', 'Connection': 'close'})
            r = c.getresponse(); r.read(); return r.status
        except (OSError, http.client.HTTPException) as e: return type(e).__name__
        finally: c.close()

    def _run(self):
        while True:
            self.ready.wait()
            with self.lock:
                spans = [self.items.popleft() for _ in range(min(self.batch, len(self.items)))]
                if not spans:
                    if self.ended: return
                    self.ready.clear()
                    continue
            how = self._post(spans)
            with self.lock:
                if how == 200: self.sent += len(spans)
                else: self.failed += len(spans); self.why = self.why or str(how)

    def said(self):
        """The counts since the last call -> {sent, dropped, failed, why, waiting}."""
        with self.lock:
            out = {'sent': self.sent, 'dropped': self.dropped, 'failed': self.failed, 'why': self.why, 'waiting': len(self.items)}
            self.sent, self.dropped, self.failed, self.why = 0, 0, 0, ''
        return out

    def close(self, wait=SEND):
        """Send what is queued, for at most `wait` seconds -> whether the queue was emptied."""
        with self.lock: self.ended = True
        self.ready.set()
        if self.thread.is_alive(): self.thread.join(wait)
        with self.lock: return not self.items

def line(said):
    """The text of one journald entry for what said() returned -> str, or None when every span was sent."""
    parts = ([f'{said["dropped"]} dropped, the oldest first: the queue of {QUEUE} spans was full'] if said['dropped'] else []) \
          + ([f'{said["failed"]} in requests the telemetry proxy did not answer with 200 (the first: {said["why"]})'] if said['failed'] else [])
    return 'spans not sent to the telemetry proxy: ' + '; '.join(parts) if parts else None
