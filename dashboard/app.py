# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Nobby agent dashboard.

One page to see and control the agents in ~/agents:
  - state, last/next run, run history, memory peak vs cap (systemd + journal)
  - per-agent output stats (Gmail triage log, calsync blocks, watcher checks, Edge health)
  - Claude usage from ~/agents/_lib/state/claude_usage.jsonl (written by _lib/claude_call.py)
  - controls: start/stop the timer, run now, stop a running run, restart a daemon
  - schedule editing: [Timer] trigger lines, validated with systemd-analyze, backed up, rolled
    back automatically if systemd will not load the result

Everything goes through `systemctl --user` / `journalctl --user`; no sudo, no root.

Security model (see README.md):
  - Binds 127.0.0.1 by default; the private item dashboard-bind sets the bind address and Host names.
  - Host header must be one we expect (blocks DNS-rebinding from a browser tab).
  - Every POST needs the X-Requested-By header (a cross-site page cannot send it without a
    CORS preflight, which we never answer), so another website cannot drive the controls.
  - auth "tailscale" (for later): only requests whose Tailscale-User-Login header is in
    allowed_users are served. Only safe when bound to 127.0.0.1 behind `tailscale serve`.
"""
import datetime as dt, json, os, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

HOME = Path.home()
AGENTS = HOME / 'agents'
UNITS = AGENTS / 'systemd'                     # real unit files (symlinked from ~/.config/systemd/user)
HERE = Path(__file__).resolve().parent
BACKUPS = HERE / 'state' / 'backups'
sys.path.insert(0, str(HERE.parent / '_lib'))  # development tree; unused once python3-nobby-harness is installed
from nobby_harness import paths, settings      # settings: private items granted by the unit
STATE = Path(paths.STATE)
USAGE = Path(paths.harness_state('claude_usage.jsonl'))
LOCAL_USAGE = Path(paths.harness_state('local_usage.jsonl'))
CFG = {'host': '127.0.0.1', 'port': 8090, 'auth': 'none', 'allowed_users': [], 'extra_hosts': [],
       # "Cost saved" prices local tokens at this Claude API rate (USD per million tokens).
       # Claude Haiku 4.5 list price, checked 2026-09-29 at platform.claude.com/docs/en/about-claude/pricing
       'local_price': {'label': 'Claude Haiku 4.5', 'in': 1.0, 'out': 5.0}}
CFG.update(settings.get_json('dashboard-bind'))  # bind address and accepted Host names

# Display names and guards. Agents are discovered from ~/agents/systemd; unknown ones still show.
META = {
    'gmail':        {'name': 'Gmail triage',   'group': 'Gmail'},
    'gmail-digest': {'name': 'Gmail digest',   'group': 'Gmail'},
    'ust-calsync':  {'name': 'Calendar sync',  'group': 'UST'},
    'ust-edge':     {'name': 'Edge browser',   'group': 'UST'},
    'watcher':      {'name': 'Watcher',        'group': 'Nobby'},
    'ust-mail':     {'name': 'UST mail',       'group': 'UST'},
}
SELF = 'dashboard'
TRIGGER_KEYS = {'OnCalendar', 'OnBootSec', 'OnStartupSec', 'OnActiveSec', 'OnUnitActiveSec', 'OnUnitInactiveSec'}
SCHED_KEYS = TRIGGER_KEYS | {'Persistent', 'RandomizedDelaySec', 'AccuracySec'}
SPAN_KEYS = (TRIGGER_KEYS - {'OnCalendar'}) | {'RandomizedDelaySec', 'AccuracySec'}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# ---- request guard ---------------------------------------------------------------------------
@app.middleware('http')
async def guard(request: Request, call_next):
    port = CFG['port']
    ok_hosts = {f'127.0.0.1:{port}', f'localhost:{port}', '127.0.0.1', 'localhost', *CFG['extra_hosts']}
    if request.headers.get('host', '') not in ok_hosts:
        return JSONResponse({'error': 'unexpected Host header'}, status_code=421)
    if CFG['auth'] == 'tailscale':
        if request.headers.get('tailscale-user-login', '') not in CFG['allowed_users']:
            return JSONResponse({'error': 'not allowed'}, status_code=403)
    if request.method not in ('GET', 'HEAD') and request.headers.get('x-requested-by') != 'dashboard':
        return JSONResponse({'error': 'missing X-Requested-By'}, status_code=403)
    resp = await call_next(request)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Frame-Options'] = 'DENY'
    return resp

# ---- systemd helpers -------------------------------------------------------------------------
def run(cmd, timeout=30):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

def sctl(*args, timeout=30):
    return run(['systemctl', '--user', *args], timeout)

def show(unit, props):
    r = sctl('show', unit, '--timestamp=unix', *[f'-p{p}' for p in props])
    out = {}
    for line in r.stdout.splitlines():
        k, _, v = line.partition('=')
        out[k] = v
    return out

def ts(v):
    """systemd unix timestamp '@1790697604' -> epoch seconds, or None."""
    m = re.match(r'@(\d+)', v or '')
    return int(m.group(1)) if m else None

def num(v):
    try:
        n = int(v)
        return None if n >= 2**63 or n < 0 else n     # 'infinity' / unset come back huge or fail
    except (TypeError, ValueError):
        return None

def next_runs():
    """Next fire time per timer, realtime and monotonic alike (list-timers resolves both)."""
    r = sctl('list-timers', 'agent-*', '--all', '-o', 'json', '--no-pager')
    try:
        return {t['unit']: (t['next'] / 1e6 if t.get('next') else None) for t in json.loads(r.stdout or '[]')}
    except (ValueError, KeyError, TypeError):
        return {}

def discover():
    ids = []
    for f in sorted(UNITS.glob('agent-*.service')):
        aid = f.stem[len('agent-'):]
        if aid != SELF:
            ids.append(aid)
    return ids

def agent_or_404(aid):
    if aid not in discover():
        raise HTTPException(404, 'unknown agent')
    return aid

# ---- journal ---------------------------------------------------------------------------------
_jcache = {}
def journal(unit, since='-7d', ttl=20):
    """Journal entries for a user unit, cached briefly (the page polls)."""
    key = (unit, since)
    hit = _jcache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    r = run(['journalctl', '--user', '-u', unit, '--since', since, '-o', 'json', '--no-pager',
             '--output-fields=MESSAGE,_COMM'], timeout=30)
    rows = []
    for line in r.stdout.splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        msg = j.get('MESSAGE')
        if isinstance(msg, list):                  # non-UTF8 messages come back as byte arrays
            msg = bytes(msg).decode('utf-8', 'replace')
        rows.append({'t': int(j['__REALTIME_TIMESTAMP']) / 1e6, 'sys': j.get('_COMM') == 'systemd',
                     'msg': msg or ''})
    _jcache[key] = (time.time(), rows)
    return rows

def runs_from_journal(unit, daemon):
    """Pair systemd's Starting/Finished/Failed messages into runs."""
    runs, cur = [], None
    for e in journal(unit):
        if not e['sys']:
            continue
        m = e['msg']
        if m.startswith('Starting ') or (daemon and m.startswith('Started ')):
            if cur and cur.get('end') is None:
                cur['result'] = 'unknown'
            cur = {'start': e['t'], 'end': None, 'result': 'running'}
            runs.append(cur)
        elif cur and cur['end'] is None and (m.startswith('Finished ') or 'Deactivated successfully' in m):
            cur['end'], cur['result'] = e['t'], 'success'
        elif cur and 'Failed with result' in m:
            cur['end'] = e['t']
            fm = re.search(r"Failed with result '([^']+)'", m)
            cur['result'] = fm.group(1) if fm else 'failed'
    return runs

# ---- per-agent output stats ------------------------------------------------------------------
def jsonl(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    return out

def readjson(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, ValueError):
        return default

def out_gmail():
    rows = jsonl(STATE / 'gmail/state/log.jsonl')
    today = dt.date.today()
    week_ago = today - dt.timedelta(days=6)
    t_counts = {'reply': 0, 'attention': 0, 'ignore': 0}
    w_counts = dict(t_counts)
    drafted_today = 0
    for r in rows:
        try:
            d = dt.datetime.fromisoformat(r['t']).date()
        except (KeyError, ValueError):
            continue
        c = r.get('category', 'attention')
        if d >= week_ago:
            w_counts[c] = w_counts.get(c, 0) + 1
        if d == today:
            t_counts[c] = t_counts.get(c, 0) + 1
            drafted_today += 1 if r.get('drafted') else 0
    src = (AGENTS / 'gmail/triage.py').read_text() if (AGENTS / 'gmail/triage.py').exists() else ''
    m = re.search(r'^CLAUDE_DAILY_CAP\s*=\s*(\d+)', src, re.M)
    budget = readjson(STATE / 'gmail/state/budget.json', {})
    recent = [{'t': r.get('t'), 'from': re.sub(r'\s*<.*>$', '', r.get('from', '')).strip() or r.get('from', ''),
               'subject': r.get('subject', ''), 'category': r.get('category'), 'drafted': r.get('drafted', False),
               'priority': r.get('priority', False)} for r in rows[-8:]][::-1]
    return {'kind': 'gmail', 'today': t_counts, 'week': w_counts,
            'drafts_today': budget.get(today.isoformat(), drafted_today),
            'draft_cap': int(m.group(1)) if m else None, 'recent': recent}

def out_digest():
    p = STATE / 'gmail/state/last_digest'
    return {'kind': 'digest', 'last_digest': p.read_text().strip() if p.exists() else None}

def out_calsync():
    blocks = readjson(STATE / 'ust/calsync/state/calsync.json', {})
    now = dt.datetime.now(dt.timezone.utc)
    upcoming = []
    for k, v in blocks.items():
        try:
            s = dt.datetime.fromisoformat(v['start'])
        except (KeyError, ValueError):
            continue
        if s >= now - dt.timedelta(hours=2):
            upcoming.append({'start': v['start'], 'end': v.get('end'), 'title': v.get('title', ''),
                             'pending': bool(v.get('pending'))})
    upcoming.sort(key=lambda x: x['start'])
    created = deleted = 0
    last = None
    for e in journal('agent-ust-calsync.service'):
        if e['sys']:
            continue
        m = e['msg']
        if m.startswith('want '):
            last = {'t': e['t'], 'line': m}
        elif m.startswith('created ') or m.startswith('adopted '):
            created += 1
        elif m.startswith('deleted '):
            deleted += 1
    return {'kind': 'calsync', 'tracked': len(blocks), 'upcoming': upcoming[:8],
            'week_created': created, 'week_deleted': deleted, 'last_plan': last}

def out_watcher():
    d = STATE / 'watcher/state'
    checks = {}
    if d.exists():
        for f in sorted(d.iterdir()):
            if f.is_file():
                checks[f.name.rstrip('_') or f.name] = f.read_text().strip()
    return {'kind': 'watcher', 'checks': checks}

def out_edge():
    info = {'kind': 'edge', 'cdp': False, 'browser': None}
    try:
        with urllib.request.urlopen('http://127.0.0.1:9333/json/version', timeout=2) as r:
            j = json.loads(r.read())
            info['cdp'], info['browser'] = True, j.get('Browser')
        with urllib.request.urlopen('http://127.0.0.1:9333/json/list', timeout=2) as r:
            info['tabs'] = [t.get('url', '')[:80] for t in json.loads(r.read()) if t.get('type') == 'page']
    except Exception:
        pass
    info['signin'] = readjson(STATE / 'ust/edge/state/signin.json', {})
    return info

def out_ustmail():
    """UST mail agent: today's triage counts, drafts, recent messages, and when ustmac last exported."""
    rows = jsonl(STATE / 'ust/mail/state/log.jsonl')
    today = dt.date.today()
    counts = {'reply': 0, 'attention': 0, 'ignore': 0, 'calendar': 0}
    for r in rows:
        try:
            if dt.datetime.fromisoformat(r['t']).date() == today:
                counts[r.get('category', 'attention')] = counts.get(r.get('category', 'attention'), 0) + 1
        except (KeyError, ValueError):
            continue
    drafts = []
    for f in (STATE / 'ust/mail/state/drafts').glob('*.json'):
        d = readjson(f, {})
        drafts.append({'subject': d.get('subject', ''), 'status': d.get('status'), 't': d.get('saved_at') or d.get('composed_at')})
    drafts.sort(key=lambda d: d['t'] or '', reverse=True)
    hb = readjson('/srv/share/ust-mail/state/heartbeat.json', {})
    recent = [{'t': r.get('t'), 'from': re.sub(r'\s*<.*>$', '', r.get('from', '')).strip(), 'subject': r.get('subject', ''),
               'category': r.get('category')} for r in rows[-8:]][::-1]
    return {'kind': 'ustmail', 'today': counts, 'drafts': drafts[:5], 'ustmac_last_run': hb.get('last_run'),
            'ustmac_status': hb.get('status'), 'recent': recent}

OUTPUTS = {'gmail': out_gmail, 'gmail-digest': out_digest, 'ust-calsync': out_calsync,
           'watcher': out_watcher, 'ust-edge': out_edge, 'ust-mail': out_ustmail}

# ---- Claude usage ----------------------------------------------------------------------------
def claude_usage():
    rows = jsonl(USAGE)
    today = dt.date.today()
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    per_day = {d: {'calls': 0, 'cost': 0.0, 'tokens': 0} for d in days}
    per_agent = {}
    tot = {'today': [0, 0.0, 0], 'week': [0, 0.0, 0], 'month': [0, 0.0, 0]}
    for r in rows:
        try:
            d = dt.datetime.fromisoformat(r['t']).date()
        except (KeyError, ValueError):
            continue
        age = (today - d).days
        cost = float(r.get('cost_usd') or 0)
        tokens = sum(int(r.get(k) or 0) for k in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_create_tokens'))
        if d.isoformat() in per_day:
            per_day[d.isoformat()]['calls'] += 1
            per_day[d.isoformat()]['cost'] += cost
            per_day[d.isoformat()]['tokens'] += tokens
        for key, lim in (('today', 0), ('week', 6), ('month', 29)):
            if 0 <= age <= lim:
                tot[key][0] += 1; tot[key][1] += cost; tot[key][2] += tokens
        if 0 <= age <= 29:
            a = per_agent.setdefault(r.get('agent', '?'), {'calls': 0, 'cost': 0.0, 'tokens': 0, 'errors': 0})
            a['calls'] += 1; a['cost'] += cost; a['tokens'] += tokens
            a['errors'] += 0 if r.get('ok', True) else 1
    return {'since': rows[0]['t'] if rows else None,
            'days': [{'day': d, **per_day[d]} for d in days],
            'totals': {k: {'calls': v[0], 'cost': round(v[1], 4), 'tokens': v[2]} for k, v in tot.items()},
            'agents': per_agent}

def local_usage():
    """Local-model calls and tokens from local_usage.jsonl (written by _lib/local_call.py), with
    what the same tokens would cost at CFG['local_price']. Approximate: Qwen and Claude
    tokenizers count differently."""
    rows = jsonl(LOCAL_USAGE)
    p = CFG['local_price']
    cost = lambda i, o: i / 1e6 * p['in'] + o / 1e6 * p['out']
    today = dt.date.today()
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    per_day = {d: {'calls': 0, 'in': 0, 'out': 0, 'saved': 0.0} for d in days}
    per_agent, tot = {}, {k: {'calls': 0, 'in': 0, 'out': 0, 'saved': 0.0} for k in ('today', 'week', 'month')}
    for r in rows:
        try:
            d = dt.datetime.fromisoformat(r['t']).date()
        except (KeyError, ValueError):
            continue
        age = (today - d).days
        i, o = int(r.get('input_tokens') or 0), int(r.get('output_tokens') or 0)
        s = cost(i, o)
        if d.isoformat() in per_day:
            x = per_day[d.isoformat()]; x['calls'] += 1; x['in'] += i; x['out'] += o; x['saved'] += s
        for key, lim in (('today', 0), ('week', 6), ('month', 29)):
            if 0 <= age <= lim:
                x = tot[key]; x['calls'] += 1; x['in'] += i; x['out'] += o; x['saved'] += s
        if 0 <= age <= 29:
            a = per_agent.setdefault(f"{r.get('agent', '?')}|{r.get('model', '?')}",
                                     {'agent': r.get('agent', '?'), 'model': r.get('model', '?'), 'calls': 0,
                                      'in': 0, 'out': 0, 'saved': 0.0, 'sec': 0.0, 'errors': 0})
            a['calls'] += 1; a['in'] += i; a['out'] += o; a['saved'] += s
            a['sec'] += float(r.get('sec') or 0); a['errors'] += 0 if r.get('ok', True) else 1
    return {'since': rows[0]['t'] if rows else None, 'price': p,
            'days': [{'day': d, **per_day[d]} for d in days], 'totals': tot, 'agents': list(per_agent.values())}

# ---- schedule parsing ------------------------------------------------------------------------
def timer_path(aid):
    return UNITS / f'agent-{aid}.timer'

def split_timer(text):
    """-> (before_lines, timer_other_lines, sched_lines, after_lines) around the [Timer] section."""
    before, other, sched, after = [], [], [], []
    section, seen = None, False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('[') and s.endswith(']'):
            section = s
            if s == '[Timer]':
                seen = True
                continue
        if section == '[Timer]':
            key = s.split('=', 1)[0].strip() if '=' in s else ''
            (sched if key in SCHED_KEYS else other).append(line)
        elif not seen:
            before.append(line)
        else:
            after.append(line)
    return before, other, sched, after

def validate(text):
    """Validate schedule lines. Returns (clean_lines, preview) or raises HTTPException(400)."""
    lines, errors, preview, has_trigger = [], [], [], False
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith('#'):
            continue
        if '=' not in s:
            errors.append(f'"{s}": expected Key=Value'); continue
        k, v = (x.strip() for x in s.split('=', 1))
        if k not in SCHED_KEYS:
            errors.append(f'"{k}" is not a schedule setting (allowed: {", ".join(sorted(SCHED_KEYS))})'); continue
        if not v:
            errors.append(f'{k}: empty value'); continue
        if k == 'OnCalendar':
            r = run(['systemd-analyze', 'calendar', '--iterations=5', v], 15)
            if r.returncode:
                errors.append(f'OnCalendar={v}: {(r.stderr or r.stdout).strip().splitlines()[-1]}'); continue
            nexts = re.findall(r'(?:Next elapse|Iteration #\d+):\s*(.+)', r.stdout)
            normalized = re.search(r'Normalized form:\s*(.+)', r.stdout)
            preview.append({'line': f'{k}={v}', 'normalized': normalized.group(1).strip() if normalized else v,
                            'next': [n.strip() for n in nexts]})
        elif k in SPAN_KEYS:
            r = run(['systemd-analyze', 'timespan', v], 15)
            if r.returncode:
                errors.append(f'{k}={v}: not a valid time span'); continue
            human = re.search(r'Human:\s*(.+)', r.stdout)
            preview.append({'line': f'{k}={v}', 'normalized': human.group(1).strip() if human else v, 'next': []})
        elif k == 'Persistent' and v.lower() not in ('yes', 'no', 'true', 'false', '1', '0', 'on', 'off'):
            errors.append(f'Persistent={v}: use yes or no'); continue
        has_trigger = has_trigger or k in TRIGGER_KEYS
        lines.append(f'{k}={v}')
    if not errors and not has_trigger:
        errors.append('At least one trigger line is needed (OnCalendar= or OnUnitActiveSec= etc.). To pause an agent use Stop instead.')
    if errors:
        raise HTTPException(400, {'errors': errors})
    return lines, preview

# ---- API -------------------------------------------------------------------------------------
def agent_state(aid, nexts):
    meta = META.get(aid, {'name': aid, 'group': 'Other'})
    svc, tmr = f'agent-{aid}.service', f'agent-{aid}.timer'
    has_timer = timer_path(aid).exists()
    s = show(svc, ['Description', 'ActiveState', 'SubState', 'Result', 'ExecMainStartTimestamp',
                   'ExecMainExitTimestamp', 'ExecMainStatus', 'MemoryPeak', 'MemoryCurrent', 'MemoryMax',
                   'UnitFileState', 'ActiveEnterTimestamp'])
    t = show(tmr, ['ActiveState', 'UnitFileState', 'NextElapseUSecRealtime', 'LastTriggerUSec']) if has_timer else {}
    daemon = not has_timer
    runs = runs_from_journal(svc, daemon)
    week = time.time() - 7 * 86400
    finished = [r for r in runs if r['end']]
    last = finished[-1] if finished else None
    if daemon:
        status = 'running' if s.get('ActiveState') == 'active' else ('failed' if s.get('ActiveState') == 'failed' else 'stopped')
    elif s.get('ActiveState') in ('activating', 'active', 'deactivating'):
        status = 'running'
    elif s.get('ActiveState') == 'failed':
        status = 'failed'
    elif t.get('ActiveState') == 'active':
        status = 'scheduled'
    else:
        status = 'stopped'
    sched = []
    if has_timer:
        _, _, sched, _ = split_timer(timer_path(aid).read_text())
    return {
        'id': aid, 'name': meta['name'], 'group': meta['group'], 'locked': meta.get('locked'),
        'description': s.get('Description', ''), 'daemon': daemon, 'status': status,
        'timer_enabled': t.get('UnitFileState') == 'enabled', 'timer_active': t.get('ActiveState') == 'active',
        'next_run': nexts.get(tmr) if t.get('ActiveState') == 'active' else None, 'last_trigger': ts(t.get('LastTriggerUSec')),
        'since': ts(s.get('ActiveEnterTimestamp')) if daemon else ts(s.get('ExecMainStartTimestamp')),
        'last_run': last and {'start': last['start'], 'end': last['end'], 'result': last['result'],
                              'duration': round(last['end'] - last['start'], 1)},
        'last_result': s.get('Result'), 'exit_status': s.get('ExecMainStatus'),
        'mem_peak': num(s.get('MemoryPeak')), 'mem_current': num(s.get('MemoryCurrent')), 'mem_max': num(s.get('MemoryMax')),
        'runs_7d': sum(1 for r in finished if r['start'] >= week),
        'failures_7d': sum(1 for r in finished if r['start'] >= week and r['result'] != 'success'),
        'history': [{'s': round(r['start']), 'd': round(r['end'] - r['start'], 1) if r['end'] else None, 'r': r['result']} for r in runs[-60:]],
        'schedule': sched,
    }

@app.get('/api/state')
def api_state():
    agents, nexts = [], next_runs()
    for aid in discover():
        a = agent_state(aid, nexts)
        try:
            a['output'] = OUTPUTS[aid]() if aid in OUTPUTS else None
        except Exception as e:                      # one broken stat must not blank the page
            a['output'] = {'kind': 'error', 'error': str(e)}
        agents.append(a)
    return {'now': time.time(), 'host': os.uname().nodename, 'agents': agents, 'claude': claude_usage(),
            'local': local_usage(), 'auth': CFG['auth']}

@app.get('/api/agent/{aid}/logs')
def api_logs(aid: str, n: int = 200):
    agent_or_404(aid)
    n = max(10, min(n, 2000))
    r = run(['journalctl', '--user', '-u', f'agent-{aid}.service', '-n', str(n), '--no-pager', '-o', 'short-iso'])
    return {'lines': r.stdout.splitlines()}

def action_result(r, what):
    _jcache.clear()
    if r.returncode:
        raise HTTPException(500, {'errors': [f'{what} failed: {(r.stderr or r.stdout).strip()}']})
    return {'ok': True}

def guard_locked(aid):
    lock = META.get(aid, {}).get('locked')
    if lock:
        raise HTTPException(409, {'errors': [lock]})

# Enable/disable by managing the timers.target.wants link ourselves. `systemctl disable` is NOT
# safe here: the units are linked (symlinks into ~/agents/systemd), and disable removes the link
# itself, so the timer stops existing for systemd (happened while testing on 2026-09-29).
USER_UNITS = HOME / '.config/systemd/user'
WANTS = USER_UNITS / 'timers.target.wants'

@app.post('/api/agent/{aid}/start')
def api_start(aid: str):
    agent_or_404(aid); guard_locked(aid)
    if not timer_path(aid).exists():
        return action_result(sctl('start', f'agent-{aid}.service'), 'start')
    name = f'agent-{aid}.timer'
    link = USER_UNITS / name
    if not link.exists():
        link.symlink_to(timer_path(aid))
    WANTS.mkdir(parents=True, exist_ok=True)
    if not (WANTS / name).exists():
        (WANTS / name).symlink_to(link)
    sctl('daemon-reload')
    res = action_result(sctl('start', name), 'start timer')
    kick(aid)
    return res

def kick(aid):
    """A timer with only relative triggers (OnBootSec + OnUnitActiveSec, like the watcher) has no
    next elapse after a (re)start once boot time has passed: OnUnitActiveSec only re-arms when the
    service runs. Run the service once so the interval chain starts again."""
    time.sleep(0.3)
    if next_runs().get(f'agent-{aid}.timer') is None:
        sctl('start', '--no-block', f'agent-{aid}.service')

@app.post('/api/agent/{aid}/stop')
def api_stop(aid: str):
    agent_or_404(aid)
    if not timer_path(aid).exists():
        raise HTTPException(409, {'errors': ['This is a long-running service; use Restart. Stopping it would break the agents that depend on it.']})
    name = f'agent-{aid}.timer'
    r = sctl('stop', name)
    w = WANTS / name
    if w.is_symlink():
        w.unlink()
    sctl('daemon-reload')
    return action_result(r, 'stop timer')

@app.post('/api/agent/{aid}/run')
def api_run(aid: str):
    agent_or_404(aid); guard_locked(aid)
    if not timer_path(aid).exists():
        raise HTTPException(409, {'errors': ['Not a scheduled agent; use Restart.']})
    if show(f'agent-{aid}.service', ['ActiveState'])['ActiveState'] in ('activating', 'active'):
        raise HTTPException(409, {'errors': ['Already running.']})
    return action_result(sctl('start', '--no-block', f'agent-{aid}.service'), 'run')

@app.post('/api/agent/{aid}/cancel')
def api_cancel(aid: str):
    agent_or_404(aid)
    if not timer_path(aid).exists():
        raise HTTPException(409, {'errors': ['Not a scheduled agent.']})
    return action_result(sctl('stop', '--no-block', f'agent-{aid}.service'), 'stop run')

@app.post('/api/agent/{aid}/restart')
def api_restart(aid: str):
    agent_or_404(aid)
    if timer_path(aid).exists():
        raise HTTPException(409, {'errors': ['Scheduled agents use Run now.']})
    return action_result(sctl('restart', '--no-block', f'agent-{aid}.service'), 'restart')

class Sched(BaseModel):
    text: str

@app.post('/api/agent/{aid}/schedule/preview')
def api_preview(aid: str, body: Sched):
    agent_or_404(aid)
    _, preview = validate(body.text)
    return {'preview': preview}

@app.put('/api/agent/{aid}/schedule')
def api_schedule(aid: str, body: Sched):
    agent_or_404(aid)
    path = timer_path(aid)
    if not path.exists():
        raise HTTPException(409, {'errors': ['No timer for this agent.']})
    lines, preview = validate(body.text)
    old = path.read_text()
    before, other, _, after = split_timer(old)
    other = [l for l in other if l.strip()]
    gap = [''] if after and any(not l.strip() for l in old.split('[Install]')[0].splitlines()[-1:]) else []
    new = '\n'.join(before + ['[Timer]'] + other + lines + gap + after).rstrip('\n') + '\n'
    if new == old:
        return {'ok': True, 'unchanged': True, 'preview': preview}
    BACKUPS.mkdir(parents=True, exist_ok=True)
    backup = BACKUPS / f'{path.name}.{dt.datetime.now():%Y%m%d-%H%M%S}'
    shutil.copy2(path, backup)
    tmp = path.with_suffix('.timer.tmp')
    tmp.write_text(new); os.replace(tmp, path)
    sctl('daemon-reload')
    if not (USER_UNITS / path.name).exists():          # timer never linked: file only
        _jcache.clear()
        return {'ok': True, 'backup': str(backup), 'preview': preview}
    st = show(f'agent-{aid}.timer', ['LoadState', 'LoadError', 'ActiveState'])
    if st.get('LoadState') != 'loaded':
        shutil.copy2(backup, path); sctl('daemon-reload')
        raise HTTPException(400, {'errors': [f'systemd rejected the timer ({st.get("LoadError")}); restored the previous file.']})
    if st.get('ActiveState') == 'active':
        sctl('restart', f'agent-{aid}.timer')        # re-arm with the new schedule
        kick(aid)
    _jcache.clear()
    return {'ok': True, 'backup': str(backup), 'preview': preview}

@app.get('/')
def index():
    return FileResponse(HERE / 'static' / 'index.html')

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host=CFG['host'], port=CFG['port'], log_level='warning', proxy_headers=False)
