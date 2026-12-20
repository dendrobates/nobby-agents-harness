# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""API: anthropic-messages, the messages API.

    [service]
    api = anthropic-messages
    url = https://api.example.com

    [request]
    max_tokens = 4096

The url is the one the API's official clients take as their base URL: it has no /v1, and the API
adds /v1/messages. The API rejects a request without max_tokens, and the right value depends on
the model, so the owner writes it under [request]; nothing here supplies one.

Every request carries the API version, and the key as a bearer token. Both follow the
API's own documentation and its official clients as of 2026-11-24. The version determines what
a request may contain, so a service that requires another one, or a gateway that reads the key from
the older x-api-key header, sets that in its file:

    [headers]
    anthropic-version = 2023-06-01
    x-api-key = {key}
"""
from .. import usage

ENV = {'url': 'ANTHROPIC_BASE_URL', 'key': 'ANTHROPIC_API_KEY'}
REQUIRED = ('max_tokens',)
VERSION = '2026-10-21'      # sent unless the service's file gives another under [headers]
PROVIDER = 'anthropic'

def operation(path):
    return 'chat' if path.partition('?')[0].rstrip('/').endswith('/messages') else None

# The usage fields of a response (nobby_harness/usage.py). A response that is one JSON document has
# them at these paths. A streamed response has the id, the model and the first counts in its
# message_start event, under "message", and the stop reason and the last counts in message_delta.
_COUNTS = ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
USAGE_PATHS = (('id',), ('model',), ('stop_reason',)) + tuple(('usage', k) for k in _COUNTS)

def _counts(u, found):
    if isinstance(u, dict):
        for k in _COUNTS:
            if u.get(k) is not None: found[('usage', k)] = u[k]

def usage_event(doc, found):
    kind = doc.get('type')
    if kind == 'message_start' and isinstance(doc.get('message'), dict):
        message = doc['message']
        for k in ('id', 'model'):
            if message.get(k) is not None: found[(k,)] = message[k]
        _counts(message.get('usage'), found)
    elif kind == 'message_delta':
        if isinstance(doc.get('delta'), dict) and doc['delta'].get('stop_reason') is not None: found[('stop_reason',)] = doc['delta']['stop_reason']
        _counts(doc.get('usage'), found)

def usage_fields(found):
    # input_tokens of this API excludes the tokens read from and written to the cache; the span's count includes them.
    own, out, read, made = (usage.count(found.get(('usage', k))) for k in _COUNTS)
    stop = found.get(('stop_reason',))
    return {'id': found.get(('id',)), 'model': found.get(('model',)), 'finish_reasons': [stop] if stop is not None else [],
            'input_tokens': None if own is None else own + (read or 0) + (made or 0), 'output_tokens': out,
            'cache_read_tokens': read, 'cache_creation_tokens': made}

def headers(key):
    return {'anthropic-version': VERSION, **({'Authorization': f'Bearer {key}'} if key else {})}

def ask(url, model, instructions, text, request):
    body = {**request, 'model': model, 'messages': [{'role': 'user', 'content': instructions if text is None else text}]}
    if text is not None: body['system'] = instructions
    return url.rstrip('/') + '/v1/messages', body

def answer(reply):
    parts = [b['text'] for b in reply['content'] if isinstance(b, dict) and b.get('type') == 'text']
    if not parts: raise ValueError('no text in the response')
    u = reply.get('usage') or {}
    return ''.join(parts), {'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'),
                            'cache_read_tokens': u.get('cache_read_input_tokens'),
                            'cache_create_tokens': u.get('cache_creation_input_tokens'),
                            'response_model': reply.get('model'), 'response_id': reply.get('id'),
                            'finish_reasons': [reply['stop_reason']] if reply.get('stop_reason') else []}

def check(url):
    return url.rstrip('/') + '/v1/models'

def models(reply):
    return [m['id'] for m in reply['data'] if isinstance(m, dict) and isinstance(m.get('id'), str)]
