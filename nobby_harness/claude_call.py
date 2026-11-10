# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Run headless Claude Code (`claude -p`) for an agent and record what it used.

Every agent that calls Claude goes through run() so the dashboard can show calls, tokens and
cost per agent. It adds `--output-format json`, returns the reply text, and appends one line to
~/agents/_lib/state/claude_usage.jsonl:

  {"t": "2026-09-29T12:30:05", "agent": "gmail", "ok": true, "cost_usd": 0.03, "input_tokens": 2,
   "output_tokens": 180, "cache_read_tokens": 531, "cache_create_tokens": 2983, "duration_ms": 3240,
   "model": "claude-opus-5", "turns": 1}

cost_usd is Claude Code's list-price figure (total_cost_usd), not a bill.
Stdlib only, so any agent venv can import it:

  from nobby_harness import claude_call
  text = claude_call.run('gmail', ['--tools', '', 'Draft the reply.'], input=email, timeout=300, cwd=work)

Returns the reply text, or None on any failure (non-zero exit, timeout, bad JSON, is_error).
On failure the record's `error` holds Claude Code's own message when there is one (the `result`
text of an is_error reply, such as an expired sign-in), else the reply subtype or the exit code.
Logging never raises: a full disk or bad state dir must not break the agent.
Each call is also one span in Honeycomb (otel.py, dataset `agents`); that never raises either.
"""
import datetime, json, os, subprocess, time
from . import otel, paths

USAGE = paths.harness_state('claude_usage.jsonl')

def _log(rec):
    try:
        os.makedirs(os.path.dirname(USAGE), exist_ok=True)
        with open(USAGE, 'a') as f:
            f.write(json.dumps(rec) + '\n')
    except OSError:
        pass

def run(agent, args, input=None, timeout=300, cwd=None):
    rec = {'t': datetime.datetime.now().isoformat(timespec='seconds'), 'agent': agent, 'ok': False}
    t0 = time.time_ns()
    # Claude Code's own spans (interaction, llm_request, tool) nest under this call's span and
    # join this run's Honeycomb conversation; see otel.child_env. Only this child gets the flags.
    sid = otel.new_span_id() if otel else None
    env = dict(os.environ, **otel.child_env(agent, sid)) if otel else None
    def _done():
        _log(rec)
        if otel:
            otel.span('claude_call.run', t0, time.time_ns(), rec, 'claude', span_id=sid)
    try:
        r = subprocess.run(['claude', '-p', '--output-format', 'json', *args], input=input,
                           capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired:
        rec['error'] = 'timeout'; _done(); return None
    try:
        j = json.loads(r.stdout)
    except ValueError:
        rec['error'] = f'exit {r.returncode}, no JSON: {(r.stderr or r.stdout).strip()[:200]}'
        _done(); return None
    u = j.get('usage') or {}
    models = list((j.get('modelUsage') or {}).values())
    rec.update({
        'ok': r.returncode == 0 and not j.get('is_error') and bool((j.get('result') or '').strip()),
        'cost_usd': j.get('total_cost_usd'),
        'input_tokens': u.get('input_tokens', 0), 'output_tokens': u.get('output_tokens', 0),
        'cache_read_tokens': u.get('cache_read_input_tokens', 0),
        'cache_create_tokens': u.get('cache_creation_input_tokens', 0),
        'duration_ms': j.get('duration_ms'), 'turns': j.get('num_turns'),
        'model': models[0].get('canonicalModel') if models else None,
    })
    if not rec['ok']:
        # On is_error Claude Code puts the message in `result` ("Failed to authenticate: ...");
        # `subtype` is often just "success" and hid an 11-day auth outage in 2026-11.
        msg = (j.get('result') or '').strip() if j.get('is_error') else ''
        rec['error'] = msg[:200] or j.get('subtype') or f'exit {r.returncode}'
    _done()
    return j['result'].strip() if rec['ok'] else None
