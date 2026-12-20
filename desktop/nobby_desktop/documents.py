# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What a view shows of a document of nobby --json (docs/design/desktop.md, "Views").

Each function takes a document that client.interpret() returned and gives the view plain text:
no control character, a fixed length, and a value for every cell, so that a view never formats
a value of a document itself. A key that is absent or of another type is shown as "unknown":
a document of a later nobby with the same schema is still displayed.

Every status is text. tone is a second, optional statement of it for color: success, error or None.

Python standard library only.
"""
import collections, datetime
from .client import clean

Cell = collections.namedtuple('Cell', 'title value tone')
# name; about: its kind and mode; cells: State, Last result, Network, Telemetry; sentence: the row as one sentence, its accessible name.
Agent = collections.namedtuple('Agent', 'name about cells sentence')

UNKNOWN = 'unknown'
NETWORK = {'open': 'open', 'limited': 'limited', 'limited_not_loaded': 'limited, not loaded', 'unknown': UNKNOWN}
TELEMETRY = {'on': 'on', 'off': 'off', 'partly': 'partly', 'none': 'none', 'unknown': UNKNOWN}
REASON = {'permission_denied': 'this user may not read it', 'not_found': 'it is not there', 'parse_error': 'it cannot be parsed',
          'command_failed': 'the command that reads it failed'}

def when(text):
    """A time of a document, 'YYYY-MM-DDTHH:MM:SS[.fraction]Z' -> 'YYYY-MM-DD HH:MM UTC'. None for None; other text unchanged, cleaned."""
    if text is None: return None
    try: at = datetime.datetime.strptime(str(text)[:19], '%Y-%m-%dT%H:%M:%S')
    except ValueError: return clean(text, 40)
    return at.strftime('%Y-%m-%d %H:%M UTC')

def _word(value, known=None):
    if not isinstance(value, str) or not value: return UNKNOWN
    return known.get(value, clean(value, 40)) if known is not None else clean(value, 40)

def read_line(document):
    """The line under a view that says when its document was made and by which nobby."""
    return f'Read {when(document.get("generated")) or "at an unknown time"} with nobby {_word(document.get("nobby"))}.'

def unavailable(section, what):
    """Why a section has no rows -> one sentence, or None when the section is ok."""
    if not isinstance(section, dict): return f'The document does not have {what}.'
    if section.get('status') == 'ok': return None
    reason = section.get('reason')
    return f'{what.capitalize()} not read: {REASON.get(reason, _word(reason))}.'

def agents(document):
    """The Agents view of a document of nobby list --json -> (rows, problem). rows: one Agent for
    each agent, in the document's order. problem: one sentence when the section was not read."""
    section = document.get('agents')
    problem = unavailable(section, 'the agents')
    if problem: return [], problem
    rows = []
    for a in section.get('agents') if isinstance(section.get('agents'), list) else []:
        if not isinstance(a, dict) or not isinstance(a.get('name'), str) or not a['name']: continue
        name, mode, kind = clean(a['name'], 80), _word(a.get('mode')), a.get('kind')
        about = f'{clean(kind, 40)}, {mode}' if isinstance(kind, str) and kind else mode
        state = _word(a.get('active_state')) if a.get('active_state') is not None else 'not loaded'
        result = a.get('last_result')
        if result is None: last, tone = 'no run recorded', None
        else:
            last, tone = _word(result), 'success' if result == 'success' else 'error'
            if a.get('last_exit') is not None: last += f', {when(a["last_exit"])}'
        cells = (Cell('State', state, 'success' if state == 'active' else 'error' if state == 'failed' else None),
                 Cell('Last result', last, tone),
                 Cell('Network', _word(a.get('network'), NETWORK), None),
                 Cell('Telemetry', _word(a.get('telemetry'), TELEMETRY), None))
        sentence = f'{name}, {about}. ' + ' '.join(f'{c.title}: {c.value}.' for c in cells)
        rows.append(Agent(name, about, cells, sentence))
    return rows, None
