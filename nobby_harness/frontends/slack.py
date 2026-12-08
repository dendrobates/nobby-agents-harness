# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Frontend: Slack. How an approval request looks there, and what a click on it says.

This file knows Slack and nothing about deciding. It builds the message for a request, posts and
updates it, and reads a click into plain facts. Whether the click counts (who clicked, whether
this is the message that was posted, whether the request is still open) is the approval
service's to decide, not this file's. The design is docs/design/approval-service.md.

Rules this file keeps:
- What an agent wrote is shown as plain text, never as Slack markup. A summary or an email
  cannot make a link, a mention or a button look like something it is not.
- Buttons only when everything was shown. A yes covers the whole request; if the text does not
  fit, the message says so and has no buttons.
- A button carries the request's id and the hash of exactly what was shown.
- A waiting request mentions the people who may answer it. Slack alerts a phone for a mention
  under its default settings; a plain message in a channel alerts nobody unless each person has
  changed that channel's setting on each device.
"""
import re, time
from nobby_harness import slack_api

BLOCK = 3000            # Slack's limit for the text of one section block
SHOWN = 12000           # the most detail a message with buttons shows; longer is answered from the terminal
SUMMARY = 300
APPROVE, DENY = 'nobby-approve', 'nobby-deny'

def _plain(text): return {'type': 'plain_text', 'text': text, 'emoji': False}
def _mrkdwn(text): return {'type': 'mrkdwn', 'text': text}
def _escape(text): return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
def _when(t): return f'<!date^{int(t)}^{{date_short_pretty}} {{time}}|{time.strftime("%Y-%m-%d %H:%M", time.localtime(t))}>'

def mentions(people):
    """The people who may answer, as Slack mentions. Anything that is not a member id is left out."""
    return ' '.join(f'<@{p}>' for p in people or () if re.fullmatch(r'[UW][A-Z0-9]{2,}', str(p)))

def pieces(text, size=BLOCK):
    """The text in order, in chunks of at most `size` characters, split at line ends where possible."""
    out, text = [], str(text)
    while len(text) > size:
        cut = text.rfind('\n', 0, size + 1)
        if cut <= 0: cut = size
        out.append(text[:cut]); text = text[cut:].lstrip('\n') if text[cut:cut + 1] == '\n' else text[cut:]
    if text.strip(): out.append(text)
    return out

def fits(req):
    """True when a message can show the whole request, so it may carry buttons."""
    return len(str(req.get('detail') or '')) <= SHOWN and len(str(req.get('summary') or '')) <= SUMMARY

def _body(req):
    """The blocks that show the request itself: summary, the facts, the detail."""
    summary, detail = str(req.get('summary') or ''), str(req.get('detail') or '')
    facts = f"`{_escape(req['agent'])}` asks to `{_escape(req['action'])}`  ·  effects: {_escape(', '.join(req['effects']))}"
    blocks = [{'type': 'section', 'text': _plain(summary[:SUMMARY] or '(no summary)')},
              {'type': 'context', 'elements': [_mrkdwn(facts)]}]
    blocks += [{'type': 'section', 'text': _plain(p)} for p in pieces(detail[:SHOWN])]
    return blocks

def waiting(req, people=()):
    """The message for a request that waits for a person -> (text, blocks). text is what a phone's
    notification shows. people: the ids of those who may answer; they are mentioned."""
    who = mentions(people)
    blocks = ([{'type': 'section', 'text': _mrkdwn(f'{who} an agent asks for your answer.')}] if who else []) + _body(req)
    if fits(req):
        value = f"{req['id']}:{req['hash']}"
        blocks.append({'type': 'context', 'elements': [_mrkdwn(f"Expires {_when(req['expires_at'])}. Nothing happens without an answer.")]})
        blocks.append({'type': 'actions', 'elements': [
            {'type': 'button', 'action_id': APPROVE, 'style': 'primary', 'text': _plain('Approve'), 'value': value,
             'confirm': {'title': _plain('Approve this?'), 'text': _plain('The agent will do exactly what is shown.'),
                         'confirm': _plain('Approve'), 'deny': _plain('Back')}},
            {'type': 'button', 'action_id': DENY, 'style': 'danger', 'text': _plain('Deny'), 'value': value}]})
    else:
        blocks.append({'type': 'context', 'elements': [_mrkdwn(
            f"This is longer than a message can show, so it cannot be answered here. Expires {_when(req['expires_at'])}. "
            f"On the machine: `nobby approvals show {_escape(str(req['id'])[:8])}`")]})
    # Slack reads this text as markup, so what the agent wrote is escaped here too.
    return f"{who} Approval needed: {_escape(str(req.get('summary') or '')[:SUMMARY])}".strip(), blocks

def settled(req, line):
    """The same message once it no longer waits: the request, and one line saying how it ended.
    No buttons. `line` is the service's own text, for example 'Approved by rick via slack'."""
    blocks = _body(req) + [{'type': 'context', 'elements': [_mrkdwn(f'*{_escape(line)}*')]}]
    return f"{_escape(line)}: {_escape(str(req.get('summary') or '')[:SUMMARY])}", blocks

def post(token, channel, req, people=()):
    """Show a waiting request -> the message's ts, which with the channel names it from then on."""
    text, blocks = waiting(req, people)
    return slack_api.call('chat.postMessage', token, channel=channel, text=text, blocks=blocks, unfurl_links=False, unfurl_media=False)['ts']

def settle(token, channel, ts, req, line):
    """Replace a posted request with its settled form."""
    text, blocks = settled(req, line)
    slack_api.call('chat.update', token, channel=channel, ts=ts, text=text, blocks=blocks)

def remind(token, channel, ts, member, req):
    """One reply under the request that mentions the owner."""
    slack_api.call('chat.postMessage', token, channel=channel, thread_ts=ts,
                   text=f"<@{_escape(member)}> this still waits for your answer. It expires {_when(req['expires_at'])}.")

class Click:
    """What a button click says, as plain facts. Nothing here has been checked.
    .ref names the message that was clicked, in the form show() returns."""
    def __init__(self, user, channel, ts, decision, request, hash, response_url):
        self.user, self.channel, self.ts, self.decision = user, channel, ts, decision
        self.request, self.hash, self.response_url = request, hash, response_url
        self.ref = {'channel': channel, 'ts': ts}

def click(payload):
    """A Socket Mode 'interactive' payload -> Click, or None when it is not one of our buttons on
    a message."""
    if not isinstance(payload, dict) or payload.get('type') != 'block_actions': return None
    actions = payload.get('actions')
    if not isinstance(actions, list) or len(actions) != 1 or not isinstance(actions[0], dict): return None
    decision = {APPROVE: 'approved', DENY: 'denied'}.get(actions[0].get('action_id'))
    request, _, hash = str(actions[0].get('value') or '').partition(':')
    box = payload.get('container') if isinstance(payload.get('container'), dict) else {}
    user = (payload.get('user') or {}).get('id') if isinstance(payload.get('user'), dict) else None
    if not decision or not request or not hash or box.get('type') != 'message' or box.get('is_ephemeral'): return None
    channel, ts = box.get('channel_id'), box.get('message_ts')
    if not all(isinstance(x, str) and x for x in (user, channel, ts)): return None
    return Click(user, channel, ts, decision, request, hash, payload.get('response_url'))

def tell(click, text):
    """A line only the person who clicked can see. The request's message is left as it is."""
    slack_api.respond(click.response_url, response_type='ephemeral', replace_original=False, text=text)

# ---- The frontend as the approval service uses it. The service knows these names and no Slack.

PRIVATE = {'bot_token': 'required secret', 'app_token': 'required secret'}    # the secret's [slack]
PLAIN = {'channel': 'required'}                                                # the plain file's [slack]

class Frontend:
    NAME = 'slack'
    Failed = slack_api.SlackError     # what every call below raises when Slack returns an error or cannot be reached

    def __init__(self, private, plain, log=lambda *a: None):
        self.bot, self.channel, self.log = private['bot_token'], plain['channel'], log
        self.socket = slack_api.Socket(private['app_token'], log=log)

    connected = property(lambda self: self.socket.connected)

    def show(self, req, people=()):
        """Post a waiting request, addressed to the people who may answer -> a ref that names the
        message from then on."""
        return {'channel': self.channel, 'ts': post(self.bot, self.channel, req, people)}
    def settle(self, ref, req, line): settle(self.bot, ref['channel'], ref['ts'], req, line)
    def remind(self, ref, req, person): remind(self.bot, ref['channel'], ref['ts'], person, req)
    def tell(self, click, text): tell(click, text)
    def identity(self, click): return f'Your Slack member id is {click.user}.'

    def events(self, idle):
        """Yields ('click', Click), ('connected', None) and ('idle', None). Never returns."""
        for kind, payload in self.socket.events(idle):
            if kind == 'interactive':
                c = click(payload)
                if c: yield 'click', c
            elif kind in ('idle', 'connected'): yield kind, None
