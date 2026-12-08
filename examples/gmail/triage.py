#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Gmail triage: a local model sorts new mail, Claude drafts the replies, nothing is sent.

Per run:
  1. Lists recent inbox mail (Primary tab, last 2 days, not sent by the owner).
  2. Skips anything already handled (state/processed.json).
  3. Calendar invitations are filed as "calendar" with no model call, no draft and no alert.
  4. Everything else is sorted by a local model into reply / attention / ignore, with an "ask"
     flag and a one-line summary. Code then checks two scam signals from headers the model never
     sees and overrides the model with "scam" when either fires. Scam is never drafted.
  5. For "reply" mail, Claude (headless, every tool off) writes a draft in the owner's voice and
     the draft is saved in Gmail on the right thread.
  6. Every decision is appended to state/log.jsonl (digest.py reads it), and anything that needs
     the owner is pushed as an alert.

What keeps it safe:
  - It never sends. No code path calls send. The limit of that guarantee: Gmail has no
    drafts-only permission, and the gmail.compose scope used here would allow sending. The
    guarantee is this code, not the token.
  - Mail is untrusted input. Both prompts tell the model not to follow instructions inside it,
    Claude runs with no tools and no MCP servers, and the rules that matter (what may be
    ignored, what is a scam, who the mail is addressed to) are decided in code, not by a model.
  - Claude drafts are capped per day.

Configuration, all from the unit:
  MAIL_SORT_MODEL    the local model's name, as the local endpoint knows it (required)
  MAIL_SORT_URL      the endpoint; default is nobby_harness.local_call's
  MAIL_DRAFT_CAP     Claude drafts per calendar day; default 15
  secrets            gmail-address (the owner's address), priority-domains (optional: sender
                     domains that are never ignored and alert louder, one per line)
The owner's name and voice come from <etc>/gmail/voice.md.

Usage:  triage.py            a normal run (agent-gmail.service)
        triage.py --dry-run  sort and print the decisions; no drafts, no alerts, no state saved
"""
import base64, datetime, email.utils, json, os, re, subprocess, sys
from email.mime.text import MIMEText
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from nobby_harness import claude_call, local_call, paths, prompt, settings

D = os.path.dirname(os.path.abspath(__file__))     # this agent's code
S = paths.state('gmail/state')                     # its state
TOKEN = paths.state('gmail/token.json')
VOICE, VOICE_DEFAULT = paths.etc('gmail/voice.md'), f'{D}/voice.default.md'
NOTIFY = paths.tool('notify.sh')
DRY = '--dry-run' in sys.argv
DRAFT_CAP = int(os.environ.get('MAIL_DRAFT_CAP') or 15)

# ---- Small helpers ---------------------------------------------------------------------------
def load(name, default):
    """A JSON state file, or default when it is missing or unreadable."""
    try: return json.load(open(f'{S}/{name}'))
    except (OSError, ValueError): return default

def save(name, obj):
    json.dump(obj, open(f'{S}/{name}', 'w'))

def notify(title, msg, prio=3):
    """Alert the owner (priority 1 to 5). Nothing is sent in a dry run."""
    if not DRY: subprocess.run([NOTIFY, title, msg, str(prio)], timeout=30)

def optional_list(name):
    """A secret that a unit may leave out."""
    if not os.path.exists(os.path.join(os.environ.get('CREDENTIALS_DIRECTORY', ''), name)): return []
    return settings.get_list(name)

# ---- Gmail -----------------------------------------------------------------------------------
def gmail():
    """A Gmail client from token.json (made once by auth.py). The access token is refreshed and
    saved again when it has expired."""
    c = Credentials.from_authorized_user_file(TOKEN)
    if not c.valid and c.refresh_token:
        c.refresh(Request()); open(TOKEN, 'w').write(c.to_json())
    return build('gmail', 'v1', credentials=c, cache_discovery=False)

def _decode(part):
    return base64.urlsafe_b64decode(part['body']['data']).decode('utf-8', 'replace')

def _find(payload, mime):
    """The first part of this type that has a body, depth first."""
    if payload.get('mimeType') == mime and payload.get('body', {}).get('data'): return payload
    for p in payload.get('parts') or []:
        f = _find(p, mime)
        if f: return f
    return None

def body_text(payload):
    """The message's text/plain part wherever it sits; else its HTML part with the tags stripped."""
    p = _find(payload, 'text/plain')
    if p: return _decode(p)
    p = _find(payload, 'text/html')
    return re.sub(r'<[^>]+>', ' ', _decode(p)) if p else ''

def is_calendar_invite(payload):
    """True when any part is a calendar object. An invitation carries one; a person asking to
    meet does not."""
    mt = (payload.get('mimeType') or '').lower(); fn = (payload.get('filename') or '').lower()
    if mt in ('text/calendar', 'application/ics') or fn.endswith('.ics'): return True
    return any(is_calendar_invite(p) for p in payload.get('parts') or [])

def html_links(payload):
    """Link targets from the HTML parts, in order, no repeats. The plain-text part often leaves
    links out, and a drafting model that cannot see a link will say it is missing."""
    out = []
    if payload.get('mimeType') == 'text/html' and payload.get('body', {}).get('data'):
        for u in re.findall(r'href=["\'](https?://[^"\']+)', _decode(payload)):
            u = u.replace('&amp;', '&')
            if u not in out: out.append(u)
    for p in payload.get('parts') or []:
        for u in html_links(p):
            if u not in out: out.append(u)
    return out

# ---- Decided in code, not by a model ----------------------------------------------------------
def position(owner, name, to, cc):
    """Where the owner sits on the message. Read from the headers because a model asked to work
    this out from the text gets it wrong often enough to matter."""
    def addrs(v): return {a.lower() for _, a in email.utils.getaddresses([v or ''])}
    if owner in addrs(to): return f'{name} is a direct recipient (on the To line).'
    if owner in addrs(cc): return f'{name} is only on Cc.'
    return f'{name} is not on To or Cc (Bcc, a mailing list, or a forward).'

INVISIBLE = re.compile('[​‌‍⁠﻿­]')   # zero-width characters, soft hyphen

def scam_signals(h, subj, frm, mid='', thread_id=''):
    """Reasons to call a message a scam, from its headers. An empty list means none.
      - A fake reply: the subject says Re: or Fwd: but nothing came before it. No In-Reply-To,
        no References, no Thread-Index, and Gmail started a new thread with this message. A cold
        message dressed as a reply reads like a person waiting for an answer, which is exactly
        what the sorting prompt sends to "reply".
      - Invisible characters in the subject or the sender, which exist to get past filters.
    SPF, DKIM and DMARC results are not signals: bulk senders pass all three and real people
    fail them. main() logs them for audit only."""
    out = []
    if (re.match(r'\s*(re|fwd?|fw)\s*:', subj, re.I) and not h.get('in-reply-to') and not h.get('references')
            and not h.get('thread-index') and (not mid or mid == thread_id)):
        out.append('fake reply (Re: with no earlier message)')
    if INVISIBLE.search(subj) or INVISIBLE.search(frm):
        out.append('invisible characters in the subject or sender')
    return out

def is_bulk(h):
    return 'list-unsubscribe' in h or h.get('precedence', '').lower() in ('bulk', 'list', 'junk')

def settle(c, signals, priority, bulk):
    """The model's answer after the code's rules. Returns the final category.
      - A scam signal overrides the model, except for a priority sender.
      - "ignore" stands only for bulk mail from a sender that is not a priority sender. Mail a
        person wrote is never ignored, whatever the model said.
      - Any category the model invented becomes "attention": the owner still sees it."""
    cat = c.get('category')
    if cat not in ('reply', 'attention', 'ignore', 'calendar'): cat = 'attention'
    if signals and cat != 'calendar': cat = 'scam'
    if cat == 'ignore' and (priority or not bulk): cat = 'attention'
    if cat == 'scam' and priority: cat = 'attention'
    return cat

# ---- The two model calls ----------------------------------------------------------------------
def classify(name, where, frm, subj, text, to='', cc=''):
    """Ask the local model for {"category", "ask", "summary"}. The prompt is sort.md, filled
    from the owner's file. Temperature 0, output constrained to JSON."""
    model = os.environ.get('MAIL_SORT_MODEL')
    if not model: raise SystemExit('triage: MAIL_SORT_MODEL is not set (the unit sets it)')
    rules = prompt.build(f'{D}/sort.md', VOICE, VOICE_DEFAULT).replace('[position]', where)
    r = local_call.chat('gmail', {
        'model': model, 'temperature': 0, 'max_tokens': 200,
        'response_format': {'type': 'json_object'},
        'messages': [{'role': 'user', 'content':
            f'{rules}\n\nFrom: {frm}\nTo: {to}\nCc: {cc}\nSubject: {subj}\n\n{text[:6000]}'}]},
        timeout=300, url=os.environ.get('MAIL_SORT_URL') or local_call.URL)   # 300s covers a cold model load
    try: out = json.loads(r['choices'][0]['message']['content'])
    except (KeyError, IndexError, ValueError): out = {}
    return out if isinstance(out, dict) else {}

def draft_with_claude(name, frm, subj, text):
    """The reply, drafted by headless Claude Code with every tool and MCP server off: it can
    read the message on stdin and write text, nothing else. Runs in the agent's own work directory
    so no instructions file from another directory is picked up. None on any failure; the message
    is then logged without a draft."""
    work = paths.state('gmail/work')
    system = prompt.write(f'{D}/prompt.md', VOICE, f'{work}/system.md', VOICE_DEFAULT)
    return claude_call.run('gmail', ['--tools', '', '--strict-mcp-config', '--system-prompt-file', system,
                                     f"Draft {name}'s reply to the email on stdin."],
                           input=f'From: {frm}\nSubject: {subj}\n\n{text[:12000]}', timeout=300, cwd=work)

def create_draft(g, thread_id, frm, subj, message_id, text):
    """Save the draft as a reply on the original thread. Nothing is sent."""
    m = MIMEText(text)
    m['To'] = frm; m['Subject'] = subj if subj.lower().startswith('re:') else f'Re: {subj}'
    if message_id: m['In-Reply-To'] = message_id; m['References'] = message_id
    raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
    g.users().drafts().create(userId='me', body={'message': {'raw': raw, 'threadId': thread_id}}).execute()

# ---- One run ---------------------------------------------------------------------------------
def main():
    os.makedirs(S, exist_ok=True)
    owner = settings.get('gmail-address').lower()
    priority_domains = tuple(d.lower() for d in optional_list('priority-domains'))
    name = prompt.read(VOICE if os.path.exists(VOICE) else VOICE_DEFAULT).get('name') or 'the owner'
    g = gmail()
    done = set(load('processed.json', []))
    today = datetime.date.today().isoformat()
    used = load('budget.json', {}).get(today, 0)   # Claude drafts used today

    # "newer_than:2d" bounds the work per run; the processed set prevents repeats.
    msgs = g.users().messages().list(userId='me', q='in:inbox category:primary newer_than:2d -from:me',
                                     maxResults=50).execute().get('messages', [])
    # Only the newest message in a thread gets a draft; the list is newest first.
    newest = {}
    for x in msgs: newest.setdefault(x['threadId'], x['id'])

    for mid in reversed([x['id'] for x in msgs]):   # oldest first, so the log reads in order
        if mid in done: continue
        m = g.users().messages().get(userId='me', id=mid, format='full').execute()
        h = {x['name'].lower(): x['value'] for x in m['payload'].get('headers', [])}
        frm, subj = h.get('from', ''), h.get('subject', '(no subject)')
        text = body_text(m['payload']) or m.get('snippet', '')
        links = html_links(m['payload'])
        if links: text += '\n\nLinks in this email:\n' + '\n'.join(links[:25])

        if is_calendar_invite(m['payload']):
            c, signals = {'category': 'calendar', 'summary': subj[:120]}, []
        else:
            c = classify(name, position(owner, name, h.get('to'), h.get('cc')), frm, subj, text, h.get('to', ''), h.get('cc', ''))
            signals = scam_signals(h, subj, frm, mid, m['threadId'])
        addr = email.utils.parseaddr(frm)[1].lower()
        priority = bool(priority_domains) and addr.endswith(priority_domains)
        cat = settle(c, signals, priority, is_bulk(h))
        ask = bool(c.get('ask')) and cat not in ('scam', 'calendar')
        summary = str(c.get('summary') or '')[:200]
        if cat == 'scam': summary = f"{'; '.join(signals)}. {summary}".strip()

        drafted = False
        if cat == 'reply' and used < DRAFT_CAP and not DRY and newest.get(m['threadId']) == mid:
            t = draft_with_claude(name, frm, subj, text)
            if t:
                create_draft(g, m['threadId'], frm, subj, h.get('message-id'), t)
                drafted = True; used += 1

        # The decision log: one JSON object per line. The digest reads it; it is also the audit trail.
        rec = {'t': datetime.datetime.now().isoformat(timespec='seconds'), 'id': mid, 'from': frm, 'subject': subj,
               'category': cat, 'ask': ask, 'priority': priority, 'summary': summary, 'drafted': drafted,
               'scam_signals': signals,
               'auth': dict(re.findall(r'\b(spf|dkim|dmarc)=(\w+)', h.get('authentication-results', '')))}
        if DRY: print(json.dumps(rec)); continue
        open(f'{S}/log.jsonl', 'a').write(json.dumps(rec) + '\n')
        # Progress is saved after every message and before the alert, so a crash later in the
        # run cannot draft or alert the same message twice.
        done.add(mid)
        save('processed.json', sorted(done)[-2000:]); save('budget.json', {today: used})

        # Alert now for what needs the owner; the rest waits for the digest. A suspected scam
        # gets one low-priority alert so the call can be audited.
        who = email.utils.parseaddr(frm)[0] or addr
        if cat == 'scam':
            notify(f'Suspected scam: {who}', f'{subj}\n{summary}', 2)
        elif cat != 'calendar' and (priority or ask or cat == 'reply'):
            notify(f"{'Reply' if cat == 'reply' else 'Attention'}: {who}",
                   f'{subj}\n{summary}' + ('\nDraft ready in Gmail.' if drafted else ''), 4 if priority else 3)

if __name__ == '__main__':
    main()
