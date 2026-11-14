# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Channel: Slack, through an incoming webhook.

    [slack]
    webhook = https://hooks.slack.com/services/<...>
    mention_from = 5

The webhook URL is the secret: anyone who knows it can post to its channel. It decides the
workspace and the channel; nothing here names either.

Slack has no priority of its own, so a high (4) or urgent (5) alert says so in its first line.
`mention_from` is optional: at that priority and above the message mentions @here, which
notifies everyone active in the channel. Without the line nobody is ever mentioned.
"""
import json
from nobby_harness.notify import Failed
from nobby_harness.post import post

SETTINGS = {'webhook': 'required secret', 'mention_from': 'optional'}
LABEL = {4: 'High: ', 5: 'Urgent: '}

def _plain(text):
    """Text that Slack shows as written: its three control characters escaped."""
    return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

def send(title, message, priority, settings):
    mention = ''
    if settings.get('mention_from'):
        if settings['mention_from'] not in ('1', '2', '3', '4', '5'): raise Failed('mention_from must be 1 to 5')
        if priority >= int(settings['mention_from']): mention = '<!here> '
    text = f'{mention}*{LABEL.get(priority, "")}{_plain(title)}*'
    if str(message).strip(): text += '\n' + _plain(message)
    post(settings['webhook'], json.dumps({'text': text}).encode('utf-8'), {'Content-Type': 'application/json'})
