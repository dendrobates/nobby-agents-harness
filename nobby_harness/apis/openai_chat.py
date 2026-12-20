# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""API: openai-chat, the chat completions API.

    [service]
    api = openai-chat
    url = https://api.example.com/v1

The url is the one the API's official clients take as their base URL: it ends in /v1 for most
services, and the API adds /chat/completions. The key, when the service has one, is sent as a
bearer token. Many hosted services and most local model servers use this API.
"""
from .. import usage

ENV = {'url': 'OPENAI_BASE_URL', 'key': 'OPENAI_API_KEY'}
REQUIRED = ()
PROVIDER = 'openai'         # the API's format; a service of another vendor that accepts it is sent the same value

def operation(path):
    return 'chat' if path.partition('?')[0].rstrip('/').endswith('/chat/completions') else None

# The usage fields of a response (nobby_harness/usage.py). A streamed response has the id and the
# model in every chunk, a finish reason in the last chunk of each choice, and "usage" in one
# further chunk only when the request set stream_options.include_usage. prompt_tokens includes
# the cached tokens. A "timings" object that a model server adds is not part of this API and is not read.
_FINISH, _CACHED = ('choices', usage.ANY, 'finish_reason'), ('usage', 'prompt_tokens_details', 'cached_tokens')
USAGE_PATHS = (('id',), ('model',), _FINISH, ('usage', 'prompt_tokens'), ('usage', 'completion_tokens'), _CACHED)

def usage_event(doc, found):
    for k in ('id', 'model'):
        if doc.get(k) is not None: found[(k,)] = doc[k]
    for choice in doc['choices'] if isinstance(doc.get('choices'), list) else ():
        if isinstance(choice, dict) and choice.get('finish_reason') is not None and len(found.setdefault(_FINISH, [])) < usage.MANY:
            found[_FINISH].append(choice['finish_reason'])
    u = doc.get('usage')
    if isinstance(u, dict):
        for k in ('prompt_tokens', 'completion_tokens'):
            if u.get(k) is not None: found[('usage', k)] = u[k]
        details = u.get('prompt_tokens_details')
        if isinstance(details, dict) and details.get('cached_tokens') is not None: found[_CACHED] = details['cached_tokens']

def usage_fields(found):
    return {'id': found.get(('id',)), 'model': found.get(('model',)), 'finish_reasons': [r for r in found.get(_FINISH) or [] if r is not None],
            'input_tokens': usage.count(found.get(('usage', 'prompt_tokens'))), 'output_tokens': usage.count(found.get(('usage', 'completion_tokens'))),
            'cache_read_tokens': usage.count(found.get(_CACHED)), 'cache_creation_tokens': None}

def headers(key):
    return {'Authorization': f'Bearer {key}'} if key else {}

def ask(url, model, instructions, text, request):
    if text is None: messages = [{'role': 'user', 'content': instructions}]
    else: messages = [{'role': 'system', 'content': instructions}, {'role': 'user', 'content': text}]
    return url.rstrip('/') + '/chat/completions', {**request, 'model': model, 'messages': messages}

def answer(reply):
    choices = reply['choices']
    text = choices[0]['message']['content']
    if not isinstance(text, str): raise ValueError('no text in the response')
    u = reply.get('usage') or {}
    return text, {'input_tokens': u.get('prompt_tokens'), 'output_tokens': u.get('completion_tokens'),
                  'cached_tokens': (u.get('prompt_tokens_details') or {}).get('cached_tokens'),
                  'response_model': reply.get('model'), 'response_id': reply.get('id'),
                  'finish_reasons': [c['finish_reason'] for c in choices if isinstance(c, dict) and c.get('finish_reason')]}

def check(url):
    return url.rstrip('/') + '/models'

def models(reply):
    return [m['id'] for m in reply['data'] if isinstance(m, dict) and isinstance(m.get('id'), str)]
