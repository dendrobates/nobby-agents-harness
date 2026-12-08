#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Mail digest: one alert summarizing what triage.py logged since the last digest.

Reads state/log.jsonl (written by triage.py; this agent's unit gets it read-only) and keeps the
time of the previous digest in its own state directory. Groups the entries into "Needs your reply",
"Worth reading", "Calendar invites" and "Suspected scams". Sends nothing when there is nothing
new. No model call.

MAIL_DIGEST_SHOW_IGNORED=1 (from the unit) also lists what the local model ignored, for
auditing its judgment during the first weeks.
"""
import datetime, json, os, subprocess
from nobby_harness import paths

LOG = paths.state('gmail/state/log.jsonl')
MARK = paths.state('gmail-digest/last_digest')
NOTIFY = paths.tool('notify.sh')

def entries(since):
    """Log entries newer than `since`. The timestamps are ISO strings, so they compare as text.
    A line that is not JSON (a write cut short) is skipped."""
    out = []
    try: lines = open(LOG).read().splitlines()
    except OSError: return out
    for l in lines:
        try: r = json.loads(l)
        except ValueError: continue
        if r.get('t', '') > since: out.append(r)
    return out

def line(r):
    name = r.get('from', '').split('<')[0].strip().strip('"') or r.get('from', '')
    return f"- {name}: {r.get('summary', '')}" + (' [draft ready]' if r.get('drafted') else '')

def digest(recs, show_ignored=False):
    """The alert text, or '' when there is nothing to report."""
    groups = [('reply', 'Needs your reply', None), ('attention', 'Worth reading', None),
              ('calendar', 'Calendar invites', None), ('scam', 'Suspected scams, not drafted', 15)]
    if show_ignored: groups.append(('ignore', 'Ignored, check the judgment', 15))
    parts = []
    for cat, title, limit in groups:
        rs = [r for r in recs if r.get('category') == cat]
        if rs: parts.append(f'{title} ({len(rs)}):\n' + '\n'.join(line(r) for r in rs[:limit]))
    return '\n\n'.join(parts)

def main():
    last = open(MARK).read().strip() if os.path.exists(MARK) else ''
    now = datetime.datetime.now().isoformat(timespec='seconds')
    text = digest(entries(last), os.environ.get('MAIL_DIGEST_SHOW_IGNORED') == '1')
    if text:
        # ntfy caps a message at 4096 bytes; stay under it.
        subprocess.run([NOTIFY, 'Mail digest', text.encode()[:3800].decode('utf-8', 'ignore'), '3'], timeout=30, check=True)
    # last_digest is updated only after the alert was sent, so a failed alert is retried by the next run.
    os.makedirs(os.path.dirname(MARK), exist_ok=True)
    open(MARK, 'w').write(now)

if __name__ == '__main__':
    main()
