# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The approval service: shows waiting requests on a surface the owner can answer from, and
writes the owner's answer as the same decision file nobby approvals writes.

It decides nothing. What counts as approved, the hash, expiry and the owner's rules are in
approval.py, and every answer goes through approval.decide(). A request this service never saw
is still answered from the terminal, and when the service is stopped nothing is approved.
The design is docs/design/approval-service.md.

A click counts only when all of these hold:
  1. The person who clicked is on the owner's list ([approvers]).
  2. The message that was clicked is the one this service posted for that request. That is
     checked against this service's own record, never against what the click says.
  3. The request is still open, and what it asks is what the button was created for.

A surface is one file in nobby_harness/surfaces: it shows a request to the people who may answer,
replaces it with its settled form, reminds, reads clicks. This file knows no surface by name.

Settings: the secret "approval-<surface>" holds the surface's secrets; the plain file
/etc/nobby-agents/approval-service.conf holds the rest:

    [service]
    remind = 6h          (how long before a request expires; this is the default; "off" for none)

    [slack]
    channel = <channel id>

    [approvers]
    <login> = <that person's id on the surface>
"""
import importlib, json, os, sys, time
from . import approval, config, paths

IDLE = 5            # seconds between polls of the requests when no event arrives
RETRY = 60          # after a surface failure, do not call the surface for this long
KEEP = 14 * 86400   # forget a settled request's record after this long
SERVICE = {'remind': 'optional'}
REMIND = '6h'       # the default when the owner's file sets none; 'off' for no reminder

def describe(result):
    """One line for how a request ended."""
    s, by = result.state, result.by
    if s == 'approved': return f'Approved by your rules ({result.rule})' if by == 'policy' else f'Approved by {by}'
    if s == 'denied':
        if by == 'policy': return f'Denied by your rules ({result.rule})'
        return f'Denied by {by}' + (f': {result.reason}' if result.reason else '')
    return {'expired': 'Expired without an answer', 'withdrawn': 'Withdrawn by the agent',
            'used': 'Approved, and the agent has acted'}.get(s, s)

class Service:
    def __init__(self, surface, approvers, remind=None, log=print, now=time.time):
        """approvers: {login: that person's id on the surface}. remind: seconds before a request
        expires, or None for no reminder."""
        self.surface, self.remind, self.log, self.now = surface, remind, log, now
        self.logins = {id: login for login, id in approvers.items()}
        self.path = paths.approval_service('shown.json')
        self.shown = self._load()
        self.quiet_until = 0

    # -- the record of what was shown where: {request id: {hash, ref, req, shown_at, reminded, settled, settled_at}}
    def _load(self):
        try:
            with open(self.path) as f: data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError: return {}
        except (OSError, ValueError) as e:
            raise SystemExit(f'approval-service: {self.path} cannot be read ({type(e).__name__}); it is not replaced, because without it a click cannot be checked')
    def _save(self):
        tmp = self.path + '.new'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f: json.dump(self.shown, f, indent=1)
        os.replace(tmp, self.path)

    def _surface(self, what, call, *args):
        """One call to the surface -> its answer, or None when it failed (and the surface is then
        left alone for a while)."""
        try: return call(*args) or True
        except self.surface.Failed as e:
            self.quiet_until = self.now() + RETRY
            self.log(f'approval-service: could not {what} ({e}); retrying in {RETRY} seconds')
            return None

    def step(self):
        """Reconcile the surface with the requests: show what waits and was not shown, settle what no longer waits,
        remind once."""
        now = self.now()
        if now < self.quiet_until: return
        requests = {r['id']: r for r in approval.all_requests()}
        for id, req in requests.items():
            result, rec = approval.stands(req), self.shown.get(id)
            if rec and not rec['settled'] and rec['hash'] != req['hash']:
                # The agent now asks for something different under the same key: the old message is retired.
                if not self._surface('retire a replaced request', self.surface.settle, rec['ref'], rec['req'], 'Replaced: the agent now asks for something different'): return
                self.log(f'approval-service: {id[:8]} replaced by a new request'); rec = None; del self.shown[id]; self._save()
            if result.pending:
                if rec is None:
                    ref = self._surface('show a request', self.surface.show, req, list(self.logins))
                    if not ref: return
                    self.shown[id] = {'hash': req['hash'], 'ref': ref, 'req': req, 'shown_at': int(now), 'reminded': False, 'settled': None, 'settled_at': None}
                    self._save(); self.log(f'approval-service: showed {id[:8]} ({req["agent"]} {req["action"]})')
                elif (self.remind and not rec['reminded'] and req['expires_at'] - now <= self.remind
                      and req['expires_at'] - req.get('asked_at', now) >= 2 * self.remind):
                    for person in self.logins:
                        if not self._surface('remind', self.surface.remind, rec['ref'], req, person): return
                    rec['reminded'] = True; self._save(); self.log(f'approval-service: reminded about {id[:8]}')
            elif rec and not rec['settled']:
                self._settle(id, describe(result))
                if now < self.quiet_until: return
        for id in [i for i, rec in self.shown.items() if rec['settled'] and (i not in requests or now - (rec['settled_at'] or 0) > KEEP)]:
            del self.shown[id]; self._save()

    def _settle(self, id, line):
        rec = self.shown[id]
        if self._surface('update a settled request', self.surface.settle, rec['ref'], rec['req'], line):
            rec['settled'], rec['settled_at'] = line, int(self.now()); self._save()
            self.log(f'approval-service: {id[:8]} {line}')

    def _tell(self, click, text):
        self._surface('acknowledge a click', self.surface.tell, click, text)

    def clicked(self, click):
        """A click from the surface. Returns the decision written, or None when it did not count."""
        login = self.logins.get(click.user)
        if not login:
            self.log(f'approval-service: a click by someone not on the list ({click.user}); nothing done')
            self._tell(click, f'You are not on the list of people who may answer. {self.surface.identity(click)} Nothing was done.')
            return None
        rec = self.shown.get(click.request)
        if not rec or rec['ref'] != click.ref:
            self.log(f'approval-service: a click on a message this service did not post for {str(click.request)[:8]}; nothing done')
            self._tell(click, 'That is not a request message this service posted. Nothing was done.')
            return None
        if rec['settled']:
            self._tell(click, f'This was already settled: {rec["settled"]}. Nothing was done.'); return None
        req = next((r for r in approval.all_requests() if r['id'] == click.request), None)
        if not req or req['hash'] != click.hash or rec['hash'] != click.hash:
            self._tell(click, 'The agent has since asked for something different, so this message is out of date. Nothing was done.')
            return None
        try:
            result = approval.decide(req, click.decision, f'{login} via {self.surface.NAME}')
        except approval.Refused as e:
            self._tell(click, f'Not recorded: {e}.'); return None
        except approval.NotAllowed as e:
            self.log(f'approval-service: THE DECISION COULD NOT BE WRITTEN ({e})')
            self._tell(click, 'Your answer could not be recorded on the machine. Nothing was done. Answer from the terminal.')
            return None
        self.log(f'approval-service: {click.request[:8]} {result.state} by {login} via {self.surface.NAME}')
        self._settle(click.request, describe(result))
        return result.state

    def status(self):
        """For nobby check: is it running, connected, and is anything waiting unshown."""
        try:
            with open(paths.approval_service('status.json.new'), 'w') as f:
                json.dump({'pid': os.getpid(), 'at': int(self.now()), 'connected': bool(self.surface.connected),
                           'surface': self.surface.NAME, 'shown': sum(1 for r in self.shown.values() if not r['settled'])}, f)
            os.replace(paths.approval_service('status.json.new'), paths.approval_service('status.json'))
        except OSError: pass

    def run(self):
        """Until stopped. The surface's events drive it: a click is handled at once, and the
        requests are polled after every event, which is at least every IDLE seconds."""
        self.step(); self.status()
        for kind, what in self.surface.events(IDLE):
            if kind == 'click': self.clicked(what)
            self.step(); self.status()

def settings():
    """-> (surface module, its private settings, its plain settings, approvers, remind seconds)."""
    plain = config.load('approval-service')
    names = [n for n in plain if n not in ('service', 'approvers')]
    if len(names) != 1: raise config.ConfigError('approval-service: exactly one surface section is needed, for example [slack]')
    name = names[0]
    try: module = importlib.import_module(f'nobby_harness.surfaces.{name}')
    except ImportError: raise config.ConfigError(f'approval-service: there is no surface called "{name}"') from None
    source = paths.etc('approval-service.conf')
    config.check(plain[name], module.PLAIN, source, name)
    service = config.check(plain.get('service', {}), SERVICE, source, 'service')
    approvers = plain.get('approvers') or {}
    if not approvers: raise config.ConfigError(f'{source} [approvers]: nobody may answer; add a line "<login> = <their id on {name}>"')
    if len(set(approvers.values())) != len(approvers): raise config.ConfigError(f'{source} [approvers]: one id is listed for two logins')
    word = service.get('remind') or REMIND
    remind = None if word == 'off' else approval.seconds(word, 'remind')
    # The surface's secrets must come as a secret granted to this unit, never from a plain file.
    d, item = os.environ.get('CREDENTIALS_DIRECTORY'), f'approval-{name}'
    if not d or not os.path.isfile(os.path.join(d, item)):
        raise config.ConfigError(f'the secret "{item}" is not granted to this run')
    private = config.load(item)
    if name not in private: raise config.ConfigError(f'secret "{item}": no [{name}] section')
    config.check(private[name], module.PRIVATE, f'secret "{item}"', name)
    return module, private[name], plain[name], approvers, remind

def main(argv=None):
    def log(*a): print(*a, flush=True)
    module = None
    try:
        module, private, plain, approvers, remind = settings()
        os.makedirs(paths.approval_service(), mode=0o700, exist_ok=True)
        Service(module.Surface(private, plain, log), approvers, remind, log).run()
    except (config.ConfigError, approval.Refused) as e:
        print(f'approval-service: {e}', file=sys.stderr); return 2
    except approval.NotAllowed as e:
        print(f'approval-service: {e}; is this user in nobby-approvers?', file=sys.stderr); return 1
    except KeyboardInterrupt: return 0
    except Exception as e:
        if not isinstance(e, getattr(getattr(module, 'Surface', None), 'Failed', ())): raise
        print(f'approval-service: {e}', file=sys.stderr); return 1
    return 0
