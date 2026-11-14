# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Approvals: an agent asks its owner before it acts. Design: docs/approvals.md.

    from nobby_harness import approval

    a = approval.ask('scheduler', 'send-reply', key=thread_id,
                     effects=['reaches-outside', 'cannot-undo'],
                     summary='Reply to the sender with three meeting times',
                     detail=reply_text, expires='2d')
    if a.approved:
        if approval.take('scheduler', 'send-reply', thread_id): send(reply_text)
    elif a.pending:  pass          # no answer yet; the next run asks again and gets this request
    else:            give_up()     # denied, expired, withdrawn or already used

take() hands an approval out exactly once, and the agent takes it before it acts. If the run dies
between taking and acting, the action is lost and nothing is done twice, which is the right way
to fail for something that cannot be undone.

Asking does not wait. The agent files a request and ends its run; a later run asks again with the
same key and reads the answer. The agent always asks. Whether a person is asked is the owner's
policy, the settings called `approvals` (read through config.py):

    [effects]
    reaches-outside = ask

    [standing]
    scheduler.send-reply = approve

    [limits]
    longest = 7d

Each line is `ask`, `approve` or `deny`. Two lines are settled in this order: any `deny` wins;
otherwise the action's own [standing] line; otherwise the strictest of its effects. An effect or
action with no line is `ask`, and so is everything when there are no settings at all.
A person's answer to one request stands over a standing approval, so a no to this request is not
undone by a rule that says yes in general. A `deny` in the rules stands over everything.

Files, under paths.approvals(<agent>), a root of its own outside the agents' state:
  requests/<id>.json    written by the agent. What it asked, and how policy settled it if it did.
  decisions/<id>.json   written by a person, with nobby-approve. No agent can write here.
Both folders are made for an agent by the administrator, never by the agent: the agent is granted
its own requests folder to write and its own decisions folder to read, and nothing else there.
A decision counts only while its hash matches the request, so an approval covers exactly what was
shown: change the summary, the detail or the effects and the question is open again.

This first form is cooperative. It organizes agents that ask; it does not stop one that acts
without asking. See "The destination" in the design.
"""
import hashlib, json, os, re, time
from . import config, notify, paths

EFFECTS = ('leaves-machine', 'reaches-outside', 'cannot-undo', 'spends', 'personal-data', 'deletes')
WORDS = ('ask', 'approve', 'deny')
SETTINGS = 'approvals'
_UNIT = {'m': 60, 'h': 3600, 'd': 86400}
_now = time.time     # tests replace this

class Refused(ValueError):
    """The request cannot be filed as written: the caller has to change it."""

class NotSetUp(RuntimeError):
    """This agent has no approvals folder it can write. An administrator has to make it."""

class Result:
    """How a request stands. state is pending, approved, denied, expired, withdrawn or used."""
    def __init__(self, state, id, by=None, at=None, reason=None, rule=None):
        self.state, self.id, self.by, self.at, self.reason, self.rule = state, id, by, at, reason, rule
    approved = property(lambda self: self.state == 'approved')
    pending = property(lambda self: self.state == 'pending')
    def __repr__(self): return f'<approval {self.id} {self.state}' + (f' by {self.by}' if self.by else '') + '>'

def seconds(text, what='a length of time'):
    """'30m', '12h' or '2d' -> seconds."""
    m = re.fullmatch(r'(\d+)([mhd])', str(text))
    if not m or int(m.group(1)) == 0: raise Refused(f'{what} is written like 30m, 12h or 2d')
    return int(m.group(1)) * _UNIT[m.group(2)]

def request_id(agent, action, key):
    return hashlib.sha256('\0'.join((agent, action, key)).encode()).hexdigest()[:16]

def content_hash(agent, action, key, effects, summary, detail):
    """The hash a decision has to carry. It covers everything the owner was shown."""
    return hashlib.sha256(json.dumps([agent, action, key, sorted(effects), summary, detail]).encode()).hexdigest()

def folder(agent, kind): return paths.approvals(agent, kind)

def _read(path):
    try:
        with open(path) as f: return json.load(f)
    except (OSError, ValueError): return None

def _write(path, record):
    try:
        with open(path + '.new', 'w') as f: json.dump(record, f, indent=1)
        os.replace(path + '.new', path)
    except (FileNotFoundError, PermissionError):
        raise NotSetUp(f'no approvals folder this agent can write: {os.path.dirname(path)}') from None

def _marker(req): return os.path.join(folder(req['agent'], 'requests'), f"{req['id']}.{req['hash'][:16]}.taken")

def policy():
    """The owner's rules, checked -> {'effects': {...}, 'standing': {...}, 'longest': seconds or None}.
    No settings at all is an empty policy: everything is asked. Settings that are wrong raise
    ConfigError, so a mistake in the file stops the agent and is never read as permission."""
    try: s = config.load(SETTINGS)
    except config.Missing: return {'effects': {}, 'standing': {}, 'longest': None}
    for section in s:
        if section not in ('effects', 'standing', 'limits'): raise config.ConfigError(f'{SETTINGS}: [{section}] is not a section here')
    effects, standing = s.get('effects', {}), s.get('standing', {})
    for key in effects:
        if key not in EFFECTS: raise config.ConfigError(f'{SETTINGS} [effects]: "{key}" is not an effect')
    for section, lines in (('effects', effects), ('standing', standing)):
        for key, word in lines.items():
            if word not in WORDS: raise config.ConfigError(f'{SETTINGS} [{section}]: "{key}" must be ask, approve or deny')
    for key in standing:
        if key.count('.') != 1 or not all(key.split('.')): raise config.ConfigError(f'{SETTINGS} [standing]: "{key}" is not written <agent>.<action>')
    limits = config.check(s.get('limits', {}), {'longest': 'optional'}, SETTINGS, 'limits')
    try: longest = seconds(limits['longest']) if limits.get('longest') else None
    except Refused: raise config.ConfigError(f'{SETTINGS} [limits]: "longest" is written like 30m, 12h or 2d') from None
    return {'effects': effects, 'standing': standing, 'longest': longest}

def settle(rules, agent, action, effects):
    """What the owner's rules say about this request -> (ask, approve or deny; the line that decided)."""
    own = f'{agent}.{action}'
    for e in effects:
        if rules['effects'].get(e) == 'deny': return 'deny', f'[effects] {e} = deny'
    if own in rules['standing']: return rules['standing'][own], f'[standing] {own} = {rules["standing"][own]}'
    for e in effects:
        if rules['effects'].get(e, 'ask') == 'ask':
            return 'ask', f'[effects] {e} = ask' if e in rules['effects'] else f'no rule for {e}'
    return 'approve', 'every effect is approved: ' + ', '.join(effects)

def _names(agent, action, key):
    for what, value in (('agent', agent), ('action', action)):
        if not isinstance(value, str) or not config.NAME.match(value) or '.' in value: raise Refused(f'the {what} is a name of a-z, 0-9, - and _')
    if not isinstance(key, str) or not key: raise Refused('the key is text that tells this request from the others')

def ask(agent, action, key, effects, summary, detail='', expires=None, priority=3):
    """File a request, or read how the one already filed under this key stands -> Result. Never waits.

    effects   what the action does, from EFFECTS. At least one.
    summary   one line the owner can decide from.   detail   the full text to review.
    expires   how long the question stays open, like '2d'. Required; the owner's limit may shorten it.
    priority  1 to 5, for the alert that tells the owner an answer is wanted."""
    _names(agent, action, key)
    effects = list(dict.fromkeys(effects or ()))
    if not effects: raise Refused('a request must say what the action does: give at least one effect')
    for e in effects:
        if e not in EFFECTS: raise Refused(f'"{e}" is not an effect ({", ".join(EFFECTS)})')
    if not isinstance(summary, str) or not summary.strip(): raise Refused('a request needs a summary the owner can decide from')
    if expires is None: raise Refused('a request must say how long it stays open (expires)')
    open_for = seconds(expires, 'expires')
    rules = policy()
    if rules['longest']: open_for = min(open_for, rules['longest'])

    id, digest, now = request_id(agent, action, key), content_hash(agent, action, key, effects, summary, detail), int(_now())
    path = os.path.join(folder(agent, 'requests'), id + '.json')
    req = _read(path)
    if not req or req.get('hash') != digest:    # new, or the agent now asks for something different
        req = {'id': id, 'agent': agent, 'action': action, 'key': key, 'effects': effects, 'summary': summary,
               'detail': detail, 'hash': digest, 'asked_at': now, 'expires_at': now + open_for}
        _write(path, req)
    result = _stands(req, rules, now)
    # The request keeps the last ruling of the rules only as a record. The rules themselves are read
    # on every ask, never remembered: a standing approval the owner has taken back stops at once.
    ruling = {'decision': result.state, 'rule': result.rule} if result.by == 'policy' else None
    if ruling != ({k: req['policy'][k] for k in ('decision', 'rule')} if req.get('policy') else None):
        if ruling: req['policy'] = {**ruling, 'at': now}
        else: req.pop('policy', None)
        _write(path, req)
    if result.pending and not req.get('alerted'):    # tell the owner an answer is wanted; try again until one alert is accepted
        req['alerted'] = bool(notify.send(f'Approval needed: {summary}', f'{agent} asks to {action}. See it: nobby-approve show {id}', priority))
        if req['alerted']: _write(path, req)
    return result

def _stands(req, rules, now):
    """How this request stands now, by the rules as they are now."""
    id = req['id']
    if req.get('withdrawn_at'): return Result('withdrawn', id, at=req['withdrawn_at'])
    if os.path.exists(_marker(req)): return Result('used', id)
    word, rule = settle(rules, req['agent'], req['action'], req['effects'])
    if word == 'deny': return Result('denied', id, by='policy', at=now, rule=rule)
    d = _read(os.path.join(folder(req['agent'], 'decisions'), id + '.json'))    # a person's answer to exactly this
    if (d and d.get('hash') == req['hash'] and d.get('decision') in ('approved', 'denied')
            and isinstance(d.get('at'), int) and d['at'] <= req['expires_at']):
        return Result(d['decision'], id, by=d.get('by') or 'a person', at=d['at'], reason=d.get('reason'))
    if word == 'approve': return Result('approved', id, by='policy', at=now, rule=rule)
    if now > req['expires_at']: return Result('expired', id, at=req['expires_at'])
    return Result('pending', id)

def take(agent, action, key):
    """Take the approval of the request filed under this key -> True exactly once, and only while
    the request stands approved by the rules and answers as they are at this moment. Call it just
    before acting. Every later call, and every later ask for the same thing, finds it used."""
    _names(agent, action, key)
    req = _read(os.path.join(folder(agent, 'requests'), request_id(agent, action, key) + '.json'))
    if not req or not _stands(req, policy(), int(_now())).approved: return False
    try:
        fd = os.open(_marker(req), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640)
    except FileExistsError: return False
    except (FileNotFoundError, PermissionError):
        raise NotSetUp(f'no approvals folder this agent can write: {folder(agent, "requests")}') from None
    with os.fdopen(fd, 'w') as f: f.write(str(int(_now())))
    return True

def withdraw(agent, action, key):
    """Close a request that no longer matters: the action was done, or it was dropped. After this,
    asking for the same thing under the same key answers `withdrawn`, never `approved`.
    Returns False when there was no such request."""
    _names(agent, action, key)
    path = os.path.join(folder(agent, 'requests'), request_id(agent, action, key) + '.json')
    req = _read(path)
    if not req: return False
    if not req.get('withdrawn_at'): req['withdrawn_at'] = int(_now()); _write(path, req)
    return True

# ---- For nobby-approve, the command a person answers with. An agent has no use for these: it
# ---- cannot write a decision, and it is granted only its own folders.

class NotAllowed(PermissionError):
    """The person running the command may not read the requests or write a decision."""

def all_requests():
    """Every request on this machine, oldest first. A file that names an agent other than the
    one whose folder it is in is left out: the folder is what says who asked."""
    out, root = [], paths.approvals()
    try:
        for agent in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            d = folder(agent, 'requests')
            for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                r = _read(os.path.join(d, name)) if name.endswith('.json') else None
                if isinstance(r, dict) and r.get('agent') == agent and all(k in r for k in ('id', 'action', 'effects', 'hash', 'expires_at')): out.append(r)
    except PermissionError:
        raise NotAllowed('you may not read the requests') from None
    return sorted(out, key=lambda r: r.get('asked_at', 0))

def stands(req):
    """How a request stands now -> Result."""
    return _stands(req, policy(), int(_now()))

def decide(req, decision, by, reason=None):
    """Write a person's answer to a request: 'approved' or 'denied'. A later answer replaces an
    earlier one for as long as the request is still open."""
    if decision not in ('approved', 'denied'): raise Refused('an answer is approved or denied')
    now = int(_now()); state = _stands(req, policy(), now)
    if state.state in ('withdrawn', 'used', 'expired'): raise Refused(f'this request is {state.state}: there is nothing left to answer')
    if state.state == 'denied' and state.by == 'policy': raise Refused(f'the rules deny this ({state.rule}); a yes would not count until that rule is changed')
    path = os.path.join(folder(req['agent'], 'decisions'), req['id'] + '.json')
    try:
        with open(path + '.new', 'w') as f:
            json.dump({'id': req['id'], 'hash': req['hash'], 'decision': decision, 'by': by, 'at': now, 'reason': reason or None}, f, indent=1)
        os.chmod(path + '.new', 0o644)
        os.replace(path + '.new', path)
    except (PermissionError, FileNotFoundError):
        raise NotAllowed(f'you may not write a decision in {os.path.dirname(path)}') from None
    return _stands(req, policy(), now)
