# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The telemetry proxy: the OTLP/HTTP receiver at 127.0.0.1:4318, where every agent sends its
spans. It stores each span as one journal entry (docs/design/telemetry-delivery.md).

Every OTLP client in the harness posts OTLP over HTTP to that address: the library (otel.py), the
command nobby-agent, a plugin inside an adopted agent, and a `claude -p` child. Without a listener
every span is dropped. This is the listener the package starts, so that telemetry is stored with
nothing to set up.

What it does with a request:

- A request to /v1/traces whose body is JSON is parsed. Each span in it becomes one journal entry
  that holds the whole span: the trace ID, the span ID and parent span ID, its name, its start,
  end and duration, its status, and every attribute as a field of its own, including the values
  an agent's author chose. The span as received is in the entry too, as JSON.
- Any other request it recognizes is read for the two attributes it checks, answered and
  counted, and not stored: a protobuf body, and logs and metrics. A journal line reports how
  many, at most once a minute.
- The client is answered before anything is written, so an agent never waits on the journal.

An entry's fields:

    NOBBY_TELEMETRY=span                 every entry this writes has NOBBY_TELEMETRY
    NOBBY_AGENT, NOBBY_SERVICE           gen_ai.agent.name of the span, or of its resource when the
                                         span has none, or NAME when the sender's unit is that of
                                         the agent NAME; and the resource's service.name
    NOBBY_RUN_ID                         the invocation ID of the sender's unit, when it is an agent's and the
                                         kernel gives one. From the kernel, as NOBBY_UNIT is: no attribute is
                                         written to this field
    NOBBY_UNIT                           the sender's unit, when it is an agent's: agent-NAME.service,
                                         or the transient unit of `nobby run NAME`
    NOBBY_TRACE_ID, NOBBY_SPAN_ID, NOBBY_PARENT_SPAN_ID
    NOBBY_SPAN_NAME, NOBBY_SPAN_KIND
    NOBBY_START_NS, NOBBY_END_NS, NOBBY_DURATION_MS
    NOBBY_STATUS                         ok, error or unset; NOBBY_STATUS_MESSAGE when there is one
    SPAN_<ATTRIBUTE>                     each attribute of the span: gen_ai.usage.input_tokens is
                                         SPAN_GEN_AI_USAGE_INPUT_TOKENS
    RESOURCE_<ATTRIBUTE>                 each attribute of the resource
    NOBBY_SPAN_JSON                      the resource, the scope and the span as received

So `journalctl NOBBY_TELEMETRY=span NOBBY_AGENT=NAME -o json` is one agent's spans, and
`journalctl NOBBY_TRACE_ID=ID` is one run. journald adds trusted fields that no client can set,
_SYSTEMD_UNIT among them: an entry that has NOBBY_TELEMETRY and whose _SYSTEMD_UNIT is not
nobby-telemetry-proxy.service was not written by this service.

A journal field's name is upper-case letters, digits and `_`, at most 64 characters. An
attribute's name is converted to that form, so two attributes can map to one name; the first is
stored as a field, and both are in NOBBY_SPAN_JSON. A value longer than VALUE bytes is
truncated, an entry holds at most FIELDS attributes, and a span longer than WHOLE bytes as JSON
is not copied in full. NOBBY_TRUNCATED is set when any of that happened.

What one client can take from the others is bounded: a request is at most MOST bytes, also
after decompression, has WAIT seconds to arrive, and no more than CONNECTIONS are held at once.
SOCKET, where the harness sends its own spans, has its own limits (HARNESS_MOST, HARNESS_HELD,
HARNESS_CONNECTIONS): a sender on the port takes none of what a request there needs.

Whose name a request may state (docs/design/agent-identity.md). The sender's unit is read from
the kernel for each connection to the port (peer.py), before a request is read. Every
gen_ai.agent.name in a request is compared with it, for traces, logs and metrics. In JSON that
is the value of every attribute that is written to the journal field of gen_ai.agent.name. In
protobuf it is the value of every attribute with that key, compared without case, that
otlp_protobuf.py reads: it reads attribute keys and builds no message.

    the sender's unit          gen_ai.agent.name                  answer
    an agent's, NAME           NAME, or absent                    200; the entry has NOBBY_AGENT=NAME
    an agent's, NAME           any other value                    400
    not an agent's             the name of an installed agent     400
    not an agent's             any other name, or absent          200; the entry has no NOBBY_UNIT

An installed agent is one with a unit file agent-NAME.service in UNIT_DIRS. A request that is
answered 400 is neither stored nor forwarded. Each distinct pair of unit and name is reported in
one journal entry, NOBBY_TELEMETRY=rejected with NOBBY_REJECTED_UNIT, NOBBY_REJECTED_NAME and
NOBBY_REJECTED_COUNT, at most once a minute and for at most PAIRS pairs; one more entry counts
the rest. When the unit of a sender cannot be determined, every request on that connection is
answered 503, and an entry NOBBY_TELEMETRY=unidentified counts them. What was counted and not yet
reported is written when the service is stopped with SIGTERM. run() makes one lookup of
its own before it serves; when that fails it exits with status UNIDENTIFIED and the unit does not
restart it.

When run() starts with a backend set, it sends the backend one test request, check(), and writes
the result as one entry, NOBBY_TELEMETRY=export-check with NOBBY_BACKEND, NOBBY_EXPORT_CHECK
(sent, refused or later) and NOBBY_EXPORT_STATUS. nobby telemetry export reads that entry.

A body that cannot be read, as JSON or as protobuf, is answered 400 for every signal.

What it does not prevent: an attribute in a protobuf field that otlp_protobuf.TREES does not
have, which a later version of OTLP may add; a program that is not in an agent's unit sending
spans with a name that is no installed agent's; and an agent filling the journal, which
journald's own limits bound for this service as a whole.

Export. With nothing set, nothing leaves the machine. When the owner has set a backend
([export] in /etc/nobby-agents/telemetry.conf, written by nobby telemetry export), every request
it accepts is also forwarded to that backend unchanged: the same path, the same body, byte for
byte, and the same content type, with the backend's key added in the header the backend names.
That applies to what it does not store too: protobuf, logs and metrics.

A backend is one small file, [backend] with `address` and, when it takes a key, `header`;
`check`, when the backend has a path that reports whether it accepts the key, is for the command
that sets a backend, and is not used here. The owner's are in
/etc/nobby-agents/telemetry-backends/NAME.conf and take precedence over the ones the package
ships. The key is a systemd credential of the unit and is read once at startup; it is in no
file this service can open afterwards, in no line it logs, and it is sent to the backend's
address only: a redirect from the backend is not followed.

`through` in [export] is the address of the egress proxy's listener for this service. The unit
lets the service reach loopback addresses and no other, so the egress proxy, with a list that
holds the backend's host alone, is the only route out. A backend on this machine needs none.

Requests wait in a queue of at most QUEUE requests and QUEUE_BYTES bytes. When the backend does
not answer, or answers 408, 429 or a status of 500 or above, the request is retried, after a
longer wait each time. When the queue is full the oldest request is dropped. A request the
backend refuses with any other status is not retried. A journal line reports how many were
dropped or refused, and when requests wait because the backend does not answer, at most once a
minute. Storing spans in the journal never waits on any of it.

Invalid settings do not stop it: it logs what is wrong, stores spans in the journal, and exports
nothing.

run() is the service, nobby-telemetry-proxy.service. When the port is in use it exits with status
3 and the unit does not restart it: a collector the owner already runs there keeps receiving.
When it cannot determine the unit of a connection's sender it exits with status 4, and the unit
has failed and is not restarted.
"""
import collections, errno, gzip, http.server, json, os, re, signal, socket, socketserver, struct, sys, threading, time, urllib.error, urllib.parse, urllib.request, zlib
from . import config, otlp_protobuf, paths, peer as peers, span_context

HOST, PORT = '127.0.0.1', 4318
SIGNALS = {'/v1/traces': 'traces', '/v1/logs': 'logs', '/v1/metrics': 'metrics'}
JOURNAL = '/run/systemd/journal/socket'
MOST = 4 * 1024 * 1024         # the bytes of one request, compressed and decompressed
WAIT = 10                      # seconds a request may take to arrive, and a connection may be silent
SPANS = 10000                  # the spans of one traces request. Each is one journal entry. An OpenTelemetry SDK sends 512 at most by default
HELD = MOST                    # the bytes of request bodies read, parsed and handled at one time, of all connections together
CONNECTIONS = 256              # the connections held at once on the port agents send to
# The harness's own spans arrive on SOCKET. Its requests have their own limits, bytes and connections,
# so that no sender on the port can take what a request of the harness needs.
HARNESS_MOST = 1024 * 1024     # the bytes of one request on SOCKET. harness_spans.py sends at most 64 spans in one
HARNESS_HELD = HARNESS_MOST    # the bytes of request bodies of SOCKET handled at one time
HARNESS_CONNECTIONS = 64       # the connections held at once on SOCKET
NAME = 64                      # the characters of a journal field's name
VALUE = 16384                  # the bytes stored of one field's value
FIELDS = 256                   # the attributes stored as fields in one entry
WHOLE = 65536                  # the bytes of a span as JSON, above which it is not copied in full
TELL = 60                      # seconds between lines that count what was not stored
TAKEN = 3                      # run()'s status when the port is in use
UNIDENTIFIED = 4               # run()'s status when it cannot determine the unit of a connection's sender
UNIT_DIRS = ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system')   # where an installed agent's unit file is
AGENT_NAME = 'GEN_AI_AGENT_NAME'   # field('', 'gen_ai.agent.name'): entries() reads the agent's name from SPAN_ and RESOURCE_ + this
PAIRS = 16                     # the distinct (unit, name) pairs of rejected requests reported in one interval
SHOWN = 200                    # the characters of a rejected name written to the journal
SETTINGS = 'telemetry'         # /etc/nobby-agents/telemetry.conf
CREDENTIAL = 'telemetry-key'   # the systemd credential of the unit that holds the backend's key
QUEUE = 1024                   # the requests that wait to be exported
QUEUE_BYTES = 32 * 1024 * 1024 # and the bytes they may hold together
SEND = 10                      # seconds one send may take
AGAIN = (1, 2, 5, 15, 30)      # seconds before a send is retried, the last from then on
BACKEND = re.compile(r'[a-z0-9][a-z0-9-]{0,62}\Z')
HEADER = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}\Z")
THROUGH = re.compile(r'127\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d{1,5}\Z')
# Spans sent by the harness itself (docs/design/run-span.md, docs/design/proxy-spans.md). A harness
# process outside every agent's sandbox POSTs OTLP/JSON to the Unix domain socket SOCKET instead of
# the TCP port. A peer is accepted when its UID, read with SO_PEERCRED, is in TRUSTED, or when its
# systemd unit, from peer.of(), is in ADMITTED. SOCKET has mode SOCKET_MODE and its directory is
# 0755 (RuntimeDirectoryMode= in the unit), so that the units in ADMITTED, which run as users of
# their own, can connect; every other peer is closed before a request is read. Each span there has the
# attribute SOURCE = HARNESS, and its journal entry gets the field NOBBY_SOURCE. On the TCP port an
# OTLP/JSON request with an attribute key SOURCE anywhere is rejected with HTTP 400, so no span this
# process could parse from an agent has it.
SOCKET = os.environ.get('NOBBY_TELEMETRY_SOCKET') or '/run/nobby-telemetry/harness.sock'
SOURCE, HARNESS = 'nobby.source', 'harness'
TRUSTED = (0,)                 # the UIDs accepted on SOCKET
ADMITTED = ('nobby-key-proxy.service', 'nobby-host-proxy.service')   # the units accepted on SOCKET, whatever their UID
SOCKET_MODE = 0o666            # the mode of SOCKET: the unit's UMask= would leave it 0700
TOO_MANY = 'spans'             # reject_key()'s key for a request rejected for more than SPANS spans
RUN_SPAN = 'span_id'            # reject_key()'s key for a request rejected for a span with the run span's IDs
UNCHECKED = 'check'            # reject_key()'s key for a request rejected because a check of it failed with an error
PROTOBUF_KEYS = tuple(k.encode('ascii') for k in span_context.KEYS)   # as otlp_protobuf compares them
REMEMBERED = 4096              # the (trace id, span id) pairs remembered, to drop a span sent on SOCKET a second time

def marked(doc):
    """Whether an OTLP/JSON document has an attribute with the key SOURCE on any resource, scope,
    span, span event or span link: any object with a "key" member equal to it. Iterative, not recursive."""
    todo = [doc]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            k = x.get('key')
            if isinstance(k, str) and field('', k.strip()) == _SOURCE_FIELD: return True
            todo += x.values()
        elif isinstance(x, list): todo += x
    return False

class NotOtlpJson(ValueError):
    """A JSON document that another reader of OTLP/JSON may read differently than this module does."""

def _object(pairs):
    """json.loads's object_pairs_hook: the object as a dict, or NotOtlpJson.
    - A key that is in one object twice. json.loads keeps the last of them, and a reader that takes
      each as it comes takes both: what was checked would be one, and what was forwarded both.
    - A key with an underscore. The keys of OTLP/JSON are field names in lowerCamelCase, and the
      specification states that the names of the .proto files, such as resource_spans and trace_id,
      are not valid. This module reads the lowerCamelCase names only, while some backends read both:
      a span under resource_spans would be forwarded and never checked. An attribute's own key is
      the value of a member "key", not an object key, and may have any character."""
    out = {}
    for k, v in pairs:
        if k in out: raise NotOtlpJson(f'the key "{k[:NAME]}" is in one object twice')
        if '_' in k: raise NotOtlpJson(f'"{k[:NAME]}" is not a field name of OTLP/JSON: the keys are in lowerCamelCase, such as resourceSpans and traceId')
        out[k] = v
    return out

def names(doc):
    """The value, as text, of every attribute in an OTLP/JSON document whose key is written to the
    journal field of gen_ai.agent.name: any object with a "key" member that field() converts to
    AGENT_NAME, on a resource, a scope, a span, a span event or a span link. Iterative, not recursive."""
    out, todo = [], [doc]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            k = x.get('key')
            if isinstance(k, str) and field('', k.strip()) == AGENT_NAME: out.append(_text(_plain(x.get('value'))))
            todo += x.values()
        elif isinstance(x, list): todo += x
    return out

def states(doc, keys):
    """(key, value) for every attribute in an OTLP/JSON document whose key is written to the journal
    field of one of keys: any object with a "key" member, on a resource, a scope, a span, a span
    event or a span link. field() writes every character that is not a letter or a digit as `_` and
    ignores case, so `nobby-unit`, `Nobby_Unit` and `nobby.unit` are the key `nobby.unit` here, as
    they are one journal field; surrounding whitespace is ignored too. The key returned is the one
    of keys. The value is a Python value (_plain()). Iterative, not recursive."""
    forms = {field('', k): k for k in keys}
    out, todo = [], [doc]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            k = x.get('key')
            if isinstance(k, str):
                hit = forms.get(field('', k.strip()))
                if hit is not None: out.append((hit, _plain(x.get('value'))))
            todo += x.values()
        elif isinstance(x, list): todo += x
    return out

def installed(name, dirs=UNIT_DIRS):
    """Whether name is an installed agent: a unit file agent-NAME.service is in one of dirs."""
    if not re.fullmatch(peers.NAME, name or ''): return False
    return any(os.path.lexists(os.path.join(d, f'agent-{name}.service')) for d in dirs)

def not_allowed(sender, stated, dirs=UNIT_DIRS):
    """The first of the agent names a request states that this sender may not state, or None. A sender
    in the unit of the agent NAME may state NAME alone. Any other sender may state no installed agent's name."""
    for name in stated:
        if (name != sender.agent) if sender.agent is not None else installed(name, dirs): return name
    return None

def identifies(of=None):
    """None when this process can determine the unit of the sender of a loopback TCP connection, else
    the reason it cannot (peer.check())."""
    return peers.check(of)

def has_run_span(doc):
    """Whether an OTLP/JSON document has a span with the IDs a run span has: a span ID that is the first 16
    hexadecimal digits of its own trace ID (run_span.py), compared without case and surrounding whitespace.
    The rule needs no list of the runs: it holds for the run span of every unit and every start. Two IDs
    chosen at random have this form once in 2^64. No list of the spans is made."""
    for rs in _list(_dict(doc).get('resourceSpans')):
        for ss in _list(_dict(rs).get('scopeSpans')):
            for s in _list(_dict(ss).get('spans')):
                s = _dict(s)
                trace, span = str(s.get('traceId')).strip().lower(), str(s.get('spanId')).strip().lower()
                if len(span) == 16 and len(trace) == 32 and trace.startswith(span): return True
    return False

def span_ids(doc):
    """The (traceId, spanId) of every span in an OTLP/JSON document."""
    return [(str(_dict(s).get('traceId')), str(_dict(s).get('spanId'))) for rs in _list(_dict(doc).get('resourceSpans'))
            for ss in _list(_dict(rs).get('scopeSpans')) for s in _list(_dict(ss).get('spans'))]

def from_harness(doc):
    """Whether every span in an OTLP/JSON document has the span attribute SOURCE = HARNESS."""
    spans = [s for rs in _list(_dict(doc).get('resourceSpans')) for ss in _list(_dict(rs).get('scopeSpans')) for s in _list(_dict(ss).get('spans'))]
    return bool(spans) and all(isinstance(s, dict) and any(_dict(a).get('key') == SOURCE and _plain(_dict(a).get('value')) == HARNESS
                                                             for a in _list(s.get('attributes'))) for s in spans)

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

# marked() compares keys as the journal stores them: `nobby_source` and `nobby-source` are written to the field
# SPAN_NOBBY_SOURCE as `nobby.source` is.
_SOURCE_FIELD = field('', SOURCE)

def _whole(n):
    try: return int(n)
    except (TypeError, ValueError): return None

BUDGET = 49152                 # the bytes of one entry's fields together, excluding the span as JSON
KINDS = {1: 'internal', 2: 'server', 3: 'client', 4: 'producer', 5: 'consumer'}

def _entry(resource, shared, service, scope, span, source='', unit='', named='', run=''):
    """One span as the fields of one journal entry. source: HARNESS for a span that came over SOCKET.
    unit and named: the sender's unit and its agent's name, when the unit is an agent's. run: the
    invocation ID of the sender's unit, for the field NOBBY_RUN_ID, which no attribute is written to."""
    cut = set()
    given = _list(span.get('attributes'))
    attrs = {}
    for a in given[:FIELDS]:
        a = _dict(a); attrs.setdefault(field('SPAN_', a.get('key')), _text(_plain(a.get('value'))))
    if len(given) > FIELDS: cut.add('attributes')
    agent = named or attrs.get('SPAN_' + AGENT_NAME) or shared.get('RESOURCE_' + AGENT_NAME, '')   # the sender's unit's, the span's own, or the resource's
    start, end = _whole(span.get('startTimeUnixNano')), _whole(span.get('endTimeUnixNano'))
    ms = None if start is None or end is None else round(max(0, end - start) / 1e6, 3)
    status = _dict(span.get('status')); code = status.get('code')
    how = 'error' if code in (2, 'STATUS_CODE_ERROR') else 'ok' if code in (1, 'STATUS_CODE_OK') else 'unset'
    name, said = _text(span.get('name') or ''), _text(status.get('message') or '')
    kind = span.get('kind')
    kind = KINDS.get(kind, '') if isinstance(kind, int) else str(kind or '').replace('SPAN_KIND_', '').lower()
    message = f'{agent or "-"}: {name}' + (f', {ms:g} ms' if ms is not None else '') + ((', failed' + (f': {said}' if said else '')) if how == 'error' else '')
    e = {'MESSAGE': message, 'PRIORITY': '4' if how == 'error' else '6', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'span',
         'NOBBY_AGENT': agent, 'NOBBY_UNIT': unit, 'NOBBY_RUN_ID': run, 'NOBBY_SERVICE': service, 'NOBBY_TRACE_ID': _text(span.get('traceId') or ''),
         'NOBBY_SPAN_ID': _text(span.get('spanId') or ''), 'NOBBY_PARENT_SPAN_ID': _text(span.get('parentSpanId') or ''),
         'NOBBY_SPAN_NAME': name, 'NOBBY_SPAN_KIND': kind, 'NOBBY_START_NS': '' if start is None else str(start),
         'NOBBY_END_NS': '' if end is None else str(end), 'NOBBY_DURATION_MS': '' if ms is None else f'{ms:g}',
         'NOBBY_STATUS': how, 'NOBBY_STATUS_MESSAGE': said, 'NOBBY_SOURCE': source}
    used = 0
    def fit(k, v, always):
        # The value as it is stored: truncated at VALUE bytes, and None when the entry has no room left.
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
    if cut: e['NOBBY_TRUNCATED'] = ' '.join(sorted(cut))
    return e

def count_spans(doc):
    """The spans of a traces request read as JSON: every element of every `spans` array, a span or not."""
    return sum(len(_list(_dict(ss).get('spans'))) for rs in _list(_dict(doc).get('resourceSpans')) for ss in _list(_dict(rs).get('scopeSpans')))


class Budget:
    """The bytes of request bodies this process holds at one time. A handler takes the bytes of its request
    before it reads the body and gives them back when the request is handled. Without it every connection
    could hold a body of MOST bytes, and parse it, at the same moment: the memory a body takes when parsed
    as JSON is up to 25 times its size (issue 97)."""
    def __init__(self, most):
        self.most, self.used, self.changed = most, 0, threading.Condition()

    def take(self, n, wait):
        """Wait until n more bytes fit, at most `wait` seconds -> whether they were taken."""
        n = min(n, self.most)
        until = time.monotonic() + wait
        with self.changed:
            while self.used + n > self.most:
                left = until - time.monotonic()
                if left <= 0: return False
                self.changed.wait(left)
            self.used += n
            return True

    def give(self, n):
        with self.changed: self.used -= min(n, self.most); self.changed.notify_all()


def entries(doc, source='', unit='', named='', values=None):
    """The journal entries for a traces request read as JSON, in a list: each_entry() for all of them."""
    return list(each_entry(doc, source, unit, named, values))


def each_entry(doc, source='', unit='', named='', values=None):
    """The journal entries for a traces request read as JSON: one for each span it holds, made
    one at a time as they are asked for. No list of them is made: a request has up to SPANS spans,
    and before that limit a request of MOST bytes could hold 1.4 million.
    values: what this process has for the sender's unit (span_context.Context.of()). Each is
    written to the field RESOURCE_<KEY> of its key in place of whatever the request's resource
    gave that field. Several keys are one field (field()): `nobby.unit`, `nobby-unit` and
    `nobby_unit` are RESOURCE_NOBBY_UNIT, and of those in the request the first is kept. Without
    this an attribute of the sender's under such a key, which precedes the ones this process
    appends, would be the value of the field."""
    ours = {field('RESOURCE_', k): _text(v) for k, v in (values or {}).items()}
    run = _text((values or {}).get('nobby.run_id') or '')
    for rs in _list(_dict(doc).get('resourceSpans')):
        rs = _dict(rs); resource = _dict(rs.get('resource'))
        shared = {}
        for a in _list(resource.get('attributes'))[:FIELDS]:
            a = _dict(a); shared.setdefault(field('RESOURCE_', a.get('key')), _text(_plain(a.get('value'))))
        shared.update(ours)
        for ss in _list(rs.get('scopeSpans')):
            ss = _dict(ss)
            for span in _list(ss.get('spans')):
                if isinstance(span, dict): yield _entry(resource, shared, shared.get('RESOURCE_SERVICE_NAME', ''), _dict(ss.get('scope')), span, source, unit, named, run)

def _framed(key, value):
    """One field in journald's native protocol. A value with a newline is sent length-prefixed."""
    value = value.encode('utf-8', 'replace')
    if b'\n' in value: return key.encode() + b'\n' + struct.pack('<Q', len(value)) + value + b'\n'
    return key.encode() + b'=' + value + b'\n'

class Journal:
    """Entries written through journald's native socket, so that a field can hold any text."""
    def __init__(self, path=JOURNAL):
        self.path, self.lock = path, threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.sock.settimeout(2)

    def write(self, fields):
        """True when journald accepted the entry. Never raises. A field with no value is left out."""
        data = b''.join(_framed(k, v) for k, v in fields.items() if v != '')
        try:
            with self.lock: self.sock.sendto(data, self.path)
            return True
        except OSError: return False

    def close(self): self.sock.close()

class NotOneMember(ValueError):
    """A gzip body that is not exactly one complete gzip member."""

def _unpack(body, most):
    """A gzip body decompressed, to no more than `most` bytes. OverflowError when it holds more.
    NotOneMember when the body is not one complete gzip member: it ends before the member does, or
    has bytes after it. A gzip file may hold several members (RFC 1952), and a backend's reader
    decompresses each of them; this one stops at the end of the first, so the members after it
    would be forwarded and never checked."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, most + 1)
    if len(out) > most or d.unconsumed_tail: raise OverflowError
    if not d.eof or d.unused_data: raise NotOneMember
    return out

def shipped(): return os.environ.get('NOBBY_HARNESS_TELEMETRY_BACKENDS') or '/usr/share/nobby-agents-harness/telemetry-backends'
def backend_files(name): return [paths.etc('telemetry-backends', f'{name}.conf'), os.path.join(shipped(), f'{name}.conf')]

def backend(name):
    """A backend by name -> {name, address, header, host, port, source}. The owner's file takes precedence
    over the package's. config.ConfigError when there is none or it cannot be parsed."""
    if not BACKEND.match(name or ''): raise config.ConfigError(f'"{name}" is not a backend\'s name: lower-case letters, digits and "-"')
    for source in backend_files(name):
        try:
            with open(source) as f: sections = config.parse(f.read(), source)
        except FileNotFoundError: continue
        except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
        for s in sections:
            if s != 'backend': raise config.ConfigError(f'{source}: [{s}] is not a section here; it has [backend]')
        got = config.check(sections.get('backend', {}), {'address': 'required', 'header': 'optional', 'check': 'optional'}, source, 'backend')
        try: u = urllib.parse.urlsplit(got['address']); port = u.port
        except ValueError: u = port = None
        if u is None or u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise config.ConfigError(f'{source} [backend]: "address" is the URL where the backend accepts OTLP over HTTP, such as https://api.example.com')
        header = got.get('header') or None
        if header and not HEADER.match(header): raise config.ConfigError(f'{source} [backend]: "header" is the name of one header, such as x-example-key')
        check = got.get('check') or None
        if check and (not check.startswith('/') or any(c.isspace() for c in check)): raise config.ConfigError(f'{source} [backend]: "check" is a path at the backend that reports whether it accepts the key, such as /auth')
        return {'name': name, 'address': got['address'].rstrip('/'), 'header': header, 'check': check, 'host': u.hostname, 'port': port or (443 if u.scheme == 'https' else 80), 'source': source}
    raise config.ConfigError(f'there is no backend named "{name}": no file {backend_files(name)[0]}')

def export(credentials=None):
    """What telemetry is exported to, from [export] in telemetry.conf: a backend with `through`,
    `key` and `host_name` (whether host.name is added to each exported request; yes unless the
    file says `host_name = no`) added, or None when none is set. config.ConfigError when it cannot be parsed, or
    when the backend takes a key and this service was given none."""
    source = paths.etc(SETTINGS + '.conf')
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
    except FileNotFoundError: return None
    except OSError as e: raise config.ConfigError(f'{source}: cannot be read ({e.strerror})')
    for s in sections:
        if s != 'export': raise config.ConfigError(f'{source}: [{s}] is not a section here; it has [export]')
    got = config.check(sections.get('export', {}), {'backend': 'optional', 'through': 'optional', 'host_name': 'optional'}, source, 'export')
    if not got.get('backend'): return None
    named = got.get('host_name') or 'yes'
    if named not in ('yes', 'no'): raise config.ConfigError(f'{source} [export]: "host_name" is yes or no: whether host.name is added to what is exported')
    to = backend(got['backend'])
    through = got.get('through') or None
    if through and not THROUGH.match(through): raise config.ConfigError(f'{source} [export]: "through" is the egress proxy\'s address for this service, such as 127.0.1.2:9401')
    key = None
    if to['header']:
        folder = credentials or os.environ.get('CREDENTIALS_DIRECTORY') or ''
        try:
            with open(os.path.join(folder, CREDENTIAL)) as f: key = f.read().strip()
        except OSError: key = ''
        if not key or not key.isascii() or not key.isprintable():
            raise config.ConfigError(f'the backend "{to["name"]}" takes a key, and this service holds none it can send. Set it again:  sudo nobby telemetry export {to["name"]}')
    return {**to, 'through': through, 'key': key, 'host_name': named == 'yes'}

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None          # the key goes to the backend's address and no other

class Sender:
    """Forwards each request to one backend, in the order it came, from a queue with a limit."""
    def __init__(self, to, most=QUEUE, most_bytes=QUEUE_BYTES, wait=SEND, again=AGAIN):
        self.to, self.most, self.most_bytes, self.wait, self.again = to, most, most_bytes, wait, again
        via = {'http': f'http://{to["through"]}', 'https': f'http://{to["through"]}'} if to.get('through') else {}
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler(via), _NoRedirect)   # {}: proxy variables in the environment are ignored
        self.items, self.size, self.cv, self.pause = collections.deque(), 0, threading.Condition(), threading.Event()
        self.sent, self.dropped, self.refused, self.failing, self.ended, self.began = 0, 0, {}, None, False, None
        threading.Thread(target=self._work, daemon=True).start()

    def put(self, path, kind, packed, body):
        """Never waits. When the queue is full the oldest request is dropped."""
        with self.cv:
            self.items.append((path, kind, packed, body)); self.size += len(body)
            while len(self.items) > self.most or (self.size > self.most_bytes and len(self.items) > 1):
                old = self.items.popleft(); self.size -= len(old[3]); self.dropped += 1
            self.cv.notify()

    def _post(self, item):
        """('sent' | 'refused' | 'later', the backend's status or None). Never raises."""
        path, kind, packed, body = item
        headers = {'Content-Type': kind}
        if packed and packed != 'identity': headers['Content-Encoding'] = packed
        if self.to.get('key'): headers[self.to['header']] = self.to['key']
        try:
            request = urllib.request.Request(self.to['address'] + path, data=body, headers=headers, method='POST')
            with self.opener.open(request, timeout=self.wait) as r: r.read(1024); return 'sent', r.status
        except urllib.error.HTTPError as e:
            status = e.code; e.close()
            return ('later' if status in (408, 429) or status >= 500 else 'refused'), status
        except Exception: return 'later', None

    def _work(self):
        tries = 0
        while True:
            with self.cv:
                while not self.items and not self.ended: self.cv.wait()
                if self.ended: return
                item = self.items[0]
                if tries == 0: self.began = time.monotonic()        # when the oldest request was first tried
            how, status = self._post(item)
            with self.cv:
                if how == 'later': self.failing = f'status {status}' if status else 'no answer'
                else:
                    self.failing = None
                    if self.items and self.items[0] is item: self.items.popleft(); self.size -= len(item[3])
                    elif how == 'sent': self.dropped -= 1          # it was dropped as the oldest while it was being sent, and it arrived
                    if how == 'sent': self.sent += 1
                    else: self.refused[status] = self.refused.get(status, 0) + 1
            if how == 'later':
                self.pause.wait(self.again[min(tries, len(self.again) - 1)]); tries += 1
                if self.ended: return
            else: tries = 0

    def said(self):
        """What was not exported since the last call -> {dropped, refused, failing, waiting}."""
        with self.cv:
            # One send tries each address the backend's name resolves to, so it can take minutes to
            # return. A request that has waited twice the timeout of one send is reported as waiting.
            slow = self.items and self.began is not None and time.monotonic() - self.began > 2 * self.wait
            got = {'dropped': max(0, self.dropped), 'refused': self.refused, 'failing': self.failing or ('no answer yet' if slow else None), 'waiting': len(self.items)}
            self.dropped, self.refused = 0, {}
        return got

    def close(self):
        with self.cv: self.ended = True; self.cv.notify()
        self.pause.set()

EMPTY = b'{"resourceSpans":[]}'        # the test request for a backend with no `check` path: OTLP with no span in it

def check(to, tries=6, gap=1.5, wait=10):
    """One test request to the backend, sent as every exported request is -> ('sent' | 'refused' | 'later', status).
    At its `check` path when it has one, and otherwise with a request that holds no span."""
    s = Sender(to, wait=wait)
    def ask():
        if not to.get('check'): return s._post(('/v1/traces', 'application/json', '', EMPTY))
        try:
            request = urllib.request.Request(to['address'] + to['check'], headers={to['header']: to['key']} if to.get('key') else {}, method='GET')
            with s.opener.open(request, timeout=s.wait) as r: r.read(1024); return 'sent', r.status
        except urllib.error.HTTPError as e:
            status = e.code; e.close()
            return ('later' if status in (408, 429) or status >= 500 else 'refused'), status
        except Exception: return 'later', None
    try:
        for attempt in range(tries):                            # the egress proxy re-reads its lists every few seconds
            how, status = ask()
            if how != 'later' or status: return how, status
            if attempt + 1 < tries: time.sleep(gap)
        return how, status
    finally: s.close()

def checked(to, how, status):
    """The journal entry for the result of check()."""
    said = {'sent': f'accepted it (status {status})', 'refused': f'refused it, with status {status}'}.get(how, f'did not respond ({"status " + str(status) if status else "no response"})')
    return {'MESSAGE': f'the test request sent to {to["name"]} at start: the backend {said}', 'PRIORITY': '6' if how == 'sent' else '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry',
            'NOBBY_TELEMETRY': 'export-check', 'NOBBY_BACKEND': to['name'], 'NOBBY_EXPORT_CHECK': how, 'NOBBY_EXPORT_STATUS': str(status) if status else ''}

class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128
    held, most = 0, CONNECTIONS

    def process_request(self, request, client_address):
        # Each listener counts its own connections: self.held of at most self.most.
        with self.proxy.lock:
            full = self.held >= self.most
            if not full: self.held += 1
        if full: self.shutdown_request(request); return          # one more than it holds is dropped at once
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally:
            with self.proxy.lock: self.held -= 1

    def handle_error(self, request, client_address): pass       # a client that disconnects is not this service's error

class _Local(_Server):
    """The server on the Unix domain socket SOCKET. A connection is accepted when the peer's UID,
    from SO_PEERCRED, is in the proxy's `trusted`, or when the peer's systemd unit, from the proxy's
    `peer`, is in its `admitted`. Any other connection is closed before a request is read and
    counted in the proxy's `unadmitted`; so is one whose peer's unit cannot be determined."""
    address_family = socket.AF_UNIX
    allow_reuse_address = False

    def verify_request(self, request, client_address):
        try: uid = struct.unpack('3i', request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))[1]
        except (OSError, struct.error): uid = None
        if uid is not None and uid in self.proxy.trusted: return True
        try: unit = self.proxy.peer(request).unit
        except Exception: unit = None                           # peer.Unknown, or any failure of the lookup
        if unit is not None and unit in self.proxy.admitted: return True
        with self.proxy.lock: self.proxy.unadmitted += 1
        return False

def _handler(proxy, harness=False):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = proxy.wait
        def log_message(self, *a): pass

        def setup(self):
            # The sender's unit, once for the connection and before a request is read. Not on SOCKET.
            super().setup()
            self.sender = self.unknown = None
            if harness: return
            try: self.sender = proxy.peer(self.connection)
            except peers.Unknown as e: self.unknown = str(e)
            except Exception as e: self.unknown = type(e).__name__

        def answer(self, status, kind='application/json', body=b'{}', close=False):
            self.send_response(status); self.send_header('Content-Type', kind); self.send_header('Content-Length', str(len(body)))
            if close: self.send_header('Connection', 'close'); self.close_connection = True
            self.end_headers(); self.wfile.write(body); self.wfile.flush()

        def refuse(self, status, why):
            self.answer(status, 'application/json', json.dumps({'message': why}).encode(), close=True)

        def unchecked(self):
            """A check of the request raised an error this code does not expect. Nothing of the request is
            stored or forwarded: a check that fails admits nothing. Counted as the other rejections are."""
            proxy.reject_key(self.sender if self.sender is not None else peers.Peer('', None, None, '', ''), UNCHECKED)
            return self.refuse(503, 'the telemetry proxy could not check this request, and stores nothing of it')

        def do_POST(self):
            signal = SIGNALS.get(self.path.split('?', 1)[0])
            if not signal: return self.refuse(404, 'this endpoint accepts /v1/traces, /v1/logs and /v1/metrics')
            if self.unknown is not None:
                proxy.unidentified(self.unknown)
                return self.refuse(503, 'the telemetry proxy could not determine the unit of the sender of this request')
            # The length is given once: a Transfer-Encoding header, with any value or none, and two different
            # Content-Length values are refused. headers.get() returns the first header of a name only.
            lengths = {v.strip() for v in self.headers.get_all('Content-Length') or []}
            length = lengths.pop() if len(lengths) == 1 else ''
            if 'Transfer-Encoding' in self.headers or not (length.isascii() and length.isdigit()): return self.refuse(411, 'a request needs one Content-Length and no Transfer-Encoding')
            # SOCKET has its own limit of one request and its own bytes held at one time (HARNESS_MOST, HARNESS_HELD).
            most, budget = (proxy.harness_most, proxy.harness_budget) if harness else (proxy.most, proxy.budget)
            if int(length) > most: return self.refuse(413, f'a request is at most {most} bytes')
            kind = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            packed = (self.headers.get('Content-Encoding') or '').strip().lower()
            if kind not in ('application/json', 'application/x-protobuf') or packed not in ('', 'identity', 'gzip'):
                return self.refuse(415, 'OTLP as JSON or protobuf, uncompressed or gzip')
            # The bytes are taken before the body is read. A gzip body is counted as the most it can be after
            # decompression. A request that cannot have them within proxy.wait seconds is answered 503, which
            # an OTLP sender sends again.
            held = most if packed == 'gzip' else int(length)
            if not budget.take(held, proxy.wait):
                proxy.was_busy()
                return self.refuse(503, f'the telemetry proxy holds {budget.most} bytes of requests at one time and has them now; send the request again')
            try:
                # The body has arrived proxy.wait seconds from here, however it is sent. The time starts once the
                # bytes are taken: a request that waited for them has as long to send its body as one that did not.
                body = self.body(int(length), time.monotonic() + proxy.wait)
                if body is None: self.close_connection = True; return     # not whole by then: the bytes are given back and the connection is closed
                return self.received(signal, body, kind, packed)
            finally: budget.give(held)

        def body(self, length, until):
            """The `length` bytes of the body, or None when they have not all arrived by `until` or the
            sender closes first. The timeout of the connection is a limit for one read, so a sender of
            one byte at a time could otherwise hold its bytes of the budget for as long as it liked."""
            got = bytearray()
            try:
                while len(got) < length:
                    left = until - time.monotonic()
                    if left <= 0: return None
                    self.connection.settimeout(left)
                    more = self.rfile.read1(min(65536, length - len(got)))
                    if not more: return None
                    got += more
            except OSError: return None
            finally:
                try: self.connection.settimeout(proxy.wait)
                except OSError: pass
            return bytes(got)

        def received(self, signal, body, kind, packed):
            """The request, once its body is read."""
            sent = body                                         # what is forwarded: the body as received, unless attributes are added below
            json_, traces = kind == 'application/json', signal == 'traces'
            if harness and not (json_ and traces): return self.refuse(415, 'this socket accepts traces as JSON')
            # Every request is read for the two attributes that are checked: as JSON, or by
            # otlp_protobuf, which reads attribute keys and builds no message.
            doc = None
            try:
                if packed == 'gzip': body = _unpack(body, proxy.harness_most if harness else proxy.most)     # the limit of the listener it arrived on
                if json_:
                    doc = json.loads(body, object_pairs_hook=_object)
                    if not isinstance(doc, dict): raise ValueError
                    source, stated = marked(doc), None if harness else names(doc)
                else:
                    found = otlp_protobuf.attributes(body, signal, otlp_protobuf.KEYS + PROTOBUF_KEYS)
                    source = any(k == otlp_protobuf.SOURCE for k, v in found)
                    stated = sorted(v or '' for k, v in found if k == otlp_protobuf.AGENT)
            except OverflowError: return self.refuse(413, f'a request is at most {proxy.most} bytes after decompression')
            except NotOneMember: return self.refuse(400, 'the gzip body is not one complete gzip member: it ends early, or has bytes after its end')
            except NotOtlpJson as e: return self.refuse(400, str(e))
            except (ValueError, RecursionError, zlib.error): return self.refuse(400, 'the body cannot be parsed as OTLP in ' + ('JSON' if json_ else 'protobuf'))
            if harness and not from_harness(doc): return self.refuse(400, f'a span sent here must have {SOURCE} = {HARNESS}')
            # Each span of an OTLP/JSON request is one journal entry. A request with more than proxy.spans spans is
            # rejected whole, in either encoding, before any entry is made.
            if traces:
                try: many = count_spans(doc) if json_ else otlp_protobuf.count_spans(body)
                except Exception: return self.unchecked()
                if many > proxy.spans:
                    proxy.reject_key(self.sender, TOO_MANY)
                    return self.refuse(413, f'a traces request has at most {proxy.spans} spans, and this one has {many}; send them in several requests')
            # systemd starts the OnFailure= unit a second time for one invocation when a unit is stopped
            # while it waits in auto-restart. A request whose spans were all received here before is
            # answered 200, and is neither written to the journal nor forwarded.
            if harness and proxy.repeated(span_ids(doc)): return self.answer(200)
            unit = named = ''
            added_values = None                                 # what this process has for the sender's unit, when it is an agent's
            rewritten, changed = False, None                    # an OTLP/JSON document that was added to; an OTLP/protobuf body that was
            def forwarded():
                """The body to forward: as received, or with what was added. host.name is added here,
                after the journal entries are made, since it is in the forwarded request only."""
                out, again = changed, rewritten
                try:
                    if json_:
                        if proxy.hostname and span_context.add_json(doc, {'host.name': proxy.hostname}): again = True
                        if again: out = json.dumps(doc, separators=(',', ':')).encode('ascii')
                    elif proxy.hostname:
                        base = body if out is None else out
                        more = otlp_protobuf.add(base, [('host.name', proxy.hostname)])
                        if more is not None: out = more
                except Exception: pass
                if out is None or out == body: return sent
                return gzip.compress(out, 6) if packed == 'gzip' else out
            if not harness:
                if source:
                    proxy.refuse_source()
                    return self.refuse(400, f'{SOURCE} is an attribute only the harness sends, and not on this port')
                other = not_allowed(self.sender, stated, proxy.units)
                if other is not None:
                    proxy.reject(self.sender, other)
                    return self.refuse(400, f'gen_ai.agent.name must be "{self.sender.agent}" or absent: the request came from the unit {self.sender.unit}' if self.sender.agent is not None
                                       else 'gen_ai.agent.name is the name of an installed agent, and the request did not come from that agent\'s unit')
                # A run span has the invocation ID of its unit's start as its trace ID and the first 16 digits of
                # it as its span ID (run_span.py), and only the harness sends one, on its own socket. A span of
                # that form on this port is rejected, whoever sent it and whichever unit's run it names: stored,
                # it would precede that run span, and a backend would get two spans with one ID in one trace.
                if traces:
                    try: claimed = has_run_span(doc) if json_ else otlp_protobuf.has_run_span(body)
                    except Exception: return self.unchecked()
                    if claimed:
                        proxy.reject_key(self.sender, RUN_SPAN)
                        return self.refuse(400, 'a span has a span ID that is the first 16 digits of its trace ID, which are the IDs of a run span, and only the harness sends a run span')
                if self.sender.agent is not None:
                    unit, named = self.sender.unit, self.sender.agent
                    # A key only the harness states (docs/design/span-context.md): with another value than
                    # the one this process has for the sender's unit, the request is rejected.
                    try:
                        values, unknown = proxy.context.of(self.sender)
                        added_values = values
                        theirs = states(doc, span_context.KEYS) if json_ else [(k.decode('ascii'), v) for k, v in found if k in PROTOBUF_KEYS]
                        key = span_context.differs(values, unknown, theirs)
                    except Exception: return self.unchecked()
                    if key is not None:
                        proxy.reject_key(self.sender, key)
                        return self.refuse(400, f'{key} is an attribute the harness sets for the unit {self.sender.unit}, and the request states another value')
                    # The values are added to each resource of an OTLP/JSON request. The journal entries
                    # are made from the document so changed, and it is what is forwarded. A failure
                    # here leaves the request as received.
                    if json_:
                        try: added = span_context.add_json(doc, values)
                        except Exception: added = 0
                        if added is None: proxy.not_added()
                        elif added: rewritten = True              # written again as JSON by forwarded(), below
                    else:                                       # OTLP/protobuf: the same values, appended to the bytes of each Resource
                        try:
                            changed = otlp_protobuf.add(body, list(values.items()))
                            if changed is None: proxy.not_added()
                        except Exception: changed = None
            path = self.path.split('?', 1)[0]
            if not (json_ and traces):                          # checked, and not stored
                proxy.count(signal, 'json' if json_ else 'protobuf')
                try: self.answer(200, kind, b'{}' if json_ else b'')
                except OSError: self.close_connection = True
                return proxy.send(path, kind, packed, forwarded())
            found = each_entry(doc, HARNESS if harness else '', unit, named, added_values)        # made as they are written, below
            # The response is written before the journal entries. A client that has already closed the
            # connection makes that write raise EPIPE; its request was received whole, so the entries
            # are written regardless.
            try: self.answer(200)
            except OSError: self.close_connection = True
            try: proxy.keep(found)
            except Exception: pass                              # an entry that cannot be made ends the entries of this request; what was written stays
            proxy.send(path, kind, packed, forwarded())

        def do_GET(self): self.refuse(405, 'this endpoint accepts POST')
        do_PUT = do_DELETE = do_HEAD = do_PATCH = do_GET
    return Handler

class Proxy:
    """The listener. `write` takes one entry's fields and returns whether it was stored."""
    def __init__(self, write, address=(HOST, PORT), most=MOST, connections=CONNECTIONS, wait=WAIT, sender=None, trusted=TRUSTED, peer=None, units=None, admitted=ADMITTED, context=None, hostname=None):
        self.write, self.most, self.connections, self.wait, self.sender, self.trusted = write, most, connections, wait, sender, tuple(trusted)
        self.admitted, self.unadmitted = tuple(admitted), 0     # the units accepted on SOCKET; connections closed there since the last entry
        self.peer, self.units = peer or peers.of, tuple(UNIT_DIRS if units is None else units)   # a connection -> peer.Peer, or peer.Unknown; where an installed agent's unit file is
        self.rejected, self.more = {}, 0                        # (unit, name) -> [requests rejected for the name, the sender's agent]; and those of further pairs
        self.context = context or span_context.Context()        # the attributes the harness has for a sender's unit
        self.hostname = hostname or None                        # host.name for each resource of a forwarded request that states none; None: not added
        self.unchanged = 0                                      # requests with too many resources for the attributes to be added
        self.keyed, self.more_keyed = {}, 0                     # (unit, key) -> requests rejected for stating that key with another value; and those of further pairs
        self.unknown, self.why = 0, ''                          # requests refused because the sender's unit was not determined, and the first reason
        self.lock = threading.Lock()
        self.spans, self.budget, self.busy = SPANS, Budget(max(HELD, self.most)), 0     # the spans of one request; the bytes held at once on the port; requests answered 503 for them
        self.harness_most, self.harness_budget = HARNESS_MOST, Budget(HARNESS_HELD)      # the bytes of one request on SOCKET, and those held at once there
        self.kept, self.lost, self.unread = 0, 0, {}            # stored since it started; the other two since the last line
        self.refused, self.local = 0, None                      # requests refused for carrying SOURCE; the listener on SOCKET
        self.seen = collections.OrderedDict()                   # the last REMEMBERED (trace id, span id) pairs received on SOCKET
        self.server = _Server(address, _handler(self), bind_and_activate=False)
        self.server.proxy, self.server.most = self, self.connections
        try: self.server.server_bind(); self.server.server_activate()
        except BaseException: self.server.server_close(); raise
        self.address = self.server.server_address

    def keep(self, found):
        """Writes each entry. One journald rejects is written again without the span as JSON."""
        for e in found:
            ok = self.write(e)
            if not ok and 'NOBBY_SPAN_JSON' in e:
                e = {k: v for k, v in e.items() if k != 'NOBBY_SPAN_JSON'}
                e['NOBBY_TRUNCATED'] = ' '.join(sorted(set(e.get('NOBBY_TRUNCATED', '').split()) | {'json'}))
                ok = self.write(e)
            with self.lock:
                if ok: self.kept += 1
                else: self.lost += 1

    def listen(self, path):
        """Also listen on a Unix domain socket at path, for spans sent by the harness. Raises OSError."""
        try: os.unlink(path)                                    # a stale socket file from a process that was killed
        except FileNotFoundError: pass
        local = _Local(path, _handler(self, harness=True), bind_and_activate=False)
        local.proxy, local.most = self, HARNESS_CONNECTIONS
        try: local.server_bind(); os.chmod(path, SOCKET_MODE); local.server_activate()
        except BaseException: local.server_close(); raise
        self.local, self.path = local, path

    def count(self, signal, form):
        with self.lock: self.unread[(signal, form)] = self.unread.get((signal, form), 0) + 1

    def repeated(self, ids):
        """Whether every one of these (trace id, span id) pairs was received on SOCKET before. They are remembered."""
        with self.lock:
            known = bool(ids) and all(i in self.seen for i in ids)
            for i in ids: self.seen[i] = True; self.seen.move_to_end(i)
            while len(self.seen) > REMEMBERED: self.seen.popitem(last=False)
        return known

    def refuse_source(self):
        with self.lock: self.refused += 1

    def reject(self, sender, name):
        """Counts one request rejected for the agent name it states."""
        key = (sender.unit or '', name[:SHOWN])
        with self.lock:
            if key in self.rejected: self.rejected[key][0] += 1
            elif len(self.rejected) < PAIRS: self.rejected[key] = [1, sender.agent]
            else: self.more += 1

    def reject_key(self, sender, key):
        """Counts one request rejected for stating a key of span_context.KEYS with another value."""
        pair = (sender.unit or '', key)
        with self.lock:
            if pair in self.keyed: self.keyed[pair] += 1
            elif len(self.keyed) < PAIRS: self.keyed[pair] = 1
            else: self.more_keyed += 1

    def not_added(self):
        """Counts one request with more resources than span_context.RESOURCES: stored and forwarded as received."""
        with self.lock: self.unchanged += 1

    def unidentified(self, why):
        with self.lock:
            self.unknown += 1
            self.why = self.why or why

    def tell_rejected(self):
        """One entry for each (unit, name) pair of the requests rejected for their agent name since the
        last call, one for the count of those of further pairs, and one for the requests refused
        because the sender's unit was not determined -> the entries written."""
        with self.lock:
            rejected, more, unknown, why = self.rejected, self.more, self.unknown, self.why
            self.rejected, self.more, self.unknown, self.why = {}, 0, 0, ''
            keyed, more_keyed, self.keyed, self.more_keyed = self.keyed, self.more_keyed, {}, 0
            unchanged, self.unchanged = self.unchanged, 0
        out = []
        if unchanged:
            out.append({'MESSAGE': f'requests stored and forwarded with no attribute of the harness added: {unchanged}. Each had more than {span_context.RESOURCES} resources',
                        'PRIORITY': '5', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'not-added', 'NOBBY_NOT_ADDED_COUNT': str(unchanged)})
        for (unit, key), n in sorted(keyed.items()):
            said = (f'requests rejected for a span with the IDs of a run span, which only the harness sends: {n} from {unit or "a sender in no unit"}' if key == RUN_SPAN else
                    f'requests rejected for more than {self.spans} spans: {n} from {unit or "a sender in no unit"}' if key == TOO_MANY else
                    f'requests rejected because a check of them failed with an error in the telemetry proxy: {n} from {unit or "a sender in no unit"}' if key == UNCHECKED else
                    f'requests rejected for an attribute only the harness states: {n} from {unit} with another value of {key} than the harness has for that unit')
            out.append({'MESSAGE': said,
                        'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'rejected',
                        'NOBBY_REJECTED_UNIT': unit, 'NOBBY_REJECTED_KEY': key, 'NOBBY_REJECTED_COUNT': str(n)})
        if more_keyed:
            out.append({'MESSAGE': f'requests rejected for an attribute only the harness states: {more_keyed} more, from other units or for other keys than the {PAIRS} pairs reported',
                        'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': str(more_keyed)})
        for (unit, name), (n, agent) in sorted(rejected.items()):
            said = f'the agent of that unit is "{agent}"' if agent is not None else 'that is an installed agent, and the sender is not in its unit'
            out.append({'MESSAGE': f'requests rejected for the agent name they state: {n} from {unit or "a sender in no unit"} with gen_ai.agent.name "{name}"; {said}',
                        'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'rejected',
                        'NOBBY_REJECTED_UNIT': unit, 'NOBBY_REJECTED_NAME': name, 'NOBBY_REJECTED_COUNT': str(n)})
        if more:
            out.append({'MESSAGE': f'requests rejected for the agent name they state: {more} more, from other units or with other names than the {PAIRS} pairs reported',
                        'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'rejected', 'NOBBY_REJECTED_COUNT': str(more)})
        if unknown:
            out.append({'MESSAGE': f'requests refused because the unit of their sender could not be determined: {unknown}. The first: {why}',
                        'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'unidentified', 'NOBBY_UNIDENTIFIED_COUNT': str(unknown)})
        for e in out: self.write(e)
        return out

    def was_busy(self):
        """Counts one request answered 503 because its bytes did not fit in self.budget within self.wait seconds."""
        with self.lock: self.busy += 1

    def tell(self):
        """One entry for what was not stored since the last one. None when everything was."""
        with self.lock: unread, lost, refused, busy = self.unread, self.lost, self.refused, self.busy; self.unread, self.lost, self.refused, self.busy = {}, 0, 0, 0
        if not unread and not lost and not refused and not busy: return None
        parts = [f'{n} of {signal} as {form}' for (signal, form), n in sorted(unread.items())]
        parts += ([f'{lost} spans journald rejected'] if lost else []) + ([f'{refused} requests refused on the port for carrying {SOURCE}'] if refused else [])
        parts += [f'{busy} requests answered 503 because the bytes of requests held at one time were in use'] if busy else []
        e = {'MESSAGE': 'not stored: ' + ', '.join(parts),
             'PRIORITY': '5', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'not-stored', 'NOBBY_NOT_STORED_SPANS': str(lost) if lost else '',
             'NOBBY_NOT_STORED_REFUSED': str(refused) if refused else '', 'NOBBY_NOT_STORED_BUSY': str(busy) if busy else ''}
        for (signal, form), n in unread.items(): e[f'NOBBY_NOT_STORED_{signal}_{form}'.upper()] = str(n)
        self.write(e)
        return e

    def tell_unadmitted(self):
        """One entry for the connections closed on SOCKET since the last one, because the peer was
        neither a trusted UID nor an admitted unit. None when there was none."""
        with self.lock: n, self.unadmitted = self.unadmitted, 0
        if not n: return None
        e = {'MESSAGE': f'connections closed on {self.path if self.local else SOCKET}: {n}. The peer was not UID {", ".join(str(u) for u in self.trusted) or "(none)"} and not in the unit {" or ".join(self.admitted) or "(none)"}',
             'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'not-admitted', 'NOBBY_NOT_ADMITTED_COUNT': str(n)}
        self.write(e)
        return e

    def send(self, path, kind, packed, body):
        if self.sender: self.sender.put(path, kind, packed, body)

    def tell_sent(self):
        """One entry for what was not exported since the last one. None when there is nothing to say."""
        if not self.sender: return None
        s = self.sender.said(); name = self.sender.to['name']
        parts = ([f'{s["dropped"]} requests were dropped, the oldest first: the queue was full'] if s['dropped'] else []) \
              + [f'{n} requests were refused with status {status}' for status, n in sorted(s['refused'].items())] \
              + ([f'the backend is not accepting requests ({s["failing"]}); queued: {s["waiting"]}'] if s['failing'] else [])
        if not parts: return None
        e = {'MESSAGE': f'not exported to {name}: ' + '; '.join(parts), 'PRIORITY': '4', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'not-exported',
             'NOBBY_BACKEND': name, 'NOBBY_NOT_EXPORTED_DROPPED': str(s['dropped']) if s['dropped'] else '', 'NOBBY_NOT_EXPORTED_REFUSED': str(sum(s['refused'].values())) if s['refused'] else '',
             'NOBBY_NOT_EXPORTED_WAITING': str(s['waiting']) if s['failing'] else ''}
        self.write(e)
        return e

    def serve(self):
        if self.local: threading.Thread(target=self.local.serve_forever, kwargs={'poll_interval': 0.5}, daemon=True).start()
        self.server.serve_forever(poll_interval=0.5)

    def close(self):
        self.server.shutdown(); self.server.server_close()
        if self.local:
            self.local.shutdown(); self.local.server_close()
            try: os.unlink(self.path)
            except OSError: pass

def run(address=(HOST, PORT), journal=None, path=SOCKET):
    """The service. Status TAKEN when the port is in use, UNIDENTIFIED when the unit of a connection's
    sender cannot be determined. The unit restarts it after neither."""
    journal = journal or Journal()
    to = problem = None
    try: to = export()
    except config.ConfigError as e: problem = str(e)
    host = None
    if to and to.get('host_name'):
        try: host = socket.gethostname()[:255] or None
        except OSError: host = None
    try: proxy = Proxy(journal.write, address, sender=Sender(to) if to else None, hostname=host)
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            print(f'telemetry-proxy: {address[0]}:{address[1]} is in use by another program. That program keeps receiving what agents send, and this service does not start.', file=sys.stderr)
            return TAKEN
        print(f'telemetry-proxy: cannot listen on {address[0]}:{address[1]} ({e.strerror})', file=sys.stderr); return 1
    why = identifies()
    if why is not None:
        said = f'the unit of a connection\'s sender cannot be determined ({why}), so no request could be accepted, and this service does not start'
        journal.write({'MESSAGE': said, 'PRIORITY': '3', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'unidentified'})
        print(f'telemetry-proxy: {said}', file=sys.stderr)
        proxy.server.server_close()
        if proxy.sender: proxy.sender.close()
        return UNIDENTIFIED
    try: proxy.listen(path); own = f'the harness\'s own spans are accepted at {path}'
    except OSError as e:
        own = f'the harness\'s own spans are not accepted: no socket at {path} ({e.strerror})'
        print(f'telemetry-proxy: {own}', file=sys.stderr)
    on = (f'every request is exported to {to["name"]}, at {to["host"]}' + (f', through the egress proxy at {to["through"]}' if to['through'] else '')
          + (', with host.name added' if host else ', without host.name')) if to else 'nothing is exported'
    line = f'the telemetry proxy, on {proxy.address[0]}:{proxy.address[1]}: each span is stored in the journal, {own}, and {on}'
    if not journal.write({'MESSAGE': line, 'PRIORITY': '6', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'started', 'NOBBY_BACKEND': to['name'] if to else ''}):
        print(f'telemetry-proxy: journald does not accept entries at {journal.path}; spans are acknowledged and not stored', file=sys.stderr)
    if problem:
        journal.write({'MESSAGE': f'nothing is exported, because the settings for it cannot be parsed: {problem}', 'PRIORITY': '3', 'SYSLOG_IDENTIFIER': 'nobby-telemetry', 'NOBBY_TELEMETRY': 'settings'})
        print(f'telemetry-proxy: {problem}', file=sys.stderr)
    threading.Thread(target=proxy.serve, daemon=True).start()
    # nobby telemetry export waits for this entry and prints its result: the request is sent from this
    # unit, with the key systemd loaded into it, which is the only unit the egress proxy serves at this address.
    if to: threading.Thread(target=lambda: journal.write(checked(to, *check(to))), daemon=True).start()
    # systemd stops the unit with SIGTERM, also when nobby telemetry export restarts it. What was counted
    # since the last entries is written before the process ends.
    try: signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    except ValueError: pass                                     # not the main thread
    try:
        while True: time.sleep(TELL); proxy.tell(); proxy.tell_rejected(); proxy.tell_unadmitted(); proxy.tell_sent()
    finally: proxy.tell(); proxy.tell_rejected(); proxy.tell_unadmitted(); proxy.tell_sent()

if __name__ == '__main__': sys.exit(run())
