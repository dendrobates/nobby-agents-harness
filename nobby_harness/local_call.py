# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Call a local model through llama-swap and record what it used.

Every agent that calls a local model goes through chat() so local calls and tokens are
recorded per agent, and what the same tokens would have cost on the Claude API. Appends one
line per call to local_usage.jsonl in the harness state directory:

  {"t": "2026-09-29T17:00:05", "agent": "mail", "model": "qwen3-next-80b", "ok": true,
   "input_tokens": 1811, "output_tokens": 26, "cached_tokens": 192, "sec": 1.42}

Stdlib only, so any agent venv can import it:

  from nobby_harness import local_call
  resp = local_call.chat('mail', {'model': 'qwen3-next-80b', 'messages': [...]}, timeout=300)

Returns the parsed OpenAI-style response dict. Raises on HTTP or network errors, like
requests.post(...).json() would; the failure is logged first. Logging never raises.
A failed call's record also gets `error_type`, an enumerated value: timeout, http_<status> or the
exception's class name. Each call is also one span (otel.py); the span carries `error_type` and
never the `error` text. That never raises either.
"""
import datetime, json, os, time, urllib.request
from . import otel, paths

URL = 'http://localhost:8080/v1/chat/completions'   # llama-swap
USAGE = paths.harness_state('local_usage.jsonl')

def _log(rec):
    try:
        os.makedirs(os.path.dirname(USAGE), exist_ok=True)
        with open(USAGE, 'a') as f:
            f.write(json.dumps(rec) + '\n')
    except OSError:
        pass

def _error_type(e):
    """An enumerated value for telemetry: `timeout`, `http_<status>` or the exception's class name."""
    if isinstance(e, TimeoutError) or isinstance(getattr(e, 'reason', None), TimeoutError):
        return 'timeout'
    code = getattr(e, 'code', None)
    if isinstance(code, int):
        return f'http_{code}'
    return type(e).__name__

def chat(agent, payload, timeout=300, url=URL):
    rec = {'t': datetime.datetime.now().isoformat(timespec='seconds'), 'agent': agent,
           'model': payload.get('model'), 'ok': False}
    t0 = time.time()
    t0_ns = time.time_ns()
    def _done():
        _log(rec)
        if otel:
            otel.span('local_call.chat', t0_ns, time.time_ns(), rec, 'local')
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read())
    except Exception as e:
        rec.update({'sec': round(time.time() - t0, 2), 'error': str(e)[:200], 'error_type': _error_type(e)}); _done()
        raise
    u = j.get('usage') or {}
    rec.update({'ok': True, 'input_tokens': u.get('prompt_tokens', 0), 'output_tokens': u.get('completion_tokens', 0),
                'cached_tokens': (u.get('prompt_tokens_details') or {}).get('cached_tokens', 0),
                'sec': round(time.time() - t0, 2)})
    if j.get('model'):
        # llama.cpp reports the model file's full path. Keep the file name, not the directories.
        m = str(j['model'])
        rec['response_model'] = os.path.basename(m) if m.startswith('/') else m
    reasons = [c.get('finish_reason') for c in (j.get('choices') or []) if isinstance(c, dict) and c.get('finish_reason')]
    if reasons:
        rec['finish_reasons'] = reasons
    _done()
    return j
