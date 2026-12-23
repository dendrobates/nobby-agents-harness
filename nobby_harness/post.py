# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One HTTP POST for a notification channel, with failures that are safe to record.

    from nobby_harness.post import post, header
    post(url, body_bytes, {'Title': header(title)})

post() returns when the service returned a success status. Otherwise it raises notify.Failed with a
short reason that never contains the URL, since for most channels the URL is the secret.
read() is the same call for a service whose response body is needed: it returns the response body.
A redirect is not followed and is a failure: following one would send the request's headers, an
Authorization header among them, to another host, and a 301, 302 or 303 would change the POST to a GET.
"""
import http.client, urllib.error, urllib.request
from .notify import Failed

TIMEOUT = 20   # seconds, the limit notify.sh has always given a send
AGENT = 'nobby-agents-harness'

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused: the opener then raises HTTPError with the 3xx status."""
    def redirect_request(self, *a, **k): return None

_open = urllib.request.build_opener(_NoRedirect).open

def header(text):
    """Text made safe for a header value: one line, and UTF-8 on the wire."""
    return ' '.join(str(text).splitlines()).encode('utf-8').decode('latin-1')

def post(url, body, headers=None, timeout=TIMEOUT):
    read(url, body, headers, timeout)

def read(url, body, headers=None, timeout=TIMEOUT, limit=1 << 20):
    """POST and return the response body, up to `limit` bytes."""
    if not str(url).lower().startswith(('https://', 'http://')): raise Failed('its URL is not an http or https URL')
    try:
        request = urllib.request.Request(url, data=body, method='POST', headers={'User-Agent': AGENT, **(headers or {})})
        with _open(request, timeout=timeout) as answer: return answer.read(limit)
    except urllib.error.HTTPError as e:
        e.close()
        if 300 <= e.code < 400: raise Failed(f'the service answered with a redirect (HTTP {e.code}), which is not followed') from None
        raise Failed(f'the service answered HTTP {e.code}') from None
    except TimeoutError:
        raise Failed(f'no answer in {timeout} seconds') from None
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, TimeoutError): raise Failed(f'no answer in {timeout} seconds') from None
        raise Failed(f'could not connect ({type(reason).__name__})') from None
    except http.client.HTTPException as e:      # InvalidURL, whose text has the URL, IncompleteRead, BadStatusLine: only the type is reported
        raise Failed(f'the request or the response was not valid HTTP ({type(e).__name__})') from None
    except (ValueError, OSError) as e:
        raise Failed(f'the request could not be made ({type(e).__name__})') from None
