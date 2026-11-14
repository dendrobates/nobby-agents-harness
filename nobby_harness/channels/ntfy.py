# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Channel: ntfy (https://ntfy.sh or a server of your own).

    [ntfy]
    url = https://ntfy.sh/<topic>

The topic URL is the secret: anyone who knows it can read and send. The harness's priority 1 to 5
is ntfy's own scale, so it is passed through unchanged.

The request is the one notify.sh has always made with `curl -d`: the message as the body, the
title and priority as headers, and curl's content type for -d.
"""
from nobby_harness.post import post, header

SETTINGS = {'url': 'required secret'}

def send(title, message, priority, settings):
    post(settings['url'], str(message).encode('utf-8'),
         {'Title': header(title), 'Priority': str(priority), 'Content-Type': 'application/x-www-form-urlencoded'})
