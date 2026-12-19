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
ENV = {'url': 'ANTHROPIC_BASE_URL', 'key': 'ANTHROPIC_API_KEY'}
REQUIRED = ('max_tokens',)
VERSION = '2026-10-21'      # sent unless the service's file gives another under [headers]
PROVIDER = 'anthropic'

def operation(path):
    return 'chat' if path.partition('?')[0].rstrip('/').endswith('/messages') else None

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
                            'response_model': reply.get('model'),
                            'finish_reasons': [reply['stop_reason']] if reply.get('stop_reason') else []}

def check(url):
    return url.rstrip('/') + '/v1/models'

def models(reply):
    return [m['id'] for m in reply['data'] if isinstance(m, dict) and isinstance(m.get('id'), str)]
