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
ENV = {'url': 'OPENAI_BASE_URL', 'key': 'OPENAI_API_KEY'}
REQUIRED = ()
PROVIDER = 'openai'         # the API's format; a service of another vendor that accepts it is sent the same value

def operation(path):
    return 'chat' if path.partition('?')[0].rstrip('/').endswith('/chat/completions') else None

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
                  'response_model': reply.get('model'),
                  'finish_reasons': [c['finish_reason'] for c in choices if isinstance(c, dict) and c.get('finish_reason')]}

def check(url):
    return url.rstrip('/') + '/models'

def models(reply):
    return [m['id'] for m in reply['data'] if isinstance(m, dict) and isinstance(m.get('id'), str)]
