# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The attributes of an OTLP/protobuf export request that the telemetry proxy checks
(docs/design/agent-identity.md, decision 10).

attributes(body, signal) reads the body of a traces, logs or metrics export request and returns
the distinct attributes whose key is in KEYS, each as (key, value): the value when it is a
string, None when it is of any other type. The telemetry proxy compares gen_ai.agent.name with the unit of
the sender and refuses nobby.source. attributes() takes other keys in place of KEYS: the telemetry
proxy adds those of span_context.KEYS (docs/design/span-context.md). Nothing else is read and no
message is built.

add(body, pairs) returns the request with resource attributes appended to every Resource (the
comment above it). There is no general encoder.

What is read. TREES holds, for each signal, the field numbers from the export request to every
field of type KeyValue: on a resource, a scope, a span, a span event, a span link, a log record,
a metric, a metric's data points and their exemplars. They are those of opentelemetry-proto
1.39.1 and 1.44.0; tests/test_otlp_protobuf.py compares TREES with the descriptors of
python3-opentelemetry-proto when it is installed. A field that is not in TREES is skipped by its
length, as the encoding defines for a field a reader does not know. An AnyValue is not entered:
a key inside a kvlist value is not an attribute's key.

A key is compared without surrounding whitespace and without case. For an attribute whose key
is in KEYS, the KeyValue must have one key and at most one value, and the value at most one
length-delimited field: a parser that keeps the last of several would otherwise read another
string than this one.
Such a body, and one that is truncated or uses a wire type other than 0, 1, 2 and 5, raises
Malformed, and the telemetry proxy answers 400.

Cost. One pass over the body, with a stack as deep as the schema, at most 7. A 4 MiB request in
the most expensive forms found, such as 2.1 million empty spans or one span with 419,000
attributes, was read in 0.3 s or less with no memory beyond the body. python3-protobuf of Ubuntu
26.04 and 26.10, which builds each message as an object, took 1.46 GB and 4.9 s for the first of
those (docs/trials/agent-identity.md).

Python standard library only.
"""
AGENT, SOURCE = b'gen_ai.agent.name', b'nobby.source'
KEYS = (AGENT, SOURCE)

class Malformed(ValueError):
    """The body is not an OTLP/protobuf request this module can read."""

A = True                                # a field that holds one KeyValue
_RESOURCE, _SCOPE, _EXEMPLAR = {1: A}, {3: A}, {7: A}
_NUMBER = {7: A, 5: _EXEMPLAR}          # NumberDataPoint, of Gauge and Sum
TREES = {
    'traces': {1: {1: _RESOURCE, 2: {1: _SCOPE, 2: {9: A, 11: {3: A}, 13: {4: A}}}}},     # Span: attributes, events, links
    'logs': {1: {1: _RESOURCE, 2: {1: _SCOPE, 2: {6: A}}}},                               # LogRecord: attributes
    'metrics': {1: {1: _RESOURCE, 2: {1: _SCOPE, 2: {                                     # Metric:
        12: A, 5: {1: _NUMBER}, 7: {1: _NUMBER},                                          #   metadata, gauge, sum
        9: {1: {9: A, 8: _EXEMPLAR}}, 10: {1: {1: A, 11: _EXEMPLAR}}, 11: {1: {7: A}}}}}},  #   histogram, exponential_histogram, summary
}

def _varint(data, at):
    """The varint that starts at `at` -> (value, the index after it)."""
    n = shift = 0
    while True:
        b = data[at]; at += 1; n |= (b & 0x7f) << shift
        if b < 0x80: return n, at
        shift += 7
        if shift > 63: raise Malformed('a varint longer than 10 bytes')

def _fields(data, at, end):
    """The length-delimited fields of the message in data[at:end] -> (tag, start, end of the value).
    A field of another wire type is skipped."""
    while at < end:
        tag = data[at]; at += 1
        if tag >= 0x80: tag, at = _varint(data, at - 1)
        wire = tag & 7
        if tag < 8: raise Malformed('field number 0')
        if wire == 2:
            n = data[at]; at += 1
            if n >= 0x80: n, at = _varint(data, at - 1)
            if at + n > end: raise Malformed('a field longer than its message')
            yield tag, at, at + n
            at += n
        elif wire == 0:
            while data[at] >= 0x80: at += 1
            at += 1
        elif wire == 1: at += 8
        elif wire == 5: at += 4
        else: raise Malformed(f'wire type {wire}')
    if at != end: raise Malformed('a field longer than its message')

def _string(data, at, end):
    """The AnyValue in data[at:end] -> its string, or None when it holds another type or none."""
    value, n = None, 0
    for tag, a, b in _fields(data, at, end):
        n += 1
        if tag == 10: value = data[a:b]                         # string_value
    if n > 1: raise Malformed('an attribute value with more than one length-delimited field')
    try: return None if value is None else value.decode('utf-8')
    except UnicodeDecodeError: return None

def _pair(data, at, end, found, wanted=KEYS):
    """The KeyValue in data[at:end]: added to found when its key is in wanted."""
    hit, keys, values, a, b = None, 0, 0, 0, 0
    for tag, start, stop in _fields(data, at, end):
        if tag == 10:                                           # key
            keys += 1
            key = data[start:stop].strip().lower()
            if key in wanted: hit = key
        elif tag == 18: values += 1; a, b = start, stop         # value
    if hit is None: return
    if keys != 1 or values > 1: raise Malformed('an attribute with more than one key or value')
    found.add((hit, _string(data, a, b) if values else None))

def attributes(data, signal, keys=KEYS):
    """The attributes of an export request whose key is in keys -> {(key, string or None)}.
    signal: 'traces', 'logs' or 'metrics'. keys: lower-case bytes. Malformed when the body cannot be read."""
    found, stack = set(), [(_fields(data, 0, len(data)), TREES[signal])]
    try:
        while stack:
            fields, node = stack[-1]
            for tag, a, b in fields:
                child = node.get(tag >> 3)
                if child is A: _pair(data, a, b, found, keys)
                elif child is not None and a != b: stack.append((_fields(data, a, b), child)); break
            else: stack.pop()
    except IndexError: raise Malformed('truncated') from None
    return found


# Adding resource attributes (docs/design/span-context.md, implementation step 3).
#
# In the three export requests field 1 is the repeated Resource* message (ResourceSpans,
# ResourceLogs, ResourceMetrics), its field 1 is the Resource, and the Resource's field 1 is the
# repeated KeyValue `attributes`. add() appends encoded KeyValue records to the bytes of the Resource
# and writes the lengths of the Resource and of the Resource* again. Every other byte is copied. No
# message is built, and this is no general encoder: it writes a KeyValue whose value is a string, a
# bool or a non-negative integer, and nothing else.
RESOURCES = 1024               # a request with more Resource* messages than this gets nothing added

def _number(n):
    """A non-negative integer as a varint."""
    out = bytearray()
    while True:
        b = n & 0x7f; n >>= 7
        if n: out.append(b | 0x80)
        else: out.append(b); return bytes(out)

def _delimited(number, data):
    """A length-delimited field: its tag, the length of data, data."""
    return _number(number << 3 | 2) + _number(len(data)) + data

def key_value(key, value):
    """One KeyValue: key = 1, value = 2 (AnyValue: string_value = 1, bool_value = 2, int_value = 3)."""
    if isinstance(value, bool): any_value = b'\x10' + (b'\x01' if value else b'\x00')
    elif isinstance(value, int):
        if not 0 <= value < 1 << 63: raise ValueError('an integer outside 0 to 2^63 - 1')
        any_value = b'\x18' + _number(value)
    else: any_value = _delimited(1, str(value).encode('utf-8'))
    return _delimited(1, key.encode('utf-8')) + _delimited(2, any_value)

def _whole(data, at, end):
    """Every field of the message in data[at:end] -> (tag, the index of its first byte, the start
    and the end of its value, the index after it). For a field that is not length-delimited the
    value is the bytes after the tag."""
    while at < end:
        first = at
        tag, at = _varint(data, at)
        wire = tag & 7
        if tag < 8: raise Malformed('field number 0')
        if wire == 2:
            n, at = _varint(data, at)
            if at + n > end: raise Malformed('a field longer than its message')
            yield tag, first, at, at + n, at + n
            at += n
        else:
            start = at
            if wire == 0: _, at = _varint(data, at)
            elif wire == 1: at += 8
            elif wire == 5: at += 4
            else: raise Malformed(f'wire type {wire}')
            if at > end: raise Malformed('a field longer than its message')
            yield tag, first, start, at, at

def _keys(data, at, end):
    """The keys of the KeyValue records in the Resource in data[at:end], without surrounding whitespace and case."""
    out = set()
    for tag, _, a, b, _ in _whole(data, at, end):
        if tag != 10: continue                                  # attributes = 1
        for inner, _, c, d, _ in _whole(data, a, b):
            if inner == 10: out.add(bytes(data[c:d]).strip().lower())
    return out

def add(data, pairs, most=RESOURCES):
    """The export request `data` with each of pairs appended to the attributes of every Resource
    -> bytes, or None when the request has more than `most` Resource* messages and nothing is
    added. pairs: (key, value), the value a str, a bool or a non-negative int. A key that the
    Resource states already, in any of its occurrences, is not added a second time. A Resource*
    with no Resource gets one; of several Resource fields in one Resource*, which a parser merges,
    the last gets the records. The same for traces, logs and metrics. Malformed when the body
    cannot be read."""
    if not pairs: return bytes(data)
    try:
        top = list(_whole(data, 0, len(data)))
        if sum(1 for tag, *_ in top if tag == 10) > most: return None
        encoded = [(key.strip().lower().encode('utf-8'), key_value(key, value)) for key, value in pairs]
        out, copied = [], 0
        for tag, first, a, b, after in top:
            if tag != 10: continue                              # resource_spans, resource_logs or resource_metrics = 1
            inner = [f for f in _whole(data, a, b) if f[0] == 10]                    # resource = 1
            stated = set()
            for _, _, c, d, _ in inner: stated |= _keys(data, c, d)
            more = b''.join(_delimited(1, record) for key, record in encoded if key not in stated)
            if not more: continue
            if inner:
                _, r_first, c, d, r_after = inner[-1]
                body = bytes(data[a:r_first]) + _delimited(1, bytes(data[c:d]) + more) + bytes(data[r_after:b])
            else: body = bytes(data[a:b]) + _delimited(1, more)
            out.append(bytes(data[copied:first])); out.append(_delimited(1, body)); copied = after
        out.append(bytes(data[copied:]))
        return b''.join(out)
    except IndexError: raise Malformed('truncated') from None
