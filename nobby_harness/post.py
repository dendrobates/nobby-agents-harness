# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One HTTP POST for a notification channel, with failures that are safe to record.

    from nobby_harness.post import post, header
    post(url, body_bytes, {'Title': header(title)})

post() returns when the service answered with success. Otherwise it raises notify.Failed with a
short reason that never contains the URL, since for most channels the URL is the secret.
read() is the same call for a service whose answer has to be read: it returns the answer's bytes.
"""
import urllib.error, urllib.request
from .notify import Failed

TIMEOUT = 20   # seconds, the limit notify.sh has always given a send
AGENT = 'nobby-agents-harness'

def header(text):
    """Text made safe for a header value: one line, and UTF-8 on the wire."""
    return ' '.join(str(text).splitlines()).encode('utf-8').decode('latin-1')

def post(url, body, headers=None, timeout=TIMEOUT):
    read(url, body, headers, timeout)

def read(url, body, headers=None, timeout=TIMEOUT, limit=1 << 20):
    """POST and return what the service answered, up to `limit` bytes."""
    if not str(url).lower().startswith(('https://', 'http://')): raise Failed('its URL is not an http or https address')
    try:
        request = urllib.request.Request(url, data=body, method='POST', headers={'User-Agent': AGENT, **(headers or {})})
        with urllib.request.urlopen(request, timeout=timeout) as answer: return answer.read(limit)
    except urllib.error.HTTPError as e:
        e.close()
        raise Failed(f'the service answered HTTP {e.code}') from None
    except TimeoutError:
        raise Failed(f'no answer in {timeout} seconds') from None
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, TimeoutError): raise Failed(f'no answer in {timeout} seconds') from None
        raise Failed(f'could not connect ({type(reason).__name__})') from None
    except (ValueError, OSError) as e:
        raise Failed(f'the request could not be made ({type(e).__name__})') from None
