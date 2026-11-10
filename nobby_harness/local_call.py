# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Call a local model through llama-swap and record what it used.

Every agent that calls a local model goes through chat() so the dashboard can show local calls
and tokens per agent, and what the same tokens would have cost on the Claude API. Appends one
line per call to ~/agents/_lib/state/local_usage.jsonl:

  {"t": "2026-09-29T17:00:05", "agent": "gmail", "model": "qwen3-next-80b", "ok": true,
   "input_tokens": 1811, "output_tokens": 26, "cached_tokens": 192, "sec": 1.42}

Stdlib only, so any agent venv can import it:

  from nobby_harness import local_call
  resp = local_call.chat('gmail', {'model': 'qwen3-next-80b', 'messages': [...]}, timeout=300)

Returns the parsed OpenAI-style response dict. Raises on HTTP or network errors, like
requests.post(...).json() would; the failure is logged first. Logging never raises.
Each call is also one span in Honeycomb (otel.py, dataset `agents`); that never raises either.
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
        rec.update({'sec': round(time.time() - t0, 2), 'error': str(e)[:200]}); _done()
        raise
    u = j.get('usage') or {}
    rec.update({'ok': True, 'input_tokens': u.get('prompt_tokens', 0), 'output_tokens': u.get('completion_tokens', 0),
                'cached_tokens': (u.get('prompt_tokens_details') or {}).get('cached_tokens', 0),
                'sec': round(time.time() - t0, 2)})
    _done()
    return j
