# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Channel: Pushover (https://pushover.net).

    [pushover]
    token = <application API token>
    user = <user or group key>
    emergency_from = 5
    retry = 60
    expire = 1800

The harness's priority 1 to 5 becomes Pushover's -2 to 1: lowest, low, normal, high, high.

`emergency_from` is optional. At that priority and above the alert is sent at Pushover's emergency
level, which repeats until someone acknowledges it. Pushover then requires `retry` (seconds
between repeats, at least 30) and `expire` (seconds until it stops, at most 10800). Neither has
a built-in value: to use emergency_from, set both.

Pushover limits a title to 250 characters and a message to 1024. Longer text is cut to fit, so
that a long alert still arrives.
"""
import urllib.parse
from nobby_harness.notify import Failed
from nobby_harness.post import post

URL = 'https://api.pushover.net/1/messages.json'
SETTINGS = {'token': 'required secret', 'user': 'required secret',
            'emergency_from': 'optional', 'retry': 'optional', 'expire': 'optional'}
PRIORITY = {1: -2, 2: -1, 3: 0, 4: 1, 5: 1}

def _number(settings, key, least, most):
    value = settings.get(key, '')
    if not (value.isascii() and value.isdigit()) or not least <= int(value) <= most: raise Failed(f'{key} must be a number from {least} to {most}')
    return int(value)

def send(title, message, priority, settings):
    title, message = str(title), str(message)
    form = {'token': settings['token'], 'user': settings['user'], 'title': title[:250],
            'message': (message if message.strip() else title)[:1024], 'priority': PRIORITY[priority]}
    if settings.get('emergency_from') and priority >= _number(settings, 'emergency_from', 1, 5):
        form.update(priority=2, retry=_number(settings, 'retry', 30, 10800), expire=_number(settings, 'expire', 30, 10800))
    post(URL, urllib.parse.urlencode(form).encode('utf-8'), {'Content-Type': 'application/x-www-form-urlencoded'})
