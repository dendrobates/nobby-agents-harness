# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry list and show: what the telemetry proxy kept on this machine
(docs/design/telemetry-delivery.md). telemetry_feature.py hands the two verbs here.

    nobby telemetry list [--since WHEN]                      each agent: its runs, how many failed, tokens, the last run
    nobby telemetry show AGENT [--since WHEN]                one agent's runs, and the spans of each

list is the first look: that telemetry arrives, which agents ran and which failed. show is one
agent's runs as they were sent. Neither counts anything else. Every span is in the journal
whole, with each attribute as a field, so any other question is the journal's or a backend's:

    journalctl NOBBY_TELEMETRY=span SPAN_ERROR_TYPE=timeout
    journalctl NOBBY_TRACE_ID=ID -o json

A run is one trace. Its agent is the name on its spans; a run whose spans carry none is listed
under "-". A run failed when a span at its top ended as an error: a step that failed inside a
run that went on is shown as failed in show, and does not make the run one. Tokens are added
up from the spans that are not the run's own, so a total on the run is not counted twice.

Only entries the journal itself says were written by nobby-telemetry-proxy.service are read.
A program that writes an entry with the same fields is not counted. What the telemetry proxy
was sent is read as it came: any program on this machine can send a span under any agent's
name (docs/threat-model.md). A name or a message is printed without its control characters.
The one span that an agent cannot have sent is the run's own, which a process of the harness
sends as root after the run (docs/design/run-span.md): show says "sent by the harness" on it.

--since takes what journalctl takes: today (the default), yesterday, "2 days ago", a date.

The journal of the system is read by root and by members of the groups adm and
systemd-journal. Anyone else is told so: an empty answer is never printed as "nothing ran".

Exit status: 0 done, 1 the journal was not read, 2 the command line is wrong.
"""
import datetime, json, os, re, subprocess, sys
from . import hosts_cli, telemetry_proxy as tp

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-telemetry-proxy.service'
FIELDS = ('NOBBY_TELEMETRY', 'NOBBY_AGENT', 'NOBBY_TRACE_ID', 'NOBBY_SPAN_ID', 'NOBBY_PARENT_SPAN_ID', 'NOBBY_SPAN_NAME',
          'NOBBY_START_NS', 'NOBBY_END_NS', 'NOBBY_STATUS', 'NOBBY_STATUS_MESSAGE', 'NOBBY_SOURCE', 'SPAN_GEN_AI_OPERATION_NAME',
          'SPAN_GEN_AI_USAGE_INPUT_TOKENS', 'SPAN_GEN_AI_USAGE_OUTPUT_TOKENS', 'SPAN_ERROR_TYPE')
JOURNALS = ('/var/log/journal', '/run/log/journal')     # where journald keeps the journal of the system, one directory a machine
NONE = '-'                         # how an agent with no name is written, and asked for
SHOWN = 120                        # the characters printed of a name or a message
DEEP = 20                          # how far a span is moved in under the spans it is inside
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


CANNOT = ('this user cannot read the journal of the system, where the spans are kept. Run it with sudo, '
          'or as a member of the group adm or systemd-journal.')


class Refused(Exception):
    """The journal was not read, and the message says why."""


def _journalctl(since):
    return subprocess.run(['journalctl', '--no-pager', '-o', 'json', '--output-fields=' + ','.join(FIELDS), '--since', since,
                           f'_SYSTEMD_UNIT={UNIT}', 'SYSLOG_IDENTIFIER=nobby-telemetry'], capture_output=True, text=True, errors='replace')

def _may():
    """Whether this user reads the journal of the system. journalctl does not always say when it
    does not: a user with a journal of their own is given that one alone, and no error."""
    if os.geteuid() == 0: return True
    for top in JOURNALS:
        try: machines = os.listdir(top)
        except OSError: continue
        if any(os.access(os.path.join(top, m, 'system.journal'), os.R_OK) for m in machines): return True
    return False

def _text(value):
    """A field as text. The journal gives a field that is not text as a list of numbers, or as nothing."""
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
    """What the telemetry proxy wrote since then -> (spans, how many lines said something was not kept).
    A span is a dict of text; times are whole nanoseconds or None."""
    if not _may(): raise Refused(CANNOT)
    try: r = _journalctl(since)
    except OSError as e: raise Refused(f'journalctl could not be run ({e.strerror})')
    if r.returncode != 0:
        raise Refused(f'journalctl did not read the journal: {plain((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else f"status {r.returncode}", 300)}')
    if 'not seeing messages from other users' in (r.stderr or ''): raise Refused(CANNOT)
    spans, not_kept = [], 0
    for line in r.stdout.splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        what = _text(e.get('NOBBY_TELEMETRY'))
        if what == 'not-kept': not_kept += 1
        if what != 'span' or not _text(e.get('NOBBY_TRACE_ID')): continue
        spans.append({'agent': _text(e.get('NOBBY_AGENT')), 'trace': _text(e.get('NOBBY_TRACE_ID')), 'id': _text(e.get('NOBBY_SPAN_ID')),
                      'parent': _text(e.get('NOBBY_PARENT_SPAN_ID')), 'name': _text(e.get('NOBBY_SPAN_NAME')),
                      'start': _whole(_text(e.get('NOBBY_START_NS'))), 'end': _whole(_text(e.get('NOBBY_END_NS'))),
                      'failed': _text(e.get('NOBBY_STATUS')) == 'error',
                      'said': _text(e.get('NOBBY_STATUS_MESSAGE')) or _text(e.get('SPAN_ERROR_TYPE')),
                      'operation': _text(e.get('SPAN_GEN_AI_OPERATION_NAME')), 'harness': _text(e.get('NOBBY_SOURCE')) == tp.HARNESS,
                      'in': _whole(_text(e.get('SPAN_GEN_AI_USAGE_INPUT_TOKENS'))), 'out': _whole(_text(e.get('SPAN_GEN_AI_USAGE_OUTPUT_TOKENS')))})
    return spans, not_kept

def runs(spans):
    """The spans as runs, the latest first. A run: its trace, agent, spans in the order they began,
    the spans at its top, start, end, whether it failed, and its tokens in and out."""
    traces = {}
    for s in spans:
        t = traces.setdefault(s['trace'], {})
        t.setdefault(s['id'], s)                                   # a span sent twice is one span: the first is kept
    out = []
    for trace, by_id in traces.items():
        mine = sorted(by_id.values(), key=lambda s: (s['start'] is None, s['start'] or 0))
        top = [s for s in mine if not s['parent'] or s['parent'] not in by_id]
        # Spans that only name each other as parent are under no span at the top: the first of them is put there.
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

def _rest(out, since, not_kept=0):
    if not_kept:
        print(f'Some requests were not kept on this machine (protobuf, logs or metrics): journalctl NOBBY_TELEMETRY=not-kept --since "{plain(since, 40)}"', file=out)
    if not hosts_cli._active(UNIT):
        print(f'The telemetry proxy is not running, so nothing is kept now. See: systemctl status {UNIT}', file=out)

def listing(out, since='today'):
    spans, not_kept = entries(since)
    agents = {}
    for r in runs(spans):
        a = agents.setdefault(r['agent'] or NONE, {'runs': 0, 'failed': 0, 'in': 0, 'out': 0, 'last': None})
        a['runs'] += 1; a['failed'] += r['failed']; a['in'] += r['in']; a['out'] += r['out']
        a['last'] = max(a['last'] or 0, r['end'] or r['start'] or 0) or None
    if not agents:
        print(f'No agent sent a span. {_since(since)}', file=out)
    else:
        wide = max(5, *(len(plain(n, 40)) for n in agents))
        print(f'{"AGENT":<{wide}}  {"RUNS":>5}  {"FAILED":>6}  {"TOKENS IN":>10}  {"TOKENS OUT":>10}  LAST', file=out)
        for n in sorted(agents, key=lambda n: (n == NONE, n)):
            a = agents[n]
            print(f'{plain(n, 40):<{wide}}  {a["runs"]:>5}  {a["failed"]:>6}  {a["in"]:>10,}  {a["out"]:>10,}  {_clock(a["last"])}', file=out)
        print(f'{_since(since)} One agent\'s runs: nobby telemetry show AGENT', file=out)
    _rest(out, since, not_kept)
    return 0

def show(agent, out, since='today'):
    spans, not_kept = entries(since)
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
        while todo:                                                 # no call inside a call: spans can be nested without end
            s, depth = todo.pop()
            if s['id'] in printed: continue                         # a span that names itself, or a ring of them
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
    return plain(m.group(1), 40) if m else 'a program this user cannot see the name of'

def check(out):
    """The line of nobby check -> 0 when nothing is wrong, 1 when the telemetry proxy should run and does not."""
    from . import telemetry_export
    if hosts_cli._active(UNIT):
        try: spans, _ = entries('today'); kept = f'{len(spans)} span{"" if len(spans) == 1 else "s"} kept today'
        except Refused: kept = 'the journal is not read by this user, so its spans are not counted'
        try: name, _ = telemetry_export.named()
        except Exception as e:
            print(f'the telemetry proxy is running, {kept}; its settings cannot be parsed, so nothing is exported: {e}', file=out); return 1
        print(f'the telemetry proxy is running, {kept}; ' + (f'telemetry is exported to "{name}"' if name else 'nothing is exported'), file=out)
        return 0
    holder = _holder()
    if holder:
        print(f'the telemetry proxy is not running: port {tp.PORT} is held by {holder}, which receives what agents send. '
              f'Nothing is kept by the harness, and nobby telemetry list shows nothing.', file=out)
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
