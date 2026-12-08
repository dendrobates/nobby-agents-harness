# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Slack for a service on this machine: Web API calls, and Socket Mode to hear button clicks.

Socket Mode is a WebSocket this machine opens outward, so nothing here listens on a port. There
is no Slack SDK in the Ubuntu archive; this is the small part of one that a service needs.

    from nobby_harness import slack_api
    ts = slack_api.call('chat.postMessage', bot_token, channel=..., text=..., blocks=...)['ts']
    for kind, payload in slack_api.Socket(app_token).events(idle=5):
        ...     # kind is 'interactive' for a click; 'idle' with payload None when nothing arrived

Two tokens, never mixed up: the app-level token (xapp-) only opens the socket; the bot token
(xoxb-) posts and updates messages. Neither ever appears in a failure reason or a log line.

The WebSocket itself is python3-websocket (websocket-client). It is imported only when a real
connection is made, so everything else here is tested without it.
"""
import json, select, time, urllib.parse
from .notify import Failed
from . import post

API = 'https://slack.com/api/'
RESPONSE_HOST = 'hooks.slack.com'     # the only host a click's response_url may name
WAITS = (1, 2, 5, 10, 30, 60)         # seconds between reconnection attempts

class SlackError(Exception):
    """A call Slack refused or that did not reach it. The text is Slack's error code or a short
    reason; it never contains a token."""

def call(method, token, **args):
    """One Web API method -> Slack's response as a dict. Raises SlackError when Slack returns an error."""
    if not str(token or '').strip(): raise SlackError(f'{method}: no token')
    try:
        raw = post.read(API + method, json.dumps(args).encode('utf-8'),
                        {'Content-Type': 'application/json; charset=utf-8', 'Authorization': 'Bearer ' + post.header(token)})
        answer = json.loads(raw)
    except Failed as e: raise SlackError(f'{method}: {e}') from None
    except ValueError: raise SlackError(f'{method}: the response was not JSON') from None
    if not isinstance(answer, dict) or not answer.get('ok'):
        raise SlackError(f"{method}: {str(answer.get('error', 'refused'))[:80] if isinstance(answer, dict) else 'refused'}")
    return answer

def respond(response_url, **payload):
    """Answer the person who clicked, through the response URL their click carried. Only Slack's own
    host is ever posted to, whatever the click says."""
    u = urllib.parse.urlsplit(str(response_url or ''))
    if u.scheme != 'https' or u.hostname != RESPONSE_HOST: raise SlackError('respond: not a Slack response URL')
    try: post.post(response_url, json.dumps(payload).encode('utf-8'), {'Content-Type': 'application/json; charset=utf-8'})
    except Failed as e: raise SlackError(f'respond: {e}') from None

class Closed(Exception):
    """The connection ended, from either side."""

class Wire:
    """One open WebSocket, as Socket needs it: read with a wait, write, close. This is the only
    code that touches the websocket library."""
    def __init__(self, url, timeout=30):
        import websocket                                   # python3-websocket; only needed for a real connection
        self._lib = websocket
        try: self.ws = websocket.create_connection(url, timeout=timeout)
        except (websocket.WebSocketException, OSError) as e: raise Closed(type(e).__name__) from None

    def read(self, wait):
        """The next text message -> str, or None when nothing came within `wait` seconds.
        Pings are answered inside the library and count as nothing. Raises Closed."""
        lib, ws = self._lib, self.ws
        try:
            pending = getattr(ws.sock, 'pending', lambda: 0)()      # bytes TLS has already read
            if not pending and not select.select([ws.sock], [], [], wait)[0]: return None
            opcode, data = ws.recv_data_frame(control_frame=True)
        except (lib.WebSocketException, OSError, ValueError) as e: raise Closed(type(e).__name__) from None
        if opcode == lib.ABNF.OPCODE_CLOSE: raise Closed('closed by Slack')
        if opcode != lib.ABNF.OPCODE_TEXT: return None
        return data.decode('utf-8', 'replace') if isinstance(data, (bytes, bytearray)) else getattr(data, 'data', b'').decode('utf-8', 'replace')

    def write(self, text):
        try: self.ws.send(text)
        except (self._lib.WebSocketException, OSError) as e: raise Closed(type(e).__name__) from None

    def close(self):
        """Send a close frame without waiting for the reply, then close the socket."""
        for step in (self.ws.send_close, self.ws.shutdown):
            try: step()
            except Exception: pass

class Socket:
    """Socket Mode. events() never returns on its own: it connects, reconnects when Slack asks or
    the connection drops, acknowledges every envelope, and yields what arrived."""
    def __init__(self, app_token, wire=Wire, call=call, log=lambda *a: None, sleep=time.sleep):
        self.token, self._wire, self._call, self.log, self._sleep = app_token, wire, call, log, sleep
        self.connected, self.connections = False, 0

    def _open(self):
        url = self._call('apps.connections.open', self.token).get('url', '')
        if not str(url).startswith('wss://'): raise SlackError('apps.connections.open: no wss URL in the response')
        return self._wire(url)

    def events(self, idle=5):
        """Yields (kind, payload): ('interactive', {...}) for a click, ('events_api', ...) and
        ('slash_commands', ...) if the app ever has them, ('connected', None) after each hello,
        and ('idle', None) each time `idle` seconds pass with nothing. Raises SlackError only
        when Slack says Socket Mode is turned off for the app, or the token is refused."""
        failures = 0
        while True:
            try: wire = self._open()
            except SlackError as e:
                if any(code in str(e) for code in ('invalid_auth', 'not_authed', 'account_inactive', 'token_revoked', 'not_allowed_token_type', 'no token')): raise
                wire = None; self.log(f'slack: cannot connect ({e})')
            except Closed as e:
                wire = None; self.log(f'slack: cannot connect ({e})')
            if wire is None:
                self.connected = False
                self._sleep(WAITS[min(failures, len(WAITS) - 1)]); failures += 1
                yield 'idle', None                      # the caller's own work continues while Slack is unreachable
                continue
            greeted = False
            try:
                while True:
                    raw = wire.read(idle)
                    if raw is None: yield 'idle', None; continue
                    try: msg = json.loads(raw)
                    except ValueError: self.log('slack: a message that was not JSON; ignored'); continue
                    if not isinstance(msg, dict): continue
                    kind = msg.get('type')
                    if kind == 'hello':
                        failures = 0; greeted = True; self.connected = True; self.connections += 1
                        self.log('slack: connected'); yield 'connected', None; continue
                    if kind == 'disconnect':
                        reason = str(msg.get('reason', ''))
                        if reason == 'link_disabled': raise SlackError('Socket Mode is turned off for this app')
                        self.log(f'slack: asked to reconnect ({reason[:40]})')
                        if reason == 'warning': continue        # the real disconnect follows in about 10 seconds
                        break
                    if msg.get('envelope_id'):
                        wire.write(json.dumps({'envelope_id': msg['envelope_id']}))    # acknowledge first: Slack retries what is not acknowledged
                        yield str(kind), msg.get('payload')
            except Closed as e:
                self.log(f'slack: connection ended ({e})')
            finally:
                self.connected = False
                wire.close()
            if not greeted:                             # a connection that ended before Slack said hello counts as a failure
                self._sleep(WAITS[min(failures, len(WAITS) - 1)]); failures += 1
