# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What a view shows of a document of nobby --json (docs/design/desktop.md, "Views").

Each function takes a document that client.interpret() returned and gives the view plain text:
no control character, a fixed length, and a value for every cell, so that a view never formats
a value of a document itself. A key that is absent or of another type is shown as "unknown":
a document of a later nobby with the same schema is still displayed.

Every status is text. tone is a second, optional statement of it for color: success, error or None.

    agents(list)                               the Agents view
    permissions(show, network)                 the Permissions view: what the unit file and the allowlist file state
    activity(show, telemetry, network)         the Activity view: the unit's last invocation, the tokens, the traces,
                                               the proxies' single spans by run ID, the egress proxy's counts

permissions() and activity() take a document, or the sentence of the failure that gave none, or
None for a command that has not finished.

Python standard library only.
"""
import collections, datetime
from .client import clean

Cell = collections.namedtuple('Cell', 'title value tone')
# name; about: its kind and mode; cells: State, Last result, Network, Telemetry; sentence: the row as one sentence, its accessible name.
Agent = collections.namedtuple('Agent', 'name about cells sentence')
# One titled list of a view. rows: Cells (a title may be '') or Lines. problem: one sentence shown in place of the rows. note: one sentence under them.
Group = collections.namedtuple('Group', 'title rows problem note')
# One span as a line: its text, its depth under the trace's root span, and its tone.
Line = collections.namedtuple('Line', 'text depth tone')
# One trace: title (when it began and how long it took), about (failed or not, its tokens, its ID), lines: one Line for each span.
Trace = collections.namedtuple('Trace', 'title about lines tone')
# The Activity view. last: the unit's last invocation. tokens: the sentence with the counted total, or why there is none.
# traces: Group whose rows are Traces. proxy: Groups, one for each run ID, of the spans that are each the only span of a trace.
# proxy_note: one sentence, or None. connections: the egress proxy's counts for each host.
Activity = collections.namedtuple('Activity', 'last tokens traces proxy proxy_note connections')

UNKNOWN = 'unknown'
RUNNING = ('active', 'activating', 'reloading')            # systemd's ActiveState of a unit that has not exited
NO_RESULT = 'none yet: the unit has not exited'
NO_RUN = 'no run recorded'
NETWORK = {'open': 'open', 'limited': 'limited', 'limited_not_loaded': 'limited, not loaded', 'unknown': UNKNOWN}
TELEMETRY = {'on': 'on', 'off': 'off', 'partly': 'partly', 'none': 'none', 'unknown': UNKNOWN}
REASON = {'permission_denied': 'this user has no permission to read the source', 'not_found': 'the source does not exist',
          'parse_error': 'the source cannot be parsed', 'command_failed': 'the command that reads the source failed'}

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
    return f'{what[:1].upper()}{what[1:]} could not be read: {REASON.get(reason, _word(reason))}.'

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
        if result is None: last, tone = NO_RESULT if a.get('active_state') in RUNNING else NO_RUN, None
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

READING = 'Reading.'
DEPTH = 8                          # the deepest indent of a span line
# What the window says of who sent a span (docs/design/desktop.md, decision 14).
SENT = {'run_span': 'sent by the harness', 'key_proxy': 'sent by the key proxy', 'egress_proxy': 'sent by the egress proxy'}
PROVENANCE = {'harness': 'sent by the harness', 'agent_unit': "sent by the agent's unit", 'unverified': 'sender not verified'}

def _section(document, key, what):
    """A section of a document -> (section, problem). document: a dict, a failure's sentence, or None."""
    if document is None: return None, READING
    if isinstance(document, str): return None, document
    section = document.get(key) if isinstance(document, dict) else None
    problem = unavailable(section, what)
    return (None, problem) if problem else (section, None)

def _list(value): return value if isinstance(value, list) else []

def _whole(value): return value if isinstance(value, int) and not isinstance(value, bool) else None

def _count(value): return f'{value:,}' if _whole(value) is not None else UNKNOWN

def took(ms):
    """A duration in milliseconds as nobby telemetry show prints it."""
    if _whole(ms) is None or ms < 0: return None
    return f'{ms} ms' if ms < 1000 else f'{ms / 1000:.1f} s' if ms < 60000 else f'{ms / 60000:.1f} min' if ms < 3600000 else f'{ms / 3600000:.1f} h'

def _tokens(tin, tout):
    if _whole(tin) is None and _whole(tout) is None: return None
    return f'{_whole(tin) or 0:,} in, {_whole(tout) or 0:,} out'

def _texts(values, most=200): return [clean(v, most) for v in _list(values) if isinstance(v, str) and v]

def permissions(show, network):
    """The Permissions view -> [Group]. What the unit file states (nobby show AGENT --json) and the
    allowlist (nobby network show AGENT --json). Nothing here is measured in a running sandbox."""
    groups = []
    identity, problem = _section(show, 'identity', 'the Unix user')
    if problem: groups.append(Group('Unix user', [], problem, None))
    else:
        rows = [Cell('User', _word(identity.get('user')), None), Cell('Group', _word(identity.get('group')), None),
                Cell('UID', str(identity['uid']) if _whole(identity.get('uid')) is not None else UNKNOWN, None)]
        shared = _texts(identity.get('shared_with'), 80)
        groups.append(Group('Unix user', rows, None, f'Other agents with this user: {", ".join(shared)}.' if shared else None))
    grants, problem = _section(show, 'grants', 'the grants')
    paths = [(clean(g.get('option'), 40), clean(g.get('path'), 200) if isinstance(g.get('path'), str) else None)
             for g in _list(grants.get('paths') if grants else None) if isinstance(g, dict) and isinstance(g.get('option'), str)]
    unread = problem or (None if grants.get('recognized') is not False else
                         'The unit does not have the form nobby writes. Its paths and model services were not read from it.')
    for title, option in (('Readable paths', '--ro'), ('Writable paths', '--rw')):
        groups.append(Group(title, [Cell('', path or UNKNOWN, None) for o, path in paths if o == option], unread, None))
    other = [Cell('', f'{o} {path}' if path else o, None) for o, path in paths if o not in ('--ro', '--rw')]
    if other: groups.append(Group('Other sandbox options', other, None, None))
    groups.append(Group('Model services', [Cell('', m, None) for m in _texts(grants.get('models') if grants else None, 80)], unread, None))
    groups.append(Group('Credential names', [Cell('', c, None) for c in _texts(grants.get('credentials') if grants else None, 80)], problem, None))
    net, problem = _section(show, 'network', 'the network policy')
    if problem: groups.append(Group('Network', [], problem, None))
    else:
        rows = [Cell('Policy', _word(net.get('policy'), NETWORK), None)]
        if isinstance(net.get('dns'), bool): rows.append(Cell('DNS', 'allowed' if net['dns'] else 'blocked', None))
        if net.get('watch_until') is not None: rows.append(Cell('Watched until', when(net['watch_until']), None))
        note = 'Every agent reaches every port on 127.0.0.1 and every abstract socket.' if net.get('policy') in ('limited', 'limited_not_loaded') else None
        groups.append(Group('Network', rows, None, note))
    policy, problem = _section(network, 'policy', 'the allowlist')
    if problem: groups.append(Group('Allowed hosts', [], problem, None))
    elif policy.get('policy') == 'open': groups.append(Group('Allowed hosts', [], 'The agent has no allowlist file: its network is open.', None))
    else: groups.append(Group('Allowed hosts', [Cell('', h, None) for h in _texts(policy.get('hosts'))], None, None))
    return groups

def _line(span, depth=0, at=False):
    """One span as a line: its name, how long it took, its failure, its tokens, and who sent it."""
    name, sender = _word(span.get('name')), span.get('sender')
    if sender == 'egress_proxy' and isinstance(span.get('server_address'), str) and span['server_address']:
        port = _whole(span.get('server_port'))
        name += f' {clean(span["server_address"], 80)}' + (f':{port}' if port is not None else '')
    parts = [f'{when(span.get("started")) or "unknown time"}  {name}' if at else name]
    lasted = None
    try: lasted = took(round((_seconds(span.get('ended')) - _seconds(span.get('started'))) * 1000))
    except (TypeError, ValueError): pass
    if lasted: parts.append(lasted)
    failed = span.get('status') == 'error'
    if failed:
        why = span.get('error_type') or span.get('message')
        parts.append(f'failed: {clean(why, 120)}' if isinstance(why, str) and why else 'failed')
    counted = _tokens(span.get('tokens_in'), span.get('tokens_out'))
    if counted: parts.append(counted)
    parts.append(SENT.get(sender) if isinstance(sender, str) and sender in SENT else _word(span.get('provenance'), PROVENANCE))
    return Line('    '.join(parts), min(depth, DEPTH), 'error' if failed else None)

def _seconds(text):
    """A span time of a document, 'YYYY-MM-DDTHH:MM:SS.fffffffffZ' -> seconds. ValueError or TypeError for anything else."""
    whole = datetime.datetime.strptime(text[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=datetime.timezone.utc).timestamp()
    fraction = text[19:].rstrip('Z')
    return whole + (float('0' + fraction) if fraction else 0.0)

def _lines(spans):
    """The spans of one trace as lines: each under its parent, by the time it began."""
    spans = [s for s in _list(spans) if isinstance(s, dict)]
    ids = {s.get('span_id') for s in spans if isinstance(s.get('span_id'), str)}
    under = collections.defaultdict(list)
    for s in spans: under[s.get('parent_span_id') if s.get('parent_span_id') in ids and s.get('parent_span_id') != s.get('span_id') else None].append(s)
    lines, seen = [], set()
    def walk(parent, depth):
        for s in sorted(under.get(parent, []), key=lambda s: str(s.get('started'))):
            if id(s) in seen: continue
            seen.add(id(s)); lines.append(_line(s, depth))
            if isinstance(s.get('span_id'), str): walk(s['span_id'], depth + 1)
    walk(None, 0)
    for s in spans:                                  # a span whose parents form a cycle is still shown
        if id(s) not in seen: seen.add(id(s)); lines.append(_line(s, 0))
    return lines

def activity(show, telemetry, network):
    """The Activity view -> Activity. The unit's last invocation (nobby show AGENT --json), then the
    tokens, the traces and the proxies' single spans (nobby telemetry show AGENT --json), then the
    egress proxy's counts for each host (nobby network show AGENT --json)."""
    systemd, problem = _section(show, 'systemd', "the unit's last invocation")
    agent = show.get('agent') if isinstance(show, dict) and isinstance(show.get('agent'), dict) else {}
    title = f'Last invocation of {_word(agent.get("unit"))}' if agent.get('unit') else "The unit's last invocation"
    if problem: last = Group(title, [], problem, None)
    else:
        state = _word(systemd.get('active_state')) if systemd.get('active_state') is not None else 'not loaded'
        if isinstance(systemd.get('sub_state'), str) and systemd['sub_state'] and systemd['sub_state'] != systemd.get('active_state'):
            state += f', {clean(systemd["sub_state"], 40)}'
        result = systemd.get('result')
        said = _word(result) if result is not None else NO_RESULT if systemd.get('active_state') in RUNNING else NO_RUN
        if result is not None and _whole(systemd.get('exit_status')) is not None: said += f', exit status {systemd["exit_status"]}'
        rows = [Cell('State', state, 'success' if systemd.get('active_state') == 'active' else 'error' if systemd.get('active_state') == 'failed' else None),
                Cell('Result', said, None if result is None else 'success' if result == 'success' else 'error')]
        for name, key in (('Started', 'started'), ('Exited', 'exited')):
            if systemd.get(key) is not None: rows.append(Cell(name, when(systemd[key]), None))
        if _whole(systemd.get('restarts')): rows.append(Cell('Restarts', str(systemd['restarts']), None))
        if isinstance(systemd.get('invocation_id'), str) and systemd['invocation_id']: rows.append(Cell('Invocation ID', clean(systemd['invocation_id'], 40), None))
        timer = systemd.get('timer') if isinstance(systemd.get('timer'), dict) else None
        if timer:
            rows.append(Cell('Timer', _word(timer.get('active_state')), None))
            if timer.get('next') is not None: rows.append(Cell('Next run', when(timer['next']), None))
        last = Group(title, rows, None, 'From systemd. A run made with "nobby run" is not this unit and is among the traces.')

    totals, problem = _section(telemetry, 'totals', 'the tokens')
    if problem: tokens = problem
    else:
        tokens = f'{_count(totals.get("tokens_in"))} tokens in, {_count(totals.get("tokens_out"))} out since {_word(totals.get("since"))}. Each model call is counted once.'
        if totals.get('truncated') is True: tokens += ' Not every stored span was read.'

    section, problem = _section(telemetry, 'traces', 'the traces')
    if problem: traces = Group('Traces', [], problem, None)
    else:
        found = []
        for t in _list(section.get('traces')):
            if not isinstance(t, dict): continue
            failed = t.get('failed') is True
            about = ['failed' if failed else 'not failed']
            counted = _tokens(t.get('tokens_in'), t.get('tokens_out'))
            if counted and counted != '0 in, 0 out': about.append(f'its spans state {counted}')
            if isinstance(t.get('trace_id'), str) and t['trace_id']: about.append(f'trace {clean(t["trace_id"], 32)}')
            lasted = took(t.get('duration'))
            found.append(Trace(f'{when(t.get("started")) or "unknown time"}' + (f', {lasted}' if lasted else ''), ', '.join(about), _lines(t.get('spans')), 'error' if failed else None))
        note = None
        if section.get('truncated') is True:
            note = {'traces': f'The latest {len(found)} traces are shown.', 'spans': 'Older traces are not shown: the limit of spans was reached.',
                    'entries': 'Older traces are not shown: the limit of journal entries read was reached.'}.get(section.get('limit'), 'Older traces are not shown.')
        traces = Group(f'Traces since {_word(section.get("since"))}', found, None, note)

    section, problem = _section(telemetry, 'proxy_spans', 'the spans of the key proxy and the egress proxy')
    proxy, proxy_note = [], None
    if problem: proxy_note = problem if telemetry is not None and not isinstance(telemetry, str) else None      # one sentence for a failed command is under Traces
    else:
        by = collections.OrderedDict()
        for s in _list(section.get('spans')):
            if isinstance(s, dict): by.setdefault(s.get('run_id') if isinstance(s.get('run_id'), str) and s['run_id'] else None, []).append(s)
        proxy = [Group(f'Run ID {clean(run, 40)}' if run else 'No run ID', [_line(s, 0, at=True) for s in spans], None, None) for run, spans in by.items()]
        if section.get('truncated') is True: proxy_note = 'The latest 500 are shown.'

    reached, problem = _section(network, 'connections', 'the connections')
    if problem: connections = Group('Connections through the egress proxy', [], problem, None)
    else:
        rows = []
        for h in _list(reached.get('hosts')):
            if not isinstance(h, dict) or not isinstance(h.get('host'), str): continue
            reasons = _texts(h.get('reasons'), 40)
            host = clean(h['host'], 200)
            if host == '-': host = 'Refused before a request was read' + (', not attributed to the agent' if 'unidentified' in reasons else '')
            value = f'{_count(h.get("allowed"))} allowed, {_count(h.get("watched"))} watched, {_count(h.get("refused"))} refused'
            if reasons: value += f' ({", ".join(reasons)})'
            rows.append(Cell(host, value, 'error' if _whole(h.get('refused')) else None))
        connections = Group(f'Connections through the egress proxy since {_word(reached.get("since"))}', rows, None, 'Counts for each host. They are not attached to a trace.')
    return Activity(last, tokens, traces, proxy, proxy_note, connections)
