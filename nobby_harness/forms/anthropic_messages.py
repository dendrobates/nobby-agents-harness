# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Form: anthropic-messages, the messages form.

    [service]
    form = anthropic-messages
    url = https://api.example.com

    [request]
    max_tokens = 4096

The url is the one the form's official clients take as their base: it has no /v1, and the form
adds /v1/messages. The key is sent in the x-api-key header. The form takes no request without
max_tokens, and the right number depends on the model, so the administrator writes it under
[request]; nothing here supplies one.
"""
ENV = {'url': 'ANTHROPIC_BASE_URL', 'key': 'ANTHROPIC_API_KEY'}
REQUIRED = ('max_tokens',)
VERSION = '2023-06-01'      # the form's own version header; every request must carry one

def headers(key):
    return {'anthropic-version': VERSION, **({'x-api-key': key} if key else {})}

def ask(url, model, instructions, text, request):
    body = {**request, 'model': model, 'messages': [{'role': 'user', 'content': instructions if text is None else text}]}
    if text is not None: body['system'] = instructions
    return url.rstrip('/') + '/v1/messages', body

def answer(reply):
    parts = [b['text'] for b in reply['content'] if isinstance(b, dict) and b.get('type') == 'text']
    if not parts: raise ValueError('no text in the reply')
    u = reply.get('usage') or {}
    return ''.join(parts), {'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'),
                            'cache_read_tokens': u.get('cache_read_input_tokens'),
                            'cache_create_tokens': u.get('cache_creation_input_tokens'),
                            'response_model': reply.get('model'),
                            'finish_reasons': [reply['stop_reason']] if reply.get('stop_reason') else []}

def check(url):
    return url.rstrip('/') + '/v1/models'
