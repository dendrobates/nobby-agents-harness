# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The attributes of an OTLP/protobuf export request that the telemetry proxy checks
(docs/design/agent-identity.md, decision 10).

attributes(body, signal) reads the body of a traces, logs or metrics export request and returns
the distinct attributes whose key is in KEYS, each as (key, value): the value when it is a
string, None when it is of any other type. The telemetry proxy compares gen_ai.agent.name with the unit of
the sender and refuses nobby.source. attributes() takes other keys in place of KEYS: the telemetry
proxy adds those of span_context.KEYS (docs/design/span-context.md). Nothing else is read, no message is built, and there is no
encoder: the request is forwarded as received.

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
