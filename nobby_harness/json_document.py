# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The JSON document a nobby command prints with --json (docs/design/desktop.md, "JSON output").

    doc = json_document.document('show', {'agent': json_document.ok(name='mail'), ...})
    return json_document.write(out, doc)        # the exit status: 0, or 1 for an error document

One JSON object on one line of standard output, UTF-8. Keys of every document: schema, nobby,
command, generated, status. Each other top-level key is a section, an object with its own
status:

    ok             the source was read; an empty array is a result
    unavailable    the source was not read; reason says why, and the section's other keys are null
    not_collected  the command does not collect this in JSON mode; reason says why

The document's status is ok when every section is ok or not_collected, partial when at least
one is unavailable, and error for an error document, which has no section and has
error: {code, message}. Exit status: 0 for ok and partial, 1 for error.

A time is a string, RFC 3339, UTC, with the suffix Z. A key of schema 1 is never omitted: a
value that is not known is null. Text that an agent supplied is passed through plain(): no
control character, and at most SHOWN characters.

Python standard library only.
"""
import datetime, json, re, time
from . import __version__

SCHEMA = 1                         # incremented when a key is removed or its type or meaning changes
SHOWN = 120                        # the characters returned of text an agent supplied
REASONS = ('permission_denied', 'not_found', 'parse_error', 'command_failed')
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def plain(text, most=SHOWN):
    """Text an agent supplied, as it is returned: each control character replaced with "?", and
    truncated to `most` characters with a final "...". None stays None."""
    if text is None: return None
    text = _CONTROL.sub('?', str(text))
    return text if len(text) <= most else text[:most - 3] + '...'


def when(seconds):
    """Seconds since the epoch -> 'YYYY-MM-DDTHH:MM:SSZ'. None for None and for a value that is not a time."""
    try: return datetime.datetime.fromtimestamp(int(seconds), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError, OverflowError, OSError): return None


def when_ns(ns):
    """Nanoseconds since the epoch -> the same form with 9 decimal places. None for None."""
    try: whole, rest = divmod(int(ns), 1000000000)
    except (TypeError, ValueError): return None
    text = when(whole)
    return None if text is None else f'{text[:-1]}.{rest:09d}Z'


def ok(**keys):
    return {'status': 'ok', **keys}


def unavailable(reason, *keys):
    """A section whose source was not read. keys: the section's other keys, each null."""
    if reason not in REASONS: raise ValueError(reason)
    return {'status': 'unavailable', 'reason': reason, **{k: None for k in keys}}


def not_collected(reason):
    return {'status': 'not_collected', 'reason': reason}


def _head(command, status, now=None):
    return {'schema': SCHEMA, 'nobby': __version__, 'command': command, 'generated': when(time.time() if now is None else now), 'status': status}


def document(command, sections, now=None):
    """The document of a command that produced its sections."""
    status = 'partial' if any(s.get('status') == 'unavailable' for s in sections.values()) else 'ok'
    return {**_head(command, status, now), **sections}


def error(command, code, message, now=None):
    """The document of a command that produced no section. message is one English sentence, and
    holds no value read from a credential file or an Environment= line."""
    return {**_head(command, 'error', now), 'error': {'code': code, 'message': message}}


def write(out, doc, err=None):
    """Print the document on one line -> the exit status. An error document's message is also
    printed on err when one is given."""
    out.write(json.dumps(doc, ensure_ascii=False, separators=(',', ':')) + '\n'); out.flush()
    if doc['status'] != 'error': return 0
    if err is not None: print(doc['error']['message'], file=err)
    return 1
