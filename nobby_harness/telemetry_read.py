# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry list and show: what the telemetry proxy stored in the journal
(docs/design/telemetry-delivery.md). telemetry_cli.py dispatches the two subcommands here.

    nobby telemetry list [--since WHEN]                      each agent: its traces, how many failed, tokens, the last one
    nobby telemetry show AGENT [--since WHEN] [--json]       one agent's runs, and the spans of each

list is the first check: that telemetry arrives, which agents ran and which failed. show is one
agent's runs as they were sent. Neither aggregates anything else. Every span is in the journal
in full, with each attribute as a field, so any other question is answered with journalctl or a backend:

    journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout
    journalctl NOBBY_TRACE_ID=ID -o json

list counts traces, under the heading TRACES. A run of a scheduled agent's unit is one trace. A
daemon agent's unit runs once and sends a trace for each conversation or task, so the
number is not a count of runs. Below, "run" is one trace. Its agent is the name on its spans; a
run whose spans carry none is listed under "-". A run failed when a root span of it ended with an error status: a step that failed inside a
run that continued is shown as failed in show, and does not mark the run as failed. Tokens are summed
from the spans that are not the run span, so a total on the run span is not counted twice.

A model call can have two spans: the agent's own, and the one nobby-key-proxy.service sends for
the request (docs/design/proxy-spans.md). Two chat spans of one agent with the same
gen_ai.response.id are counted once: from the key proxy's span when it has token counts, else
from the first that has. An agent's chat span with no gen_ai.response.id is not counted when a
chat span of the key proxy for the same agent has the same token counts in and out and lies
within its time, NEAR seconds allowed at each end; each span of the key proxy is matched with
one span at most. Hermes Agent 0.23.5 gives its plugin no response ID. Any other chat span
with no gen_ai.response.id is counted.

The key proxy and the egress proxy send each request of a daemon agent as a trace of one
span. Such a trace is not a run: list does not count it under TRACES or FAILED and does count
its tokens, and show prints those spans after the traces, by run ID, the latest APART of them.
show --json returns them in the section proxy_spans, at most PROXY.

Only entries that journald attributes to nobby-telemetry-proxy.service are read.
A program that writes an entry with the same fields is not counted. The telemetry proxy stores
a span under an installed agent's name only when the sender's unit is that agent's
(docs/design/agent-identity.md); a process in no agent's unit can send a span under a name that
no installed agent has (docs/threat-model.md). A name or a message is printed without its
control characters. The spans that an agent cannot have sent are the run span, which a
process of the harness sends as root after the run (docs/design/run-span.md), and the spans of
nobby-key-proxy.service and nobby-host-proxy.service (docs/design/proxy-spans.md): show says
"sent by the harness" on the run span, "sent by the key proxy" and "sent by the egress proxy" on
theirs.

At most ENTRIES journal entries are read, the latest first: for list, of every agent; for show,
of the agent named, so that the entries of one agent do not displace another's. When there are
more, list and show say so, and what they print is of the latest ENTRIES entries.

show --json prints one JSON document (docs/design/desktop.md): the agent's traces, the latest
first, at most TRACES traces and SPANS spans, of the last 24 hours unless --since is given.
Each span has its provenance: harness for those spans, agent_unit for a span the telemetry
proxy received from a process in that agent's unit, unverified for any other. Of a span's
attributes it returns the keys in the design note and no other.

--since takes what journalctl takes: today (the default), yesterday, "2 days ago", a date.

The journal of the system is read by root and by members of the groups adm and
systemd-journal. Anyone else gets an error: an empty result is never printed as "nothing ran".

Exit status: 0 done, 1 the journal was not read, 2 the command line is wrong.
"""
import collections, datetime, json, os, re, shlex, subprocess, sys
from . import hosts_cli, journal, telemetry_proxy as tp, unit_file

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-telemetry-proxy.service'
FIELDS = ('NOBBY_TELEMETRY', 'NOBBY_AGENT', 'NOBBY_TRACE_ID', 'NOBBY_SPAN_ID', 'NOBBY_PARENT_SPAN_ID', 'NOBBY_SPAN_NAME',
          'NOBBY_START_NS', 'NOBBY_END_NS', 'NOBBY_STATUS', 'NOBBY_STATUS_MESSAGE', 'NOBBY_SOURCE', 'SPAN_GEN_AI_OPERATION_NAME',
          'SPAN_GEN_AI_USAGE_INPUT_TOKENS', 'SPAN_GEN_AI_USAGE_OUTPUT_TOKENS', 'SPAN_ERROR_TYPE', 'NOBBY_REJECTED_COUNT', 'NOBBY_UNIDENTIFIED_COUNT',
          'NOBBY_NOT_ADMITTED_COUNT',
          'NOBBY_UNIT', 'SPAN_PROCESS_EXIT_CODE', 'SPAN_NOBBY_MEMORY_PEAK', 'SPAN_NOBBY_CPU_TIME', 'SPAN_NOBBY_RESTARTS', 'SPAN_NOBBY_RUN_TRIGGER',
          'SPAN_GEN_AI_RESPONSE_ID', 'SPAN_SERVER_ADDRESS', 'SPAN_SERVER_PORT', 'SPAN_NOBBY_RUN_ID', 'SPAN_NOBBY_NETWORK_VERDICT', 'SPAN_URL_PATH', 'NOBBY_RUN_ID')
JOURNALS = journal.JOURNALS
ENTRIES = 50000                    # the journal entries read at most, the latest first
TRACES, SPANS = 100, 5000          # show --json: the traces returned at most, and the spans of all of them
PROXY = 500                        # show --json: the spans in proxy_spans at most, the latest; they are among the SPANS
APART = 50                         # show: the spans printed after the traces at most, the latest
NEAR = 2                           # seconds by which the key proxy's span of a call may begin before, or end after, the agent's span of it
RECENT = '24 hours ago'            # show --json: --since when none is given
NONE = '-'                         # how an agent with no name is printed, and selected
SHOWN = 120                        # the characters printed of a name or a message
DEEP = 20                          # the deepest indentation of a span under its ancestors
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


CANNOT = ('this user cannot read the journal of the system, where the spans are stored. Run it with sudo, '
          'or as a member of the group adm or systemd-journal.')


class Refused(Exception):
    """The journal was not read, and the message says why. code: permission_denied, invalid_since or command_failed."""
    def __init__(self, message, code='command_failed'):
        super().__init__(message); self.code = code


Read = collections.namedtuple('Read', 'stdout stderr returncode')

def _journalctl(since, agent=None, most=None):
    """The entries of the telemetry proxy since then, of one agent when one is named, as journalctl -o json prints them, in the order they were written:
    at most `most` + 1 of them, the latest. journalctl is read as a stream with --reverse and ended when that many lines
    were read, so the output of a journal with more entries is never held in memory."""
    most = ENTRIES if most is None else most
    match = [f'NOBBY_AGENT={agent}'] if agent and agent != NONE else []      # an entry with no agent name has no such field: all are read for "-"
    p = subprocess.Popen(['journalctl', '--no-pager', '--reverse', '-o', 'json', '--output-fields=' + ','.join(FIELDS), '--since', since,
                          f'_SYSTEMD_UNIT={UNIT}', 'SYSLOG_IDENTIFIER=nobby-telemetry', *match], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace')
    lines = []
    try:
        for line in p.stdout:
            lines.append(line)
            if len(lines) > most: break
        cut = len(lines) > most
        if cut: p.kill()
        err = '' if cut else p.stderr.read()
    finally:
        p.stdout.close(); p.stderr.close(); status = p.wait()
    return Read(''.join(reversed(lines)), err, 0 if cut else status)

DROPPED_ID = 'a596d6fe7bfa4994828e72309e95d61e'   # the MESSAGE_ID of journald's "Suppressed N messages from UNIT" entry
JOURNALD = 'systemd-journald.service'

def _journalctl_dropped(since):
    return subprocess.run(['journalctl', '--no-pager', '-o', 'json', '--output-fields=MESSAGE,N_DROPPED,OBJECT_SYSTEMD_UNIT', '--since', since,
                           f'MESSAGE_ID={DROPPED_ID}', f'_SYSTEMD_UNIT={JOURNALD}'], capture_output=True, text=True, errors='replace')

def dropped(since='today'):
    """The journal entries of the telemetry proxy that journald's rate limit suppressed since then: the sum of N_DROPPED over
    the entries journald itself wrote (MESSAGE_ID DROPPED_ID, _SYSTEMD_UNIT systemd-journald.service) that name UNIT. The
    telemetry proxy counts such a span as stored, because sendto() succeeded (issue #62). 0 when the journal cannot be read."""
    try: r = _journalctl_dropped(since)
    except OSError: return 0
    if r.returncode != 0: return 0
    total = 0
    for line in r.stdout.splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        if _text(e.get('OBJECT_SYSTEMD_UNIT')) != UNIT and not _text(e.get('MESSAGE')).endswith(f' from {UNIT}'): continue
        total += max(0, _whole(_text(e.get('N_DROPPED'))) or 0)
    return total

def _may():
    """Whether this user can read the system journal. journalctl does not always report when it
    cannot: a user with a user journal gets only that one, with no error."""
    return journal.readable(JOURNALS)

def _text(value):
    """A field as text. journalctl -o json gives a field that is not valid UTF-8 as an array of byte values, or as null."""
    if isinstance(value, str): return value
    if isinstance(value, list):
        try: return bytes(value).decode('utf-8', 'replace')
        except (TypeError, ValueError): return ''
    return ''

def _whole(value):
    try: return int(value)
    except (TypeError, ValueError): return None

def plain(text, most=SHOWN):
    """Text as it is printed: no control character, so a name cannot move the cursor or hide a line."""
    text = _CONTROL.sub('?', text)
    return text if len(text) <= most else text[:most - 3] + '...'

def entries(since='today', agent=None):
    """What the telemetry proxy wrote since then -> (spans, counts). A span is a dict of text; times are whole
    nanoseconds or None. counts: 'not-stored', the entries that reported a request that was not stored; 'rejected',
    the requests rejected for the agent name they state; 'unidentified', the requests refused because the unit of
    their sender was not determined; 'not-admitted', the connections closed on the Unix domain socket for the
    harness's own spans because their peer is neither UID 0 nor a unit that socket admits."""
    if not _may(): raise Refused(CANNOT, 'permission_denied')
    try: r = _journalctl(since, agent) if agent else _journalctl(since)
    except OSError as e: raise Refused(f'journalctl could not be run ({e.strerror})')
    if r.returncode != 0:
        said = (r.stderr or '').strip()
        raise Refused(f'journalctl did not read the journal: {plain(said.splitlines()[-1] if said else f"status {r.returncode}", 300)}',
                      'invalid_since' if 'parse timestamp' in said.lower() else 'command_failed')
    if 'not seeing messages from other users' in (r.stderr or ''): raise Refused(CANNOT, 'permission_denied')
    read = r.stdout.splitlines()
    # More than ENTRIES entries: the earliest one read is dropped, and counts says so. 'oldest' is then the time, in
    # nanoseconds, of the earliest entry kept: a span that began before it may have entries that were not read.
    spans, counts = [], {'not-stored': 0, 'rejected': 0, 'unidentified': 0, 'not-admitted': 0, 'truncated': len(read) > ENTRIES, 'oldest': None}
    if counts['truncated']: read = read[len(read) - ENTRIES:]
    for line in read:
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        if counts['truncated'] and counts['oldest'] is None:
            at = _whole(_text(e.get('__REALTIME_TIMESTAMP')))
            counts['oldest'] = at * 1000 if at is not None else None
        what = _text(e.get('NOBBY_TELEMETRY'))
        if what == 'not-stored': counts[what] += 1
        if what in ('rejected', 'unidentified', 'not-admitted'):
            counts[what] += max(0, _whole(_text(e.get(f'NOBBY_{what.upper().replace("-", "_")}_COUNT'))) or 0)
        if what != 'span' or not _text(e.get('NOBBY_TRACE_ID')): continue
        spans.append({'agent': _text(e.get('NOBBY_AGENT')), 'trace': _text(e.get('NOBBY_TRACE_ID')), 'id': _text(e.get('NOBBY_SPAN_ID')),
                      'parent': _text(e.get('NOBBY_PARENT_SPAN_ID')), 'name': _text(e.get('NOBBY_SPAN_NAME')),
                      'start': _whole(_text(e.get('NOBBY_START_NS'))), 'end': _whole(_text(e.get('NOBBY_END_NS'))),
                      'failed': _text(e.get('NOBBY_STATUS')) == 'error', 'status': _text(e.get('NOBBY_STATUS')),
                      'said': _text(e.get('NOBBY_STATUS_MESSAGE')) or _text(e.get('SPAN_ERROR_TYPE')),
                      'message': _text(e.get('NOBBY_STATUS_MESSAGE')), 'error_type': _text(e.get('SPAN_ERROR_TYPE')), 'unit': _text(e.get('NOBBY_UNIT')),
                      'exit_code': _whole(_text(e.get('SPAN_PROCESS_EXIT_CODE'))), 'memory_peak': _whole(_text(e.get('SPAN_NOBBY_MEMORY_PEAK'))),
                      'cpu_time': _text(e.get('SPAN_NOBBY_CPU_TIME')), 'restarts': _whole(_text(e.get('SPAN_NOBBY_RESTARTS'))),
                      'trigger': _text(e.get('SPAN_NOBBY_RUN_TRIGGER')), 'response_id': _text(e.get('SPAN_GEN_AI_RESPONSE_ID')),
                      'server_address': _text(e.get('SPAN_SERVER_ADDRESS')), 'server_port': _whole(_text(e.get('SPAN_SERVER_PORT'))),
                      # The run ID the telemetry proxy read from the kernel for the sender. A span the harness itself sent states its
                      # own in an attribute, and that one is used for it. What a span from an agent's process states about its run
                      # is not a run ID here: an entry of an agent with no NOBBY_RUN_ID has none.
                      'run_id': _text(e.get('NOBBY_RUN_ID')) or (_text(e.get('SPAN_NOBBY_RUN_ID')) if _text(e.get('NOBBY_SOURCE')) == tp.HARNESS else None),
                      'egress': bool(_text(e.get('SPAN_NOBBY_NETWORK_VERDICT'))), 'request': bool(_text(e.get('SPAN_URL_PATH'))),
                      'operation': _text(e.get('SPAN_GEN_AI_OPERATION_NAME')), 'harness': _text(e.get('NOBBY_SOURCE')) == tp.HARNESS,
                      'in': _whole(_text(e.get('SPAN_GEN_AI_USAGE_INPUT_TOKENS'))), 'out': _whole(_text(e.get('SPAN_GEN_AI_USAGE_OUTPUT_TOKENS')))})
    return spans, counts

def _twice(traces):
    """The chat spans whose tokens are not counted, because another span of the same call is -> the
    set of id() of those spans.

    By gen_ai.response.id: of the spans of one agent with one response ID, the one counted is the
    first the harness sent that has a token count, else the first that has one, else the first.

    Without it: a chat span that the harness did not send and that has no response ID is not
    counted when a chat span the harness sent for the same agent has the same token counts in
    and out, begins no more than NEAR seconds before it and ends no more than NEAR seconds after
    it, and is not already the span of a call by its response ID or by this rule."""
    same = {}
    for by_id in traces.values():
        for s in by_id.values():
            if s['operation'] == 'chat' and s.get('response_id'): same.setdefault((s['agent'], s['response_id']), []).append(s)
    def has(s): return s['in'] is not None or s['out'] is not None
    skip = set()
    for group in same.values():
        if len(group) < 2: continue
        keep = next((s for s in group if s['harness'] and has(s)), None) or next((s for s in group if has(s)), group[0])
        skip.update(id(s) for s in group if s is not keep)
    # Without a response ID. A span of the harness that an agent's span has the response ID of is that call's already.
    taken = {id(s) for group in same.values() if any(not o['harness'] for o in group) for s in group if s['harness']}
    theirs, ours = [], {}
    for by_id in traces.values():
        for s in by_id.values():
            if s['operation'] != 'chat' or s['in'] is None or s['out'] is None or s['start'] is None or s['end'] is None: continue
            if not s['harness'] and not s.get('response_id'): theirs.append(s)
            elif s['harness'] and id(s) not in taken: ours.setdefault((s['agent'], s['in'], s['out']), []).append(s)
    near = NEAR * 10**9
    for group in ours.values(): group.sort(key=lambda s: s['start'])
    for s in sorted(theirs, key=lambda s: s['start']):
        for o in ours.get((s['agent'], s['in'], s['out']), ()):
            if id(o) not in taken and o['start'] >= s['start'] - near and o['end'] <= s['end'] + near:
                taken.add(id(o)); skip.add(id(s)); break
    return skip

def runs(spans):
    """The spans as runs, the latest first. A run: its trace, agent, spans in the order they began,
    its root spans, start, end, whether it failed, its tokens in and out with each call counted
    once (`in`, `out`), the sums of what its own spans state (`sum_in`, `sum_out`), and `proxy`:
    it is one span that the key proxy or the egress proxy sent, and no run span.

    A run is the spans of one agent in one trace. A span's agent is NOBBY_AGENT, which for a
    sender in an agent unit is that unit's agent whatever the span states, so the spans one agent
    sends with the trace ID of another agent's run are a run of their own and are not in that
    run or its sums. A span with no agent is in the run of the one agent the trace has spans of,
    when it has spans of one only.

    Two spans of a run with one span ID: when one was sent by the harness (NOBBY_SOURCE) and the
    other was not, the harness's is the span of the run, whichever was stored first, and the run's
    `displaced` counts the other. The run span's IDs are the invocation ID and its first 16
    digits, which an agent knows, and the agent's span is stored first. Two of the same sender
    are one span sent twice: the first is kept and nothing is counted."""
    named_in = {}
    for s in spans:
        if s['agent']: named_in.setdefault(s['trace'], set()).add(s['agent'])
    traces, displaced = {}, {}
    for s in spans:
        those = named_in.get(s['trace'], ())
        key = (s['trace'], s['agent'] or (next(iter(those)) if len(those) == 1 else ''))
        t = traces.setdefault(key, {})
        had = t.get(s['id'])
        if had is None: t[s['id']] = s
        elif had['harness'] != s['harness']:
            if s['harness']: t[s['id']] = s
            displaced[key] = displaced.get(key, 0) + 1
    twice = _twice(traces)
    out = []
    for (trace, whose), by_id in traces.items():
        mine = sorted(by_id.values(), key=lambda s: (s['start'] is None, s['start'] or 0))
        top = [s for s in mine if not s['parent'] or s['parent'] not in by_id]
        # Spans whose parents form a cycle have no root span: the first of them is used as the root.
        under, reached = {}, set()
        for s in mine: under.setdefault(s['parent'], []).append(s['id'])
        def reach(first):
            todo = [first]
            while todo:
                i = todo.pop()
                if i not in reached: reached.add(i); todo += under.get(i, [])
        for s in top: reach(s['id'])
        for s in mine:
            if s['id'] not in reached: top.append(s); reach(s['id'])
        named = [s['agent'] for s in top + mine if s['agent']]
        starts, ends = [s['start'] for s in mine if s['start'] is not None], [s['end'] for s in mine if s['end'] is not None]
        counted = [s for s in mine if s['operation'] != 'invoke_agent' and id(s) not in twice]
        proxy = len(mine) == 1 and mine[0]['harness'] and mine[0]['operation'] != 'invoke_agent' and not mine[0]['name'].startswith('invoke_agent')
        out.append({'trace': trace, 'agent': named[0] if named else '', 'spans': mine, 'top': top, 'proxy': proxy, 'displaced': displaced.get((trace, whose), 0),
                    'start': min(starts) if starts else None, 'end': max(ends) if ends else None,
                    'failed': any(s['failed'] for s in top),
                    'in': sum(s['in'] or 0 for s in counted), 'out': sum(s['out'] or 0 for s in counted),
                    'sum_in': sum(s['in'] or 0 for s in mine if s['operation'] != 'invoke_agent'),
                    'sum_out': sum(s['out'] or 0 for s in mine if s['operation'] != 'invoke_agent')})
    return sorted(out, key=lambda r: r['end'] or r['start'] or 0, reverse=True)

def _clock(ns, now=None):
    """A time as the owner reads it: the hour and minute today, the date with it on another day."""
    if ns is None: return '?'
    try: at, now = datetime.datetime.fromtimestamp(ns / 1e9), now or datetime.datetime.now()
    except (OverflowError, ValueError, OSError): return '?'     # a time datetime cannot represent is printed as a span with no time is
    return at.strftime('%H:%M') if at.date() == now.date() else at.strftime('%Y-%m-%d %H:%M')

def _long(start, end):
    if start is None or end is None: return ''
    try: ms = max(0, end - start) / 1e6
    except OverflowError: return ''                             # a difference no float holds: no duration, as for a span with no time
    return f'{ms:.0f} ms' if ms < 1000 else f'{ms / 1000:.1f} s' if ms < 60000 else f'{ms / 60000:.1f} min' if ms < 3600000 else f'{ms / 3600000:.1f} h'

def _since(since): return 'Today.' if since == 'today' else f'Since {plain(since, 40)}.'

def _rest(out, since, counts=None):
    counts = counts or {}
    if counts.get('rejected'):
        print(f'Requests rejected for the agent name or an attribute of the harness they state: {counts["rejected"]:,}. The unit that sent each may not state it. The units and names: '
              f'journalctl NOBBY_TELEMETRY=rejected --since "{plain(since, 40)}"', file=out)
    if counts.get('unidentified'):
        print(f'Requests refused because the unit of their sender could not be determined: {counts["unidentified"]:,}: '
              f'journalctl NOBBY_TELEMETRY=unidentified --since "{plain(since, 40)}"', file=out)
    if counts.get('not-stored'):
        print(f'Some requests were not stored (protobuf, logs or metrics): journalctl NOBBY_TELEMETRY=not-stored --since "{plain(since, 40)}"', file=out)
    if counts.get('truncated'):
        print(f'The journal holds more than {ENTRIES:,} entries of {UNIT} for this time. The latest {ENTRIES:,} were read: '
              f'what is printed here is of those. A later --since reads fewer.', file=out)
    lost = dropped(since)
    if lost:
        print(f'journald\'s rate limit suppressed {lost:,} journal entries of {UNIT}. The spans in them are not stored and are not listed here: '
              f'journalctl MESSAGE_ID={DROPPED_ID} OBJECT_SYSTEMD_UNIT={UNIT} --since "{plain(since, 40)}"', file=out)
    if not hosts_cli._active(UNIT):
        print(f'The telemetry proxy is not running, so nothing is stored now. See: systemctl status {UNIT}', file=out)

def listing(out, since='today'):
    spans, counts = entries(since)
    agents = {}
    for r in runs(spans):
        a = agents.setdefault(r['agent'] or NONE, {'runs': 0, 'failed': 0, 'in': 0, 'out': 0, 'last': None})
        if not r['proxy']: a['runs'] += 1; a['failed'] += r['failed']    # one span of the key proxy or the egress proxy is no trace of the agent's
        a['in'] += r['in']; a['out'] += r['out']
        a['last'] = max(a['last'] or 0, r['end'] or r['start'] or 0) or None
    if not agents:
        print(f'No agent sent a span. {_since(since)}', file=out)
    else:
        wide = max(5, *(len(plain(n, 40)) for n in agents))
        print(f'{"AGENT":<{wide}}  {"TRACES":>6}  {"FAILED":>6}  {"TOKENS IN":>10}  {"TOKENS OUT":>10}  LAST', file=out)
        for n in sorted(agents, key=lambda n: (n == NONE, n)):
            a = agents[n]
            print(f'{plain(n, 40):<{wide}}  {a["runs"]:>6}  {a["failed"]:>6}  {a["in"]:>10,}  {a["out"]:>10,}  {_clock(a["last"])}', file=out)
        print(f'{_since(since)} One agent\'s traces: nobby telemetry show AGENT', file=out)
    _rest(out, since, counts)
    return 0

SENT_BY = {'run_span': 'sent by the harness', 'key_proxy': 'sent by the key proxy', 'egress_proxy': 'sent by the egress proxy', None: 'sent by the harness'}

def sender(span):
    """Which component of the harness sent a span with nobby.source=harness: run_span for libexec/run-span,
    key_proxy for nobby-key-proxy.service, egress_proxy for nobby-host-proxy.service. None for a span the harness
    did not send, and for one of the harness that is none of the three. Only the harness can send the attributes
    this reads on such a span (docs/design/proxy-spans.md)."""
    if not span['harness']: return None
    if span['operation'] == 'invoke_agent': return 'run_span'
    if span.get('egress'): return 'egress_proxy'
    if span.get('request'): return 'key_proxy'
    return None

def provenance(span):
    """Who sent a span, as the telemetry proxy recorded it: harness, agent_unit or unverified."""
    return 'harness' if span['harness'] else 'agent_unit' if span['unit'] else 'unverified'

def _ms(text):
    """Seconds as decimal text -> whole milliseconds, or None."""
    try: return round(float(text) * 1000)
    except (TypeError, ValueError): return None

def document(agent, since=RECENT):
    """The section "traces" of nobby telemetry show AGENT --json. Refused when the journal was not read."""
    return sections(agent, since)[0]

def sections(agent, since=RECENT):
    """The sections of nobby telemetry show AGENT --json -> (traces, proxy_spans, totals). totals: the agent's
    tokens for the time read, each model call counted once, as nobby telemetry list prints them; it is of every
    entry read, not only of the traces and spans returned. Refused when the journal was not read."""
    from . import json_document as jd
    spans, counts = entries(since, agent)
    mine = [r for r in runs(spans) if (r['agent'] or NONE) == agent]
    totals = jd.ok(since=since, tokens_in=sum(r['in'] for r in mine), tokens_out=sum(r['out'] for r in mine), truncated=bool(counts['truncated']))
    apart, mine = [r for r in mine if r['proxy']], [r for r in mine if not r['proxy']]
    more = len(apart) > PROXY
    apart = apart[:PROXY]
    limit = 'entries' if counts['truncated'] else None
    if counts['truncated'] and counts['oldest'] is not None:
        # A trace is returned whole or not at all: one with no root span read, or whose root span began before the
        # earliest entry read, may have spans that were not read.
        mine = [r for r in mine if any(not s['parent'] and s['start'] is not None and s['start'] >= counts['oldest'] for s in r['spans'])]
    if len(mine) > TRACES: mine, limit = mine[:TRACES], limit or 'traces'
    while len(mine) > 1 and sum(len(r['spans']) for r in mine) > SPANS - len(apart): mine, limit = mine[:-1], 'entries' if counts['truncated'] else 'spans'
    # One trace is left and it alone has more spans than the limit: the oldest traces could be dropped whole, this
    # one cannot. Its latest spans are returned, with the run span the harness sent and the first root span, and
    # the trace states how many were left out. Through release 0.8.5 it was returned whole, whatever its size.
    left = 0
    most = max(1, SPANS - len(apart))
    if mine and len(mine[0]['spans']) > most:
        r = mine[0]
        first = [s for s in r['spans'] if s['harness'] and s['operation'] == 'invoke_agent'][:1] + r['top'][:1]
        kept = {id(s) for s in first}
        for s in reversed(r['spans']):                         # the spans are in the order of their start: the latest first here
            if len(kept) >= most: break
            kept.add(id(s))
        left = len(r['spans']) - len(kept)
        mine = [dict(r, spans=[s for s in r['spans'] if id(s) in kept])]
        limit = 'entries' if counts['truncated'] else 'spans'
    def one(s):
        run = None
        if s['harness'] and s['operation'] == 'invoke_agent':
            run = {'exit_code': s['exit_code'], 'result': jd.plain(s['error_type']) or 'success', 'memory_peak': s['memory_peak'], 'cpu_time': _ms(s['cpu_time']),
                   'restarts': s['restarts'], 'trigger': jd.plain(s['trigger']) or None}
        return {'span_id': jd.plain(s['id'], 32), 'parent_span_id': jd.plain(s['parent'], 32) or None, 'name': jd.plain(s['name']),
                'started': jd.when_ns(s['start']), 'ended': jd.when_ns(s['end']), 'status': s['status'] if s['status'] in ('ok', 'error', 'unset') else 'unset',
                'message': jd.plain(s['message']) or None, 'operation': jd.plain(s['operation']) or None, 'error_type': jd.plain(s['error_type']) or None,
                'tokens_in': s['in'], 'tokens_out': s['out'], 'provenance': provenance(s), 'sender': sender(s), 'run': run,
                'server_address': jd.plain(s['server_address']) or None, 'server_port': s['server_port'], 'run_id': jd.plain(s['run_id'], 32) or None}
    traces = [{'trace_id': jd.plain(r['trace'], 32), 'started': jd.when_ns(r['start']), 'ended': jd.when_ns(r['end']),
               'duration': None if r['start'] is None or r['end'] is None else max(0, r['end'] - r['start']) // 1000000,
               'failed': r['failed'], 'tokens_in': r['sum_in'], 'tokens_out': r['sum_out'], 'displaced': r['displaced'],
               'spans_left_out': left if n == 0 else 0, 'spans': [one(s) for s in r['spans']]} for n, r in enumerate(mine)]
    return (jd.ok(since=since, truncated=limit is not None, limit=limit, traces=traces),
            jd.ok(truncated=more, spans=[{'trace_id': jd.plain(r['trace'], 32), **one(r['spans'][0])} for r in apart]), totals)

def show_json(agent, out, err, since=RECENT):
    from . import json_document as jd
    try: section, proxy, totals = sections(agent, since)
    except Refused as e:
        if e.code == 'invalid_since': return jd.write(out, jd.error('telemetry show', 'invalid_since', f'nobby telemetry show: {e}'), err)
        section, proxy = jd.unavailable(e.code, 'since', 'truncated', 'limit', 'traces'), jd.unavailable(e.code, 'truncated', 'spans')
        totals = jd.unavailable(e.code, 'since', 'tokens_in', 'tokens_out', 'truncated')
    return jd.write(out, jd.document('telemetry show', {'telemetry_proxy': proxy_state(), 'totals': totals, 'traces': section, 'proxy_spans': proxy}))

def proxy_state():
    """The section "telemetry_proxy" of nobby telemetry show AGENT --json: whether a span sent now is stored.
    An empty "traces" states what the journal holds, and not why: this section states whether the telemetry
    proxy runs, and when it does not, whether another program listens on its port.

        unit            nobby-telemetry-proxy.service
        active_state    ActiveState as systemd reports it: active, inactive, failed, ...
        port            the TCP port agents send to
        port_listening  true, false, or null when the telemetry proxy is active: whether a program listens on the port
        port_held_by    the name of that program as ss prints it; null when none listens or this user cannot see its name

    unavailable, command_failed, when systemd did not answer."""
    from . import json_document as jd
    state = hosts_cli._property(UNIT, 'ActiveState')
    if not state: return jd.unavailable('command_failed', 'unit', 'active_state', 'port', 'port_listening', 'port_held_by')
    held = '' if state == 'active' else _holder()
    return jd.ok(unit=UNIT, active_state=jd.plain(state), port=tp.PORT, port_listening=None if state == 'active' else bool(held),
                 port_held_by=jd.plain(held) if held and held != UNSEEN else None)

def _named(s):
    """A span's name as show prints it. A span the egress proxy sent has its host and port after the name."""
    name = plain(s['name']) or '(no name)'
    if s['harness'] and not s['operation'] and s.get('server_address'):
        name += ' ' + plain(s['server_address'], 80) + (f':{s["server_port"]}' if s.get('server_port') is not None else '')
    return name

def _said(s):
    """What show prints after a span's name -> the parts."""
    parts = [_long(s['start'], s['end'])]
    if s['in'] is not None or s['out'] is not None: parts.append(f'{s["in"] or 0:,} in, {s["out"] or 0:,} out')
    if s['failed']: parts.append('failed' + (f': {plain(s["said"])}' if s['said'] else ''))
    if s['harness']: parts.append(SENT_BY[sender(s)])
    return [p for p in parts if p]

def show(agent, out, since='today'):
    spans, shown = entries(since, agent)
    mine = [r for r in runs(spans) if (r['agent'] or NONE) == agent]
    apart, mine = [r['spans'][0] for r in mine if r['proxy']], [r for r in mine if not r['proxy']]
    if not mine and not apart:
        print(f'No run of "{plain(agent, 40)}" sent a span. {_since(since)} Every agent that did: nobby telemetry list', file=out)
    for r in mine:
        print(f'{_clock(r["start"])}  {"failed" if r["failed"] else "ok":<6}  {_long(r["start"], r["end"]) or "?":>8}  trace {plain(r["trace"], 32)}', file=out)
        under = {}
        ids = {s['id'] for s in r['spans']}
        for s in r['spans']:
            if s['parent'] and s['parent'] in ids: under.setdefault(s['parent'], []).append(s)
        printed, todo = set(), [(s, 0) for s in reversed(r['top'])]
        while todo:                                                 # iterative, not recursive: spans can be nested to any depth
            s, depth = todo.pop()
            if s['id'] in printed: continue                         # a span that is its own parent, or a cycle
            printed.add(s['id'])
            parts = _said(s)
            print(f'  {"  " * min(depth, DEEP)}{_named(s)}' + ('    ' + '    '.join(parts) if parts else ''), file=out)
            todo += [(c, depth + 1) for c in reversed(under.get(s['id'], []))]
        if r['displaced']:
            print(f'  Not shown: {r["displaced"]} span{"" if r["displaced"] == 1 else "s"} that the agent\'s own process sent with the span ID of a span the harness sent. '
                  f'The harness\'s is shown. Both are stored: journalctl NOBBY_TRACE_ID={plain(r["trace"], 32)}', file=out)
    if apart:
        # One span of the key proxy or the egress proxy with no other span in its trace: a request of a daemon agent.
        print('Requests the key proxy and the egress proxy served, each a trace of one span, by run ID:', file=out)
        by_run = {}
        for s in apart[:APART]: by_run.setdefault(s['run_id'], []).append(s)       # the latest first, and so each run's
        for run, those in by_run.items():
            print(f'  run {plain(run, 32) or "?"}', file=out)
            for s in those: print(f'    {_clock(s["start"])}  {_named(s)}' + ''.join('    ' + p for p in _said(s)), file=out)
        if len(apart) > APART:
            print(f'  {len(apart) - APART:,} earlier ones are not printed. All of them: journalctl NOBBY_TELEMETRY=span NOBBY_SOURCE=harness '
                  f'NOBBY_AGENT={plain(agent, 40)} --since "{plain(since, 40)}"', file=out)
    _rest(out, since, {'truncated': shown.get('truncated')})
    return 0

UNSEEN = 'a program whose name this user cannot see'

def _holder():
    """The program that listens on the telemetry proxy's port, as ss names it. '' when none is seen."""
    try: r = subprocess.run(['ss', '-H', '-ltnp', f'sport = :{tp.PORT}'], capture_output=True, text=True, errors='replace')
    except OSError: return ''
    if r.returncode != 0 or not r.stdout.strip(): return ''
    m = re.search(r'users:\(\("([^"]+)"', r.stdout)
    return plain(m.group(1), 40) if m else UNSEEN

ENDPOINTS = ('NOBBY_OTEL_ENDPOINT', 'OTEL_EXPORTER_OTLP_TRACES_ENDPOINT', 'OTEL_EXPORTER_OTLP_ENDPOINT')
LOCAL = ('http://127.0.0.1:4318', 'http://localhost:4318')     # the telemetry proxy's own address

def _environment(units=None):
    """Each variable in the Environment= lines of agent-NAME.service and of the drop-ins in agent-NAME.service.d, in the
    order systemd reads them -> [(agent, variable, value)]."""
    units = units or hosts_cli._units()
    found = []
    try: names = unit_file.names(units)
    except OSError: return found
    for agent in names:
        files = [unit_file.find(agent, units)] + unit_file.dropins(agent, units)
        for path in files:
            try:
                with open(path, errors='replace') as h: lines = h.read().splitlines()
            except OSError: continue
            for line in lines:
                line = line.strip()
                if not line.startswith('Environment='): continue
                try: words = shlex.split(line[len('Environment='):])
                except ValueError: continue
                for word in words:
                    key, _, value = word.partition('=')
                    found.append((agent, key, value))
    return found

SENT = {'off': 'none', 'harness': 'harness'}           # the value of NOBBY_OTEL -> which spans are sent; any other value: all
SPANS_SAID = {'none': 'no span about this agent is sent: not by its own process, not the run span, and not by the key proxy or the egress proxy',
              'harness': 'the harness sends the run span and the spans of the key proxy and the egress proxy; nobby_harness.otel and nobby-agent '
                         'in the agent\'s own process send none'}

def spans_of(agent, units=None):
    """Which spans are sent for one agent, from NOBBY_OTEL in the Environment= lines of its unit file and its drop-ins
    -> (state, path). state: 'all', 'harness' (NOBBY_OTEL=harness) or 'none' (NOBBY_OTEL=off). path: the file whose
    assignment takes effect, None for 'all' with no assignment. The last assignment takes effect, and an empty
    Environment= removes the earlier ones, as systemd applies them. EnvironmentFile= is not read. Never raises:
    a file that cannot be read assigns nothing."""
    units = units or hosts_cli._units()
    value, where = None, None
    try: files = [unit_file.find(agent, units)] + unit_file.dropins(agent, units)
    except OSError: files = []
    for path in files:
        try:
            with open(path, errors='replace') as h: lines = h.read().splitlines()
        except (OSError, TypeError): continue
        for line in lines:
            line = line.strip()
            if not line.startswith('Environment='): continue
            if not line[len('Environment='):].strip(): value, where = None, None; continue
            try: words = shlex.split(line[len('Environment='):])
            except ValueError: continue
            for word in words:
                key, _, given = word.partition('=')
                if key == 'NOBBY_OTEL': value, where = given, path
    return SENT.get(value, 'all'), where

def limited_spans(units=None):
    """Each agent whose unit limits its spans -> [(agent, state, path)], state 'harness' or 'none'."""
    units = units or hosts_cli._units()
    try: names = unit_file.names(units)
    except OSError: return []
    return [(agent, state, path) for agent in names for state, path in [spans_of(agent, units)] if state != 'all']

def own_endpoints(units=None):
    """The agent units that set an OTLP endpoint of their own -> [(agent, variable)]. The spans of such an agent's own
    process go to that address, and its run span goes to the telemetry proxy, so the trace at that address has no root
    span (issue #61). A value that is the telemetry proxy's own address is not listed."""
    found = []
    for agent, key, value in _environment(units):
        if key in ENDPOINTS and value and not value.startswith(LOCAL) and (agent, key) not in found: found.append((agent, key))
    return found

def other_names(units=None):
    """The agent units whose NOBBY_AGENT is not the NAME of the unit -> [(agent, value)], with the value systemd
    uses, the last one set. The agent's own process sends that value as gen_ai.agent.name, and the telemetry proxy
    rejects a request from agent-NAME.service that states any name but NAME (docs/design/agent-identity.md)."""
    last = {}
    for agent, key, value in _environment(units):
        if key == 'NOBBY_AGENT': last[agent] = value
    return [(agent, value) for agent, value in sorted(last.items()) if value != agent]

def check(out):
    """The telemetry lines of nobby check -> 0 when nothing is wrong, 1 when the telemetry proxy should run and does not,
    or when an agent unit sets a NOBBY_AGENT that is not its own NAME. An agent unit that sets an OTLP endpoint of its
    own is named, and does not change the status."""
    status = _check_proxy(out)
    for agent, value in other_names():
        status = 1
        print(f'agent "{plain(agent, 40)}": its unit sets NOBBY_AGENT={plain(value, 40)}. Its own process sends that as gen_ai.agent.name, and the '
              f'telemetry proxy rejects a request from agent-{plain(agent, 40)}.service that states any name but "{plain(agent, 40)}", so those spans '
              f'are not stored. Set Environment=NOBBY_AGENT={plain(agent, 40)} in the unit, or remove the line.', file=out)
    for agent, variable in own_endpoints():
        print(f'agent "{plain(agent, 40)}": its unit sets {variable}. The spans of its own process are sent to that address and its run span '
              f'is sent to the telemetry proxy, so the trace at that address has no root span. To send every span to another address, '
              f'remove the variable from the unit and run: sudo nobby telemetry export NAME --address URL', file=out)
    for agent, state, path in limited_spans():
        print(f'agent "{plain(agent, 40)}": {path} sets NOBBY_OTEL={"off" if state == "none" else "harness"}, so {SPANS_SAID[state]}. '
              + ('nobby telemetry list and a backend do not have it. ' if state == 'none' else '')
              + 'To send every span, remove the assignment.', file=out)
    return status

def _rest_today(out, counts):
    """The lines of nobby check for today's requests that the telemetry proxy rejected or refused. They do not change the status."""
    if counts.get('rejected'):
        print(f'requests the telemetry proxy rejected today for the agent name or an attribute of the harness they state: {counts["rejected"]:,}. The unit that sent each may not '
              f'state it. The units and names: journalctl NOBBY_TELEMETRY=rejected --since today', file=out)
    if counts.get('unidentified'):
        print(f'requests the telemetry proxy refused today because the unit of their sender could not be determined: {counts["unidentified"]:,}. '
              f'The reason: journalctl NOBBY_TELEMETRY=unidentified --since today', file=out)
    if counts.get('not-admitted'):
        print(f'connections the telemetry proxy closed today on {tp.SOCKET}: {counts["not-admitted"]:,}. That socket admits root, {" and ".join(tp.ADMITTED)}. '
              f'Any process on this machine can connect to it and cause such an entry: journalctl NOBBY_TELEMETRY=not-admitted --since today', file=out)

def _check_proxy(out):
    """The line for the telemetry proxy -> 0 when nothing is wrong, 1 when the telemetry proxy should run and does not."""
    from . import telemetry_export
    if hosts_cli._active(UNIT):
        counts = {}
        try: spans, counts = entries('today'); kept = f'{len(spans)} span{"" if len(spans) == 1 else "s"} stored today'
        except Refused: kept = 'this user cannot read the journal, so its spans are not counted'
        try: name, _ = telemetry_export.named()
        except Exception as e:
            print(f'the telemetry proxy is running, {kept}; its settings cannot be parsed, so nothing is exported: {e}', file=out); return 1
        lost = dropped('today')
        try: host = bool(name) and telemetry_export.host_named()
        except Exception: host = False
        print(f'the telemetry proxy is running, {kept}; ' + (f'telemetry is exported to "{name}"' + (', with this machine\'s host name as host.name' if host else ', without host.name') if name else 'nothing is exported')
              + (f'; journald\'s rate limit suppressed {lost:,} of its journal entries today, and the spans in them are not stored' if lost else ''), file=out)
        _rest_today(out, counts)
        return 0
    holder = _holder()
    if holder:
        print(f'the telemetry proxy is not running: port {tp.PORT} is held by {holder}, which receives what agents send. '
              f'The harness stores nothing, and nobby telemetry list shows nothing.', file=out)
        return 0
    if hosts_cli._property(UNIT, 'UnitFileState') in ('disabled', 'masked'):
        print(f'the telemetry proxy is turned off, and nothing listens on port {tp.PORT}: every span agents send is dropped', file=out)
        return 0
    print(f'the telemetry proxy is not running, and nothing listens on port {tp.PORT}: every span agents send is dropped. '
          f'See: systemctl status {UNIT}', file=out)
    return 1

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    rest, since = list(argv), None
    as_json = '--json' in rest
    rest = [w for w in rest if w != '--json']
    if '--since' in rest:
        i = rest.index('--since')
        if i + 1 >= len(rest) or not rest[i + 1].strip() or rest[i + 1].startswith('-'): return usage()
        since = rest[i + 1]; del rest[i:i + 2]
    if not rest or rest[0] not in ('list', 'show'): return usage()
    words = rest[1:]
    if any(w.startswith('-') and w != NONE for w in words): return usage()
    if (rest[0] == 'list' and (words or as_json)) or (rest[0] == 'show' and len(words) != 1): return usage()
    if as_json: return show_json(words[0], out, err, since or RECENT)
    since = since or 'today'
    try: return listing(out, since) if rest[0] == 'list' else show(words[0], out, since)
    except Refused as e:
        print(f'nobby telemetry {rest[0]}: {e}', file=err); return 1
