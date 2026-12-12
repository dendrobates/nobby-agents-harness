# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry list and show: what the telemetry proxy stored in the journal
(docs/design/telemetry-delivery.md). telemetry_cli.py dispatches the two subcommands here.

    nobby telemetry list [--since WHEN]                      each agent: its traces, how many failed, tokens, the last one
    nobby telemetry show AGENT [--since WHEN]                one agent's runs, and the spans of each

list is the first check: that telemetry arrives, which agents ran and which failed. show is one
agent's runs as they were sent. Neither aggregates anything else. Every span is in the journal
in full, with each attribute as a field, so any other question is answered with journalctl or a backend:

    journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout
    journalctl NOBBY_TRACE_ID=ID -o json

list counts traces, under the heading TRACES. A run of a scheduled agent's unit is one trace. A
long-running agent's unit runs once and sends a trace for each conversation or task, so the
number is not a count of runs. Below, "run" is one trace. Its agent is the name on its spans; a
run whose spans carry none is listed under "-". A run failed when a root span of it ended with an error status: a step that failed inside a
run that continued is shown as failed in show, and does not mark the run as failed. Tokens are summed
from the spans that are not the run span, so a total on the run span is not counted twice.

Only entries that journald attributes to nobby-telemetry-proxy.service are read.
A program that writes an entry with the same fields is not counted. What the telemetry proxy
received is read as received: any program on this machine can send a span under any agent's
name (docs/threat-model.md). A name or a message is printed without its control characters.
The one span that an agent cannot have sent is the run span, which a process of the harness
sends as root after the run (docs/design/run-span.md): show says "sent by the harness" on it.

--since takes what journalctl takes: today (the default), yesterday, "2 days ago", a date.

The journal of the system is read by root and by members of the groups adm and
systemd-journal. Anyone else gets an error: an empty result is never printed as "nothing ran".

Exit status: 0 done, 1 the journal was not read, 2 the command line is wrong.
"""
import datetime, json, os, re, shlex, subprocess, sys
from . import hosts_cli, telemetry_proxy as tp

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-telemetry-proxy.service'
FIELDS = ('NOBBY_TELEMETRY', 'NOBBY_AGENT', 'NOBBY_TRACE_ID', 'NOBBY_SPAN_ID', 'NOBBY_PARENT_SPAN_ID', 'NOBBY_SPAN_NAME',
          'NOBBY_START_NS', 'NOBBY_END_NS', 'NOBBY_STATUS', 'NOBBY_STATUS_MESSAGE', 'NOBBY_SOURCE', 'SPAN_GEN_AI_OPERATION_NAME',
          'SPAN_GEN_AI_USAGE_INPUT_TOKENS', 'SPAN_GEN_AI_USAGE_OUTPUT_TOKENS', 'SPAN_ERROR_TYPE', 'NOBBY_REJECTED_COUNT', 'NOBBY_UNIDENTIFIED_COUNT')
JOURNALS = ('/var/log/journal', '/run/log/journal')     # where journald stores the system journal, one directory per machine ID
NONE = '-'                         # how an agent with no name is printed, and selected
SHOWN = 120                        # the characters printed of a name or a message
DEEP = 20                          # the deepest indentation of a span under its ancestors
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


CANNOT = ('this user cannot read the journal of the system, where the spans are stored. Run it with sudo, '
          'or as a member of the group adm or systemd-journal.')


class Refused(Exception):
    """The journal was not read, and the message says why."""


def _journalctl(since):
    return subprocess.run(['journalctl', '--no-pager', '-o', 'json', '--output-fields=' + ','.join(FIELDS), '--since', since,
                           f'_SYSTEMD_UNIT={UNIT}', 'SYSLOG_IDENTIFIER=nobby-telemetry'], capture_output=True, text=True, errors='replace')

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
    if os.geteuid() == 0: return True
    for top in JOURNALS:
        try: machines = os.listdir(top)
        except OSError: continue
        if any(os.access(os.path.join(top, m, 'system.journal'), os.R_OK) for m in machines): return True
    return False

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

def entries(since='today'):
    """What the telemetry proxy wrote since then -> (spans, counts). A span is a dict of text; times are whole
    nanoseconds or None. counts: 'not-stored', the entries that reported a request that was not stored; 'rejected',
    the requests rejected for the agent name they state; 'unidentified', the requests refused because the unit of
    their sender was not determined."""
    if not _may(): raise Refused(CANNOT)
    try: r = _journalctl(since)
    except OSError as e: raise Refused(f'journalctl could not be run ({e.strerror})')
    if r.returncode != 0:
        raise Refused(f'journalctl did not read the journal: {plain((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else f"status {r.returncode}", 300)}')
    if 'not seeing messages from other users' in (r.stderr or ''): raise Refused(CANNOT)
    spans, counts = [], {'not-stored': 0, 'rejected': 0, 'unidentified': 0}
    for line in r.stdout.splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        what = _text(e.get('NOBBY_TELEMETRY'))
        if what == 'not-stored': counts[what] += 1
        if what in ('rejected', 'unidentified'): counts[what] += max(0, _whole(_text(e.get(f'NOBBY_{what.upper()}_COUNT'))) or 0)
        if what != 'span' or not _text(e.get('NOBBY_TRACE_ID')): continue
        spans.append({'agent': _text(e.get('NOBBY_AGENT')), 'trace': _text(e.get('NOBBY_TRACE_ID')), 'id': _text(e.get('NOBBY_SPAN_ID')),
                      'parent': _text(e.get('NOBBY_PARENT_SPAN_ID')), 'name': _text(e.get('NOBBY_SPAN_NAME')),
                      'start': _whole(_text(e.get('NOBBY_START_NS'))), 'end': _whole(_text(e.get('NOBBY_END_NS'))),
                      'failed': _text(e.get('NOBBY_STATUS')) == 'error',
                      'said': _text(e.get('NOBBY_STATUS_MESSAGE')) or _text(e.get('SPAN_ERROR_TYPE')),
                      'operation': _text(e.get('SPAN_GEN_AI_OPERATION_NAME')), 'harness': _text(e.get('NOBBY_SOURCE')) == tp.HARNESS,
                      'in': _whole(_text(e.get('SPAN_GEN_AI_USAGE_INPUT_TOKENS'))), 'out': _whole(_text(e.get('SPAN_GEN_AI_USAGE_OUTPUT_TOKENS')))})
    return spans, counts

def runs(spans):
    """The spans as runs, the latest first. A run: its trace, agent, spans in the order they began,
    its root spans, start, end, whether it failed, and its tokens in and out."""
    traces = {}
    for s in spans:
        t = traces.setdefault(s['trace'], {})
        t.setdefault(s['id'], s)                                   # a span sent twice is one span: the first is kept
    out = []
    for trace, by_id in traces.items():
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
        counted = [s for s in mine if s['operation'] != 'invoke_agent']
        out.append({'trace': trace, 'agent': named[0] if named else '', 'spans': mine, 'top': top,
                    'start': min(starts) if starts else None, 'end': max(ends) if ends else None,
                    'failed': any(s['failed'] for s in top),
                    'in': sum(s['in'] or 0 for s in counted), 'out': sum(s['out'] or 0 for s in counted)})
    return sorted(out, key=lambda r: r['end'] or r['start'] or 0, reverse=True)

def _clock(ns, now=None):
    """A time as the owner reads it: the hour and minute today, the date with it on another day."""
    if ns is None: return '?'
    at, now = datetime.datetime.fromtimestamp(ns / 1e9), now or datetime.datetime.now()
    return at.strftime('%H:%M') if at.date() == now.date() else at.strftime('%Y-%m-%d %H:%M')

def _long(start, end):
    if start is None or end is None: return ''
    ms = max(0, end - start) / 1e6
    return f'{ms:.0f} ms' if ms < 1000 else f'{ms / 1000:.1f} s' if ms < 60000 else f'{ms / 60000:.1f} min' if ms < 3600000 else f'{ms / 3600000:.1f} h'

def _since(since): return 'Today.' if since == 'today' else f'Since {plain(since, 40)}.'

def _rest(out, since, counts=None):
    counts = counts or {}
    if counts.get('rejected'):
        print(f'Requests rejected for the agent name they state: {counts["rejected"]:,}. The unit that sent each may not state that name. The units and names: '
              f'journalctl NOBBY_TELEMETRY=rejected --since "{plain(since, 40)}"', file=out)
    if counts.get('unidentified'):
        print(f'Requests refused because the unit of their sender could not be determined: {counts["unidentified"]:,}: '
              f'journalctl NOBBY_TELEMETRY=unidentified --since "{plain(since, 40)}"', file=out)
    if counts.get('not-stored'):
        print(f'Some requests were not stored (protobuf, logs or metrics): journalctl NOBBY_TELEMETRY=not-stored --since "{plain(since, 40)}"', file=out)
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
        a['runs'] += 1; a['failed'] += r['failed']; a['in'] += r['in']; a['out'] += r['out']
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

def show(agent, out, since='today'):
    spans, _ = entries(since)
    mine = [r for r in runs(spans) if (r['agent'] or NONE) == agent]
    if not mine:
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
            parts = [_long(s['start'], s['end'])]
            if s['in'] is not None or s['out'] is not None: parts.append(f'{s["in"] or 0:,} in, {s["out"] or 0:,} out')
            if s['failed']: parts.append('failed' + (f': {plain(s["said"])}' if s['said'] else ''))
            if s['harness']: parts.append('sent by the harness')
            print(f'  {"  " * min(depth, DEEP)}{plain(s["name"]) or "(no name)"}' + ('    ' + '    '.join(p for p in parts if p) if any(parts) else ''), file=out)
            todo += [(c, depth + 1) for c in reversed(under.get(s['id'], []))]
    _rest(out, since)
    return 0

def _holder():
    """The program that listens on the telemetry proxy's port, as ss names it. '' when none is seen."""
    try: r = subprocess.run(['ss', '-H', '-ltnp', f'sport = :{tp.PORT}'], capture_output=True, text=True, errors='replace')
    except OSError: return ''
    if r.returncode != 0 or not r.stdout.strip(): return ''
    m = re.search(r'users:\(\("([^"]+)"', r.stdout)
    return plain(m.group(1), 40) if m else 'a program whose name this user cannot see'

ENDPOINTS = ('NOBBY_OTEL_ENDPOINT', 'OTEL_EXPORTER_OTLP_TRACES_ENDPOINT', 'OTEL_EXPORTER_OTLP_ENDPOINT')
LOCAL = ('http://127.0.0.1:4318', 'http://localhost:4318')     # the telemetry proxy's own address

def _environment(units=None):
    """Each variable in the Environment= lines of agent-NAME.service and of the drop-ins in agent-NAME.service.d, in the
    order systemd reads them -> [(agent, variable, value)]."""
    units = units or hosts_cli._units()
    found = []
    try: names = sorted(f for f in os.listdir(units) if f.startswith('agent-') and f.endswith('.service'))
    except OSError: return found
    for f in names:
        agent, files = f[len('agent-'):-len('.service')], [os.path.join(units, f)]
        try: files += sorted(os.path.join(units, f + '.d', d) for d in os.listdir(os.path.join(units, f + '.d')) if d.endswith('.conf'))
        except OSError: pass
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
    return status

def _rest_today(out, counts):
    """The lines of nobby check for today's requests that the telemetry proxy rejected or refused. They do not change the status."""
    if counts.get('rejected'):
        print(f'requests the telemetry proxy rejected today for the agent name they state: {counts["rejected"]:,}. The unit that sent each may not '
              f'state that name. The units and names: journalctl NOBBY_TELEMETRY=rejected --since today', file=out)
    if counts.get('unidentified'):
        print(f'requests the telemetry proxy refused today because the unit of their sender could not be determined: {counts["unidentified"]:,}. '
              f'The reason: journalctl NOBBY_TELEMETRY=unidentified --since today', file=out)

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
        print(f'the telemetry proxy is running, {kept}; ' + (f'telemetry is exported to "{name}"' if name else 'nothing is exported')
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
    rest, since = list(argv), 'today'
    if '--since' in rest:
        i = rest.index('--since')
        if i + 1 >= len(rest) or not rest[i + 1].strip() or rest[i + 1].startswith('-'): return usage()
        since = rest[i + 1]; del rest[i:i + 2]
    if not rest or rest[0] not in ('list', 'show'): return usage()
    words = rest[1:]
    if any(w.startswith('-') and w != NONE for w in words): return usage()
    if (rest[0] == 'list' and words) or (rest[0] == 'show' and len(words) != 1): return usage()
    try: return listing(out, since) if rest[0] == 'list' else show(words[0], out, since)
    except Refused as e:
        print(f'nobby telemetry {rest[0]}: {e}', file=err); return 1
