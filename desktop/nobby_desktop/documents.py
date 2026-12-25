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

    adopt_form(preview)                        the rows of the adopt dialog's Advanced form, each prefilled
    adopt_plan(preview)                        the unit it would have, and what adopting does
    adopt_result(result)                       the steps of an adopt that was applied
    paths_plan(preview), remove_plan(preview)  what a change of paths, and a removal, would do
    applied(result, done, failed)              the steps of any change that was applied
    controls(show)                             the systemctl controls an agent has, by how it runs

Python standard library only.
"""
import collections, datetime
from . import client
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
Activity = collections.namedtuple('Activity', 'last tokens traces proxy proxy_note connections stored sent', defaults=(None, None))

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
        # The user is the one systemd runs the agent as. Where the unit file names another, both are shown, with the
        # drop-ins that set it; where systemd gave no answer, that the files were read is shown (issue 95).
        notes = [f'Other agents with this user: {", ".join(shared)}.'] if shared else []
        named = identity.get('unit_file_user')
        if isinstance(named, str) and named:
            where = _texts(identity.get('set_in'), 200)
            notes.append(f'The unit file names {clean(named, 80)}. ' + (f'Set in: {", ".join(where)}.' if where else
                         'systemd has not read the unit file since it changed.' if identity.get('needs_reload') is True else 'A setting outside the unit file decides.'))
        if identity.get('source') == 'unit_files': notes.append('systemd gave no answer: this is the user the unit files name.')
        groups.append(Group('Unix user', rows, None, ' '.join(notes) or None))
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

LEFT = {'harness': ('harness', "the harness sends the run span and the spans of the key proxy and the egress proxy. "
                                 "nobby_harness.otel and nobby-agent in the agent's own process send none."),
        'none': ('off', 'no span about this agent is sent, so no trace of a run made from now is stored.')}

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
        triggers = [clean(u, 80) for u in agent.get('triggers') if isinstance(u, str) and u] if isinstance(agent.get('triggers'), list) else []
        if triggers: rows.append(Cell('Started by', ', '.join(triggers), None))
        for said in agent.get('notes') if isinstance(agent.get('notes'), list) else []:      # what nobby show prints as `note`: a timer not started, no sandbox
            if isinstance(said, dict) and isinstance(said.get('text'), str) and said['text']: rows.append(Cell('Note', clean(said['text'], 400), None))
        evidence = show.get('facts') if isinstance(show, dict) and isinstance(show.get('facts'), dict) and show['facts'].get('status') == 'ok' else None
        for said in evidence.get('said') if isinstance(evidence, dict) and isinstance(evidence.get('said'), list) else []:      # what nobby show prints of the evidence: each fact that does not agree, and one summary
            if isinstance(said, dict) and isinstance(said.get('text'), str) and said['text']:
                rows.append(Cell('Evidence', clean(said['text'], 600), None))
        last = Group(title, rows, None, 'From systemd. A run made with "nobby run" is not this unit and is among the traces.')

    # Whether a span sent now is stored. Without this sentence "Traces: None" under an agent that just ran
    # reads as "the agent sent no span". A document of a nobby that has no such section gives no sentence.
    stored = None
    state = telemetry.get('telemetry_proxy') if isinstance(telemetry, dict) and isinstance(telemetry.get('telemetry_proxy'), dict) else {}
    if state.get('status') == 'ok' and isinstance(state.get('active_state'), str) and state['active_state'] != 'active':
        port = _whole(state.get('port'))
        port = f'port {port}' if port else 'its port'
        stored = f'The telemetry proxy is not running: {_word(state.get("unit"))} is {_word(state["active_state"])}. '
        if state.get('port_listening') is True:
            who = clean(state['port_held_by'], 40) if isinstance(state.get('port_held_by'), str) and state['port_held_by'] else 'Another program'
            stored += f'{who} receives the spans agents send to {port}, and nothing is stored on this machine.'
        elif state.get('port_listening') is False: stored += f'Nothing listens on {port}: every span agents send is dropped.'
        else: stored += 'Nothing is stored on this machine now.'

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
            other = _whole(t.get('displaced'))
            if other: about.append(f'{other} span{"" if other == 1 else "s"} of the agent\'s own process with the ID of a span the harness sent {"is" if other == 1 else "are"} not shown')
            fewer = _whole(t.get('spans_left_out'))
            if fewer: about.append(f'{fewer} of its earlier spans {"is" if fewer == 1 else "are"} not shown, and the times, the result and the tokens are of all of them')
            lasted = took(t.get('duration'))
            found.append(Trace(f'{when(t.get("started")) or "unknown time"}' + (f', {lasted}' if lasted else ''), ', '.join(about), _lines(t.get('spans')), 'error' if failed else None))
        note = None
        if section.get('truncated') is True:
            cut = any(isinstance(t, dict) and _whole(t.get('spans_left_out')) for t in _list(section.get('traces')))
            note = {'traces': f'The latest {len(found)} traces are shown.',
                    'spans': 'The trace has more spans than are shown: the limit of spans was reached. Every span of a trace: journalctl NOBBY_TRACE_ID=ID' if cut else 'Older traces are not shown: the limit of spans was reached.',
                    'entries': 'Older traces are not shown: the limit of journal entries read was reached.'}.get(section.get('limit'), 'Older traces are not shown.')
        traces = Group(f'Traces since {_word(section.get("since"))}', found, 'None is stored for this time.' if stored and not found else None, note)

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
    # Which spans the agent's unit leaves (NOBBY_OTEL=harness or =off): stated, since an absent trace is otherwise not explained.
    sent = None
    said = show.get('telemetry') if isinstance(show, dict) and isinstance(show.get('telemetry'), dict) else {}
    if said.get('status') == 'ok' and isinstance(said.get('spans'), str) and said['spans'] in LEFT:
        where = _word(said.get('spans_set_in')) if isinstance(said.get('spans_set_in'), str) else "The agent's unit"
        sent = f'{where} sets NOBBY_OTEL={LEFT[said["spans"]][0]}: {LEFT[said["spans"]][1]}'
    return Activity(last, tokens, traces, proxy, proxy_note, connections, stored, sent)


# The adopt dialog (docs/design/desktop-operations.md, "The window"). The window computes no
# default: each value shown is one nobby adopt --preview --json resolved.

# key: a key of the section "values". kind: text, paths (a list of paths, shown with spaces between),
# choice or switch. value: text, a list of texts, or True or False. given: whether the owner gave it.
# choices: for a choice, the words it may take. about: one line under the row's title.
Field = collections.namedtuple('Field', 'key title kind value given choices about')
Plan = collections.namedtuple('Plan', 'unit_path unit_text timer_path timer_text sha256 effects mounts network')
Applied = collections.namedtuple('Applied', 'ok title steps')
NONE = 'none'                      # the choice that stands for no model service and no kind

_FIELDS = (('code', 'Code directory', 'text', 'The directory the agent\'s code is in'),
           ('copy', 'Run from a copy', 'switch', 'Copies the code under /usr/local, which no agent can write. Off: the code stays where it is'),
           ('user', 'Unix user', 'text', 'The user the agent runs as. One that does not exist is created'),
           ('ro', 'Also reads', 'paths', 'Other directories or files it may read, with spaces between'),
           ('rw', 'Writes', 'paths', 'Directories or files it may write, with spaces between'),
           ('model', 'Model service', 'choice', 'A model service of this machine it is given'),
           ('mode', 'Runs', 'choice', 'scheduled: it runs and exits, on a timer. daemon: it keeps running'),
           ('every', 'Schedule', 'text', 'How often the timer runs it, in systemd calendar syntax. The timer is not enabled'),
           ('memory', 'Memory limit', 'text', 'For a daemon agent'),
           ('network', 'Network', 'choice', 'limited: this machine and the hosts on its list. open: any host'),
           ('kind', 'Kind', 'choice', 'For an agent the harness knows'),
           ('keys', 'Key proxy service', 'text', 'Gives it a key proxy token for that model service. Needs a kind and a daemon agent'),
           ('cgroup', 'Cgroup', 'text', 'For a daemon agent that keeps the processes it starts in cgroups of its own'),
           ('telemetry', 'Telemetry from inside it', 'switch', 'For a kind that has a telemetry plugin'),
           ('run', 'Run once after adopting', 'switch', 'A daemon agent is started'))
_EFFECT = {'create_user': 'Creates the Unix user {}', 'copy_code': 'Copies the code to {}', 'start_mounts': 'Starts {}, for directories of another user',
           'write_unit': 'Writes {}', 'copy_unit': 'Copies the unit of a package, which nobby does not change: {}. systemd then uses the copy', 'limit_network': 'Limits its network to this machine and: {}', 'run_once': 'Runs the agent once, as {}',
           'start': 'Starts {}', 'grant_key': 'Gives it a key proxy token for {}', 'telemetry_on': 'Turns on telemetry from inside it: {}'}
_BARE = {'limit_network': 'Limits its network to this machine. Its list of hosts is empty'}
_STEP = {'create_user': 'Create the Unix user', 'copy_code': 'Copy the code', 'start_mounts': 'Start the mount units', 'write_unit': 'Write the unit',
         'daemon_reload': 'Reload systemd', 'limit_network': 'Limit the network', 'run_once': 'Run the agent once', 'start': 'Start the agent',
         'grant_key': 'Give it a key proxy token', 'telemetry_on': 'Turn on telemetry from inside it',
         'stop': 'Stop the agent', 'replace_mounts': 'Replace the mount units', 'revoke_tokens': 'Revoke its key proxy tokens', 'delete': 'Delete its files',
         'telemetry_off': 'Turn off telemetry from inside it', 'stop_mounts': 'Stop its mounts',
         'revoke_services': 'Take its name out of services.conf', 'stop_serving': 'End its socket at each shared service',
         'revoke_standing': 'Remove its lines of [standing] in approvals.conf', 'retire_approvals': 'Retire or delete its approval records'}
_EFFECT.update({'stop': 'Stops {}', 'replace_mounts': 'Replaces its mount units: {}', 'daemon_reload': 'Reloads systemd', 'revoke_tokens': 'Revokes its key proxy tokens',
                'delete': 'Deletes the files listed', 'telemetry_off': 'Turns off telemetry from inside it',
                'revoke_services': 'Takes its name out of services.conf', 'stop_serving': 'Ends its socket at each shared service',
                'revoke_standing': 'Removes its lines of [standing] in approvals.conf', 'retire_approvals': 'Retires its approval records, or deletes them with --purge'})

def adopt_form(preview):
    """The rows of the Advanced form -> (the Fields, in the order shown; a sentence when there is none).
    Schedule is shown for a scheduled agent, Memory limit and Cgroup for a daemon agent."""
    values = preview.get('values') if isinstance(preview, dict) else None
    problem = unavailable(values, 'the values of the adopt')
    if problem: return [], problem
    choices = values.get('choices') if isinstance(values.get('choices'), dict) else {}
    def entry(key):
        e = values.get(key)
        return (e.get('value'), e.get('source') == 'given') if isinstance(e, dict) else (None, False)
    daemon = entry('mode')[0] == 'daemon'
    fields = []
    for key, title, kind, about in _FIELDS:
        if key not in values or (key == 'every' and daemon) or (key in ('memory', 'cgroup') and not daemon): continue
        value, given = entry(key)
        among = ()
        if kind == 'switch': value = value is True
        elif kind == 'paths': value = _texts(value, 4096)
        elif kind == 'choice':
            among = {'mode': ['scheduled', 'daemon'], 'network': ['limited', 'open']}.get(key) or [NONE, *_texts(choices.get(key), 120)]
            value = clean(value, 120) if isinstance(value, str) and value else NONE
            if value not in among: among = [*among, value]
        else: value = clean(value, 4096) if isinstance(value, str) else ''
        fields.append(Field(key, title, kind, value, given, tuple(among), about))
    return fields, None

def adopt_plan(preview):
    """What the preview says adopting does -> (Plan, None) or (None, the sentence that says why not).
    unit_text and timer_text are the files as nobby would write them; the other values are lines to show."""
    unit = preview.get('unit') if isinstance(preview, dict) else None
    problem = unavailable(unit, 'the unit of the adopt')
    if problem: return None, problem
    sha, text = unit.get('sha256'), unit.get('text')
    if not isinstance(sha, str) or not isinstance(text, str): return None, 'The document does not have the unit and its SHA-256.'
    def section(key): return preview[key] if isinstance(preview.get(key), dict) and preview[key].get('status') == 'ok' else {}
    effects = []
    for e in _list(section('effects').get('effects')):
        if not isinstance(e, dict): continue
        name, detail = _word(e.get('effect')), e.get('detail')
        if isinstance(detail, str) and detail: effects.append(_EFFECT.get(name, name + ': {}').format(clean(detail)))
        else: effects.append(_BARE.get(name) or _EFFECT.get(name, name).replace(' {}', '').replace(': {}', '').replace(', as', ''))
    mounts = []
    for m in _list(section('mounts').get('mounts')):
        if not isinstance(m, dict): continue
        line = f'{clean(m.get("path"))}: owned by {_word(m.get("owner"))}, group {_word(m.get("group"))}. It is mounted with that owner mapped to the agent\'s user.'
        count = _whole(m.get('foreign_count'))
        if count: line += f' {count:,} entries there have another owner or group and stay closed to the agent, the first {clean(m.get("foreign_first"))}.'
        elif count is None: line += ' The entries there with another owner were not counted: this user cannot read the directory.'
        mounts.append(line)
    net = section('network')
    hosts = _texts(net.get('hosts'))
    network = {'open': 'Open: it reaches any host.',
               'limited': 'Limited: it reaches this machine' + (f' and {", ".join(hosts)}.' if hosts else ', and no other host until one is on its list.')}.get(net.get('policy'), UNKNOWN)
    if isinstance(net.get('private_address'), str):
        network += f' The model service resolves to a private address, {clean(net["private_address"], 80)}, which the egress proxy refuses.'
    def path(key): return clean(unit[key]) if isinstance(unit.get(key), str) else None
    return Plan(path('path') or UNKNOWN, text, path('timer_path'), unit.get('timer_text') if isinstance(unit.get('timer_text'), str) else None, sha,
                effects, mounts, network), None

def adopt_result(result):
    """The steps of an adopt that was applied -> Applied, as applied()."""
    return applied(result, 'The agent is adopted', 'The adopt did not finish as previewed')

def applied(result, done, unfinished):
    """The steps of a change that was applied -> Applied(ok, title, steps). steps: Lines, one for each
    step with its status as text, and under a failed one its sentence; for a removal, the number of
    key proxy tokens revoked. ok: every step was done and the exit status is 0. title: done or unfinished."""
    section = result.get('result') if isinstance(result, dict) else None
    if not isinstance(section, dict) or section.get('status') != 'ok':
        return Applied(False, 'The result was not read', [Line(unavailable(section, 'the result of the change') or 'The document does not have the steps.', 0, 'error')])
    status, lines, failed = _whole(section.get('exit_status')), [], False
    for s in _list(section.get('steps')):
        if not isinstance(s, dict): continue
        how = _word(s.get('status'))
        failed = failed or how != 'done'
        lines.append(Line(f'{_STEP.get(s.get("step"), _word(s.get("step")))}: {how}', 0, 'success' if how == 'done' else 'error'))
        if isinstance(s.get('message'), str) and s['message']: lines.append(Line(clean(s['message'], 600), 1, None))
    ok = status == 0 and not failed
    if status not in (0, None): lines.append(Line(f'Exit status {status}', 0, 'error'))
    revoked = _whole(section.get('tokens_revoked'))
    if revoked is not None: lines.append(Line(f'Key proxy tokens revoked: {revoked:,}', 0, None))
    return Applied(ok, done if ok else unfinished, lines)

# What a change of paths or a removal would do: its SHA-256 for --expect, and titled lists of lines.
# changed: False when the preview says there is nothing to change.
Change = collections.namedtuple('Change', 'sha256 changed parts')
Part = collections.namedtuple('Part', 'title lines')
Control = collections.namedtuple('Control', 'verb unit label')

def _effects(preview):
    section = preview.get('effects') if isinstance(preview.get('effects'), dict) and preview['effects'].get('status') == 'ok' else {}
    lines = []
    for e in _list(section.get('effects')):
        if not isinstance(e, dict): continue
        name, detail = _word(e.get('effect')), e.get('detail')
        if isinstance(detail, str) and detail and '{}' in _EFFECT.get(name, '{}'): lines.append(_EFFECT.get(name, name + ': {}').format(clean(detail)))
        else: lines.append(_BARE.get(name) or _EFFECT.get(name, name).replace(' {}', '').replace(': {}', '').replace(', as', ''))
    return lines

def paths_plan(preview):
    """What nobby paths add or remove would do -> (Change, None) or (None, the sentence that says why not)."""
    unit = preview.get('unit') if isinstance(preview, dict) else None
    problem = unavailable(unit, 'the unit of the change')
    if problem: return None, problem
    if not isinstance(unit.get('sha256'), str): return None, 'The document does not have the SHA-256 of the change.'
    def section(key): return preview[key] if isinstance(preview.get(key), dict) and preview[key].get('status') == 'ok' else {}
    changes = [f'{clean(c.get("path"))}: {clean(c.get("change"), 120)}' + (f' ({clean(c["option"], 20)})' if isinstance(c.get('option'), str) and c['option'] else '')
               for c in _list(section('changes').get('changes')) if isinstance(c, dict)]
    parts = [Part('The change to its paths', changes or ['Nothing'])]
    service = section('service')
    if service:
        state = _word(service.get('active_state'))
        parts.append(Part('The agent', [f'{_word(service.get("unit"))} is {state}. ' + ('It is restarted, so that the change applies.' if service.get('restarted') is True
                                        else 'It is not restarted: a running agent keeps the paths it started with until it is restarted.' if state == 'active'
                                        else 'The change applies from its next run.')]))
    mounts = section('mounts')
    listed = [f'{clean(m.get("path"))}: owned by {_word(m.get("owner"))}, group {_word(m.get("group"))}' + (', new' if m.get('new') is True else '')
              for m in _list(mounts.get('mounts')) if isinstance(m, dict)]
    if mounts.get('replaced') is True: parts.append(Part('Its mount units are written again', listed or ['None remains']))
    access = preview.get('access') if isinstance(preview.get('access'), dict) else None
    if access and access.get('status') == 'unavailable':
        parts.append(Part('Whether the agent\'s user can reach the path', ['Not tested without root. nobby tests it after the authentication and refuses a path the user cannot reach.']))
    effects = _effects(preview)
    if effects: parts.append(Part('What applying it does, in order', effects))
    return Change(unit['sha256'], unit.get('changed') is not False, parts), None

def remove_plan(preview):
    """What nobby remove would do -> (Change, None) or (None, the sentence that says why not)."""
    deletes = preview.get('deletes') if isinstance(preview, dict) else None
    problem = unavailable(deletes, 'what the removal deletes')
    if problem: return None, problem
    if not isinstance(deletes.get('sha256'), str): return None, 'The document does not have the SHA-256 of the removal.'
    def listed(section): return [f'{clean(p.get("path"))}: {clean(p.get("what"), 120)}' for p in _list(section.get('paths')) if isinstance(p, dict)]
    parts = [Part('It deletes', listed(deletes) or ['Nothing'])]
    keeps = preview.get('keeps') if isinstance(preview.get('keeps'), dict) and preview['keeps'].get('status') == 'ok' else {}
    kept = listed(keeps)
    if isinstance(keeps.get('user'), str) and keeps['user']: kept.append(f'The Unix user {clean(keeps["user"], 80)}: the harness never deletes a user')
    parts.append(Part('It keeps', kept or ['Nothing']))
    tokens = preview.get('tokens') if isinstance(preview.get('tokens'), dict) else {}
    count = _whole(tokens.get('count')) if tokens.get('status') == 'ok' else None
    parts.append(Part('Its key proxy tokens', ['It has none.' if count == 0 else f'{count:,} are revoked.' if count else
                                                'They are revoked. Their number is not readable without root; the result states it.']))
    # What names the agent outside its unit (nobby_harness/removal.py). A restart of a shared service ends a call
    # of another agent that is in progress there, so it is stated before the question.
    named = preview.get('authority') if isinstance(preview.get('authority'), dict) else None
    if named is not None and named.get('status') != 'ok':
        parts.append(Part('Shared services and approval rules', ['Its name is taken out of services.conf and approvals.conf, when they have it. They are not readable without root; the result states it.']))
    elif named:
        def words(key): return [clean(w, 80) for w in _list(named.get(key)) if isinstance(w, str)]
        lines = []
        if words('services'): lines.append(f'Its name is taken out of {", ".join(f"[{w}]" for w in words("services"))} in {clean(named.get("services_path"))}')
        lines += [f'{w} is restarted: a call of another agent that is in progress at that service is ended' for w in words('restarts')]
        if words('standing'): lines.append(f'These lines of [standing] in {clean(named.get("standing_path"))} are removed: {", ".join(words("standing"))}')
        if lines: parts.append(Part('Shared services and approval rules', lines))
    held = preview.get('approvals') if isinstance(preview.get('approvals'), dict) and preview['approvals'].get('status') == 'ok' else {}
    if isinstance(held.get('path'), str) and held['path']:
        parts.append(Part('Its approval requests and decisions', [f'{clean(held["path"])} is moved to {clean(held["retired_to"])}, where no command and no service reads it'
                                                                   if isinstance(held.get('retired_to'), str) and held['retired_to'] else f'{clean(held["path"])} is deleted']))
    effects = _effects(preview)
    if effects: parts.append(Part('What removing it does, in order', effects))
    return Change(deletes['sha256'], True, parts), None

def _agent_of(show):
    return show.get('agent') if isinstance(show, dict) and isinstance(show.get('agent'), dict) and show['agent'].get('status') == 'ok' else {}

ENDS = ('scheduled', 'triggered', 'manual')        # the values of `mode` for an agent a run of which ends

def runs_once(show):
    """Whether "Run once now" is offered, from nobby show AGENT --json: a run of the agent ends. Not for a daemon
    agent, nor for one whose mode was not read."""
    return _agent_of(show).get('mode') in ENDS

def controls(show):
    """The systemctl controls of an agent, from nobby show AGENT --json -> [Control(verb, unit, label)].
    A daemon agent: its service is started, stopped, restarted, enabled and disabled. Any other agent: each
    timer that starts it (`triggers`), or the timer whose file exists and is not started (`timer_not_started`),
    is enabled and disabled, when it is a unit client.systemctl() runs (agent-NAME.timer). A document of a nobby before 0.8.7 has neither key: a scheduled agent then has
    agent-NAME.timer. An agent with no timer, or whose mode or unit was not read, has none."""
    agent = _agent_of(show)
    unit, mode = agent.get('unit'), agent.get('mode')
    if not isinstance(unit, str) or not unit.endswith('.service'): return []
    if mode == 'daemon':
        return [Control('start', unit, 'Start'), Control('stop', unit, 'Stop'), Control('restart', unit, 'Restart'),
                Control('enable', unit, 'Enable and start'), Control('disable', unit, 'Disable and stop')]
    if mode not in ENDS: return []
    triggers = agent.get('triggers')
    timers = [t for t in triggers if isinstance(t, str) and client.UNIT.match(t) and t.endswith('.timer')] if isinstance(triggers, list) else None
    if timers is None: timers = [unit[:-len('.service')] + '.timer'] if mode == 'scheduled' else []
    idle = agent.get('timer_not_started')
    if not timers and isinstance(idle, str) and client.UNIT.match(idle.rsplit('/', 1)[-1]) and idle.endswith('.timer'): timers = [idle.rsplit('/', 1)[-1]]
    one = len(timers) == 1
    return [c for t in timers for c in (Control('enable', t, 'Enable its timer' if one else f'Enable {t}'), Control('disable', t, 'Disable its timer' if one else f'Disable {t}'))]
