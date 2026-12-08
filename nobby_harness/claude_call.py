# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Run headless Claude Code (`claude -p`) for an agent and record what it used.

Every agent that calls Claude goes through run() so calls, tokens and cost are
recorded per agent. It adds `--output-format json`, returns the reply text, and appends one line to
claude_usage.jsonl in the harness state directory:

  {"t": "2026-09-29T12:30:05", "agent": "mail", "ok": true, "cost_usd": 0.03, "input_tokens": 2,
   "output_tokens": 180, "cache_read_tokens": 531, "cache_create_tokens": 2983, "duration_ms": 3240,
   "model": "claude-opus-5", "turns": 1}

cost_usd is Claude Code's list-price figure (total_cost_usd), not a bill.
Stdlib only, so any agent venv can import it:

  from nobby_harness import claude_call
  text = claude_call.run('mail', ['--tools', '', 'Draft the reply.'], input=email, timeout=300, cwd=work)

Returns the reply text, or None on any failure (non-zero exit, timeout, bad JSON, is_error).
On failure the record's `error` holds Claude Code's own message when there is one (the `result`
text of an is_error reply, such as an expired sign-in), else the reply subtype or the exit code.
Logging never raises: a full disk or bad state dir must not break the agent.
The record also gets `error_type`, an enumerated value: timeout, bad_output, auth, error_reply,
exit_<code> or empty_reply. Each call is also one span (otel.py); the span carries `error_type`
and never the `error` text, which can hold the child's output. That never raises either.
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

def _arg_model(args):
    """The model the caller asked for (`--model X` or `--model=X`), or None."""
    for i, a in enumerate(args):
        if a == '--model' and i + 1 < len(args):
            return args[i + 1]
        if isinstance(a, str) and a.startswith('--model='):
            return a.split('=', 1)[1]
    return None

def run(agent, args, input=None, timeout=300, cwd=None):
    rec = {'t': datetime.datetime.now().isoformat(timespec='seconds'), 'agent': agent, 'ok': False}
    asked = _arg_model(args)
    if asked:
        rec['request_model'] = asked
    t0 = time.time_ns()
    # Claude Code's own spans (interaction, llm_request, tool) nest under this call's span and
    # join this run's conversation; see otel.child_env. Only this child gets the flags.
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
        rec['error'] = rec['error_type'] = 'timeout'; _done(); return None
    try:
        j = json.loads(r.stdout)
    except ValueError:
        rec['error'] = f'exit {r.returncode}, no JSON: {(r.stderr or r.stdout).strip()[:200]}'
        rec['error_type'] = 'bad_output'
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
    if rec['model']:
        rec['response_model'] = rec['model']
    if j.get('stop_reason'):
        rec['finish_reasons'] = [j['stop_reason']]
    if not rec['ok']:
        # On is_error Claude Code puts the message in `result` ("Failed to authenticate: ...");
        # `subtype` is often just "success" and hid an 11-day auth outage in 2026-11.
        msg = (j.get('result') or '').strip() if j.get('is_error') else ''
        rec['error'] = msg[:200] or j.get('subtype') or f'exit {r.returncode}'
        if j.get('is_error'):
            rec['error_type'] = 'auth' if 'authenticat' in msg.lower() else 'error_reply'
        else:
            rec['error_type'] = f'exit_{r.returncode}' if r.returncode else 'empty_reply'
    _done()
    return j['result'].strip() if rec['ok'] else None
