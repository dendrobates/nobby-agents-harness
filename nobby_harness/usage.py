# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The usage fields of a model service's response, read while nobby-key-proxy.service relays it
(docs/design/proxy-spans.md, "Usage reader").

    reader = usage.Reader(module, content_type)     module: the service's API, nobby_harness/apis/NAME.py
    reader.feed(chunk)                              each chunk of the response body, as it is relayed
    reader.attributes() -> {span attribute: value}

Read: the token counts, the response's model, its ID and its finish reasons. No other part of
the body is kept, and the body is never held whole.

    application/json     Scan walks the JSON document as it arrives. It keeps the path of keys to
                         the value it is in, and the values at the paths the API module names
                         (USAGE_PATHS). The bytes of every other string are passed over, not stored.
    text/event-stream    Lines gives one line at a time, at most LINE bytes; a longer line is
                         passed over. Each `data:` line is parsed with json.loads and given to the
                         API module (usage_event), then discarded.
    any other type       nothing is read.

The values are found by the structure of the document, never by a search for a field's name in
the body's bytes: text an agent's prompt put into the response is inside a JSON string, and a
string's content is not parsed.

Limits: a string kept, TEXT bytes; a key, KEY bytes; a number or literal kept, SCALAR bytes;
nesting, DEPTH; values for one path with ANY, MANY; one event-stream line, LINE bytes. Past a
limit the value is not kept, or for DEPTH the scan fails. feed() and attributes() never raise. A
failed read gives the attribute nobby.usage.unread and no request fails or waits for it.

Python standard library only.
"""
import json, re

TEXT, KEY, SCALAR, DEPTH, MANY = 256, 64, 64, 32, 16
LINE = 256 * 1024
MODEL_NAME = 128               # the characters of a model's name, as nobby_harness/otel.py has it
UNREAD = 'nobby.usage.unread'
ANY = type('Any', (), {'__repr__': lambda self: 'ANY'})()      # in a path: any element of an array

_QUOTE_OR_BACKSLASH = re.compile(rb'["\\]')
_END = re.compile(rb'[,}\]\x20\t\r\n]')                         # what ends a number or a literal
_SPACE = re.compile(rb'[\x20\t\r\n]*')
_VALUE, _KEY, _COLON, _AFTER, _STRING, _SCALAR = range(6)
_STARTS = frozenset(b'-0123456789tfn')
_WS = frozenset(b' \t\r\n')

class Scan:
    """One JSON document, fed in chunks. found: {path: value} for each path of `wanted` that the
    document has with a string, number, true, false or null value; a path is a tuple of keys, with
    ANY for an array's element, and a path with ANY has the list of its values in order. failed:
    why the scan stopped, or None. done: the document is complete."""
    def __init__(self, wanted):
        self.wanted = frozenset(wanted)
        self.inside = frozenset(p[:i] for p in self.wanted for i in range(len(p)))     # the containers that hold a wanted path
        self.found, self.failed, self.done = {}, None, False
        self.stack, self.mode = [], _VALUE         # a frame: [is an object, the key it is at, members begun]
        self.buf, self.cap, self.long, self.esc, self.is_key, self.path = None, 0, False, False, False, ()

    def feed(self, data):
        if self.failed or self.done: return
        try: self._feed(data)
        except Exception as e: self.failed = type(e).__name__

    def _here(self): return tuple(f[1] if f[0] else ANY for f in self.stack)

    def _begin(self):
        """A value begins: it is counted in its array, and its path is kept."""
        if self.stack and not self.stack[-1][0]: self.stack[-1][2] += 1
        self.path = self._here()

    def _ended(self):
        """A value has ended."""
        if self.stack: self.mode = _AFTER
        else: self.done = True

    def _add(self, piece):
        if self.long: return
        if len(self.buf) + len(piece) > self.cap: self.long = True; self.buf = bytearray(); return
        self.buf += piece

    def _record(self, value):
        if ANY in self.path:
            values = self.found.setdefault(self.path, [])
            if len(values) < MANY: values.append(value)
        else: self.found[self.path] = value

    def _push(self, is_object):
        self._begin()
        if len(self.stack) >= DEPTH: raise ValueError('nested too deeply')
        self.stack.append([is_object, None, 0])
        self.mode = _KEY if is_object else _VALUE

    def _pop(self):
        self.stack.pop(); self._ended()

    def _feed(self, data):
        i, n = 0, len(data)
        while i < n and not self.done:
            mode = self.mode
            if mode == _STRING:
                if self.esc:                                        # the byte after a backslash
                    if self.buf is not None: self._add(data[i:i + 1])
                    self.esc = False; i += 1; continue
                hit = _QUOTE_OR_BACKSLASH.search(data, i)
                end = hit.start() if hit else n
                if self.buf is not None and end > i: self._add(data[i:end])
                if not hit: return
                i = end + 1
                if data[end] == 0x5c:
                    if self.buf is not None: self._add(b'\\')
                    self.esc = True; continue
                kept = None if self.buf is None or self.long else json.loads(b'"' + bytes(self.buf) + b'"')
                if self.is_key: self.stack[-1][1] = kept; self.mode = _COLON     # a key that was not kept is None, which is in no wanted path
                else:
                    if self.buf is not None and not self.long: self._record(kept)
                    self._ended()
                self.buf = None
                continue
            if mode == _SCALAR:
                hit = _END.search(data, i)
                end = hit.start() if hit else n
                if self.buf is not None and end > i: self._add(data[i:end])
                i = end
                if not hit: return
                if self.buf is not None and not self.long: self._record(json.loads(bytes(self.buf)))
                self.buf = None; self._ended()
                continue
            c = data[i]
            if c in _WS: i = _SPACE.match(data, i).end(); continue
            top = self.stack[-1] if self.stack else None
            if mode == _VALUE:
                if c == 0x22:
                    self._begin(); self.is_key, self.long, self.esc, self.cap = False, False, False, TEXT
                    self.buf = bytearray() if self.path in self.wanted else None
                    self.mode = _STRING; i += 1
                elif c == 0x7b: self._push(True); i += 1
                elif c == 0x5b: self._push(False); i += 1
                elif c == 0x5d and top is not None and not top[0] and top[2] == 0: self._pop(); i += 1
                elif c in _STARTS:
                    self._begin(); self.long, self.cap = False, SCALAR
                    self.buf = bytearray() if self.path in self.wanted else None
                    self.mode = _SCALAR
                else: raise ValueError('not a value')
            elif mode == _KEY:
                if c == 0x22:
                    top[2] += 1
                    self.is_key, self.long, self.esc, self.cap = True, False, False, KEY
                    self.buf = bytearray() if self._here()[:-1] in self.inside else None
                    self.mode = _STRING; i += 1
                elif c == 0x7d and top[2] == 0: self._pop(); i += 1
                else: raise ValueError('not a key')
            elif mode == _COLON:
                if c != 0x3a: raise ValueError('no colon')
                self.mode = _VALUE; i += 1
            else:                                                   # _AFTER: a value of this container has ended
                if c == 0x2c: self.mode = _KEY if top[0] else _VALUE; i += 1
                elif c == 0x7d and top[0]: self._pop(); i += 1
                elif c == 0x5d and not top[0]: self._pop(); i += 1
                else: raise ValueError('no comma')

class Lines:
    """An event stream, fed in chunks -> its complete lines, without the line end. A line longer
    than `most` bytes is passed over and counted in `skipped`."""
    def __init__(self, most=LINE):
        self.most, self.buf, self.skip, self.skipped = most, bytearray(), False, 0

    def feed(self, data):
        out, start = [], 0
        while True:
            j = data.find(b'\n', start)
            if j < 0:
                if not self.skip:
                    if len(self.buf) + len(data) - start > self.most: self.buf = bytearray(); self.skip = True; self.skipped += 1
                    else: self.buf += data[start:]
                return out
            if self.skip: self.skip = False                         # the end of a line that was passed over
            elif len(self.buf) + j - start > self.most: self.skipped += 1
            else: out.append((bytes(self.buf) + data[start:j]).rstrip(b'\r'))
            self.buf = bytearray(); start = j + 1

def count(value):
    """A token count -> the whole number, or None when the value is not one from 0 to 2**53."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2 ** 53 else None

def text(value, most):
    """A short printable text with no whitespace -> the text, or None."""
    if not isinstance(value, str) or not value or len(value) > most: return None
    return None if any(c.isspace() or not c.isprintable() for c in value) else value

def model_name(value):
    """A service's name for the model that answered, or None when the value is not a name. The rule
    of nobby_harness/otel.py: a model server on a machine can report the path of the file it loaded,
    which names a user and that machine's directories. Not a name: a start that makes it a path
    (/, ~, a dot, a drive letter), a backslash, whitespace, or more than MODEL_NAME characters."""
    value = text(value, MODEL_NAME)
    if value is None or '\\' in value or value[0] in '/~.' or value[1:3] == ':/': return None
    return value

class Reader:
    """The usage fields of one response. module: the API module, with USAGE_PATHS, usage_event()
    and usage_fields(). content_type: the response's Content-Type header."""
    def __init__(self, module, content_type):
        kind = (content_type or '').partition(';')[0].strip().lower()
        self.module, self.failed, self.bad, self.found = module, None, 0, {}
        self.scan = Scan(module.USAGE_PATHS) if kind == 'application/json' or kind.endswith('+json') else None
        self.lines = Lines() if kind == 'text/event-stream' else None
        self.reads = self.scan is not None or self.lines is not None

    def feed(self, chunk):
        if self.failed: return
        try:
            if self.scan is not None: self.scan.feed(chunk)
            elif self.lines is not None:
                for line in self.lines.feed(chunk):
                    if not line.startswith(b'data:'): continue
                    data = line[5:].strip()
                    if not data or data == b'[DONE]': continue
                    try: doc = json.loads(data)
                    except (ValueError, RecursionError): self.bad += 1; continue
                    if isinstance(doc, dict): self.module.usage_event(doc, self.found)
        except Exception as e: self.failed = type(e).__name__

    def attributes(self):
        """The span attributes read -> {key: value}. With nobby.usage.unread when the read failed,
        or when the body was cut short or had a line that was not read and no token count was found."""
        if not self.reads: return {}
        out = {}
        try:
            got = self.module.usage_fields(self.scan.found if self.scan is not None else self.found)
            reasons = [r for r in (text(x, 64) for x in (got.get('finish_reasons') or [])[:MANY]) if r][:8]
            for key, value in (('gen_ai.response.model', model_name(got.get('model'))), ('gen_ai.response.id', text(got.get('id'), TEXT)),
                               ('gen_ai.response.finish_reasons', reasons or None),
                               ('gen_ai.usage.input_tokens', count(got.get('input_tokens'))), ('gen_ai.usage.output_tokens', count(got.get('output_tokens'))),
                               ('gen_ai.usage.cache_read.input_tokens', count(got.get('cache_read_tokens'))),
                               ('gen_ai.usage.cache_creation.input_tokens', count(got.get('cache_creation_tokens')))):
                if value is not None: out[key] = value
        except Exception as e: self.failed = self.failed or type(e).__name__
        counted = 'gen_ai.usage.input_tokens' in out or 'gen_ai.usage.output_tokens' in out
        if self.scan is not None: partial = self.scan.failed is not None or not self.scan.done
        else: partial = bool(self.bad or self.lines.skipped)
        if self.failed or (self.scan is not None and self.scan.failed) or (partial and not counted): out[UNREAD] = True
        return out
