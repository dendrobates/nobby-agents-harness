# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Ask a model, with no address and no key in the agent's code (docs/model-access.md).

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

A model service is a file the administrator wrote, <configuration root>/models/<name>.conf:

    [service]
    form = openai-chat
    url = https://api.example.com/v1
    key = model-hosted
    model = some-model

    [request]
    max_tokens = 4096

form   the shape of request the service takes; one file per form in nobby_harness/forms.
url    the service's address, as the form's official clients take it.
key    the name of the private item that holds the key, never the key. Left out when the
       service has none.
model  the model asked when a call names none. The administrator's choice.
[request]  settings sent with every request to this service, as written: whatever its model
       needs or the administrator wants. A whole number, a decimal number, true and false are
       sent as such, anything else as text.
[env]  extra variables for an agent whose client reads the usual ones differently. Read here so
       that a file is checked whole; used when a unit names the service to the sandbox.

Nothing here knows a model: no name, no limit, no price.

ask() sends instructions and text and returns text. Without `input` the first argument is the
whole question. Which service: the one named, else $NOBBY_MODEL, else the only one there is.

In an agent the unit grants two things: the folder of service files, read-only, and the key.

    ExecStart=.../sandbox --ro /etc/nobby-agents/models ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

At a terminal the key is read from the private items store, which only root can read.

A failure raises Error. Its `type` is one of: no_service, bad_settings, no_model, no_key,
no_answer, timeout, refused, redirect, http_<status>, bad_reply. Its message says what to do and
never holds the key. Each call is one telemetry record (otel.py) under the step the agent is
in: service, form, model, the tokens the service reports, how long, and the failure's type,
never its message.
"""
import importlib, json, os, pkgutil, re, socket, time, urllib.error, urllib.request
from . import config, forms, otel, paths

ACCEPTS = {'service': {'form': 'required', 'url': 'required', 'key': 'optional', 'model': 'optional'},
           'request': {'*': 'optional'}, 'env': {'*': 'optional'}}
FORM = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*\Z')
DETAIL = 300        # the most characters of a service's own error message that are shown

class Error(Exception):
    """A call that did not give an answer. `type` is a fixed word; the message says what to do."""
    def __init__(self, type, message):
        super().__init__(message)
        self.type = type

def folder():
    return paths.etc('models')

def names():
    """The names of the services there are, sorted."""
    try: found = os.listdir(folder())
    except OSError: return []
    return sorted(n[:-5] for n in found if n.endswith('.conf') and config.NAME.match(n[:-5]))

def form_names():
    return sorted(m.name.replace('_', '-') for m in pkgutil.iter_modules(forms.__path__))

def _value(text):
    if text in ('true', 'false'): return text == 'true'
    if re.fullmatch(r'-?\d+', text): return int(text)
    if re.fullmatch(r'-?\d+\.\d+', text): return float(text)
    return text

def service(name):
    """One service's file, checked -> {name, source, form, module, url, key, model, request, env}."""
    source = os.path.join(folder(), f'{name}.conf')
    if not config.NAME.match(name or '') or not os.path.isfile(source):
        there = names()
        raise Error('no_service', f'No model service named "{name}". ' + (
            f'There are: {", ".join(there)}.' if there else f'There are none. A service is a file {folder()}/<name>.conf.'))
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
        for section in sections:
            if section not in ACCEPTS: raise config.ConfigError(f'{source}: [{section}] is not a section here')
            config.check(sections[section], ACCEPTS[section], source, section)
        s = config.check(sections.get('service', {}), ACCEPTS['service'], source, 'service')
    except OSError as e: raise Error('bad_settings', f'{source}: cannot be read ({e.strerror})')
    except config.ConfigError as e: raise Error('bad_settings', str(e))
    if not re.match(r'https?://[^/\s]+', s['url']):
        raise Error('bad_settings', f'{source} [service]: "url" must begin with http:// or https://')
    if s.get('key') and not config.NAME.match(s['key']):
        raise Error('bad_settings', f'{source} [service]: "key" is the name of a private item, not the key itself')
    module = None
    if FORM.match(s['form']):
        try: module = importlib.import_module(f'{forms.__name__}.{s["form"].replace("-", "_")}')
        except ImportError: pass
    if module is None:
        raise Error('bad_settings', f'{source} [service]: there is no form "{s["form"]}". There are: {", ".join(form_names())}.')
    request = {k: _value(v) for k, v in sections.get('request', {}).items()}
    for need in module.REQUIRED:
        if need not in request:
            raise Error('bad_settings', f'{source}: the form {s["form"]} takes no request without "{need}". Add it under [request].')
    return {'name': name, 'source': source, 'form': s['form'], 'module': module, 'url': s['url'], 'key': s.get('key') or None,
            'model': s.get('model') or None, 'request': request, 'env': dict(sections.get('env', {}))}

def key(svc):
    """The service's key, or None when it has none. Read from this run's private items, else from
    the private items store."""
    item = svc['key']
    if not item: return None
    store = paths.etc('private', item)
    d = os.environ.get('CREDENTIALS_DIRECTORY')
    for path in ([os.path.join(d, item)] if d else []) + [store]:
        try:
            with open(path) as f: value = f.read().strip()
        except OSError: continue
        if value: return value
        raise Error('no_key', f'The private item "{item}", the key of the model service "{svc["name"]}", is empty.')
    raise Error('no_key', f'The key of the model service "{svc["name"]}" is the private item "{item}", and it cannot be read here. '
                          f'In a unit, add: LoadCredential={item}:{store}. At a terminal, run as root.')

def chosen(name=None):
    """The service a call means: the one named, else $NOBBY_MODEL, else the only one there is."""
    name = name or os.environ.get('NOBBY_MODEL')
    if name: return service(name)
    there = names()
    if len(there) == 1: return service(there[0])
    if not there: raise Error('no_service', f'There is no model service. A service is a file {folder()}/<name>.conf.')
    raise Error('no_service', f'This call names no model service and there are {len(there)}: {", ".join(there)}. '
                              'Name one, or set NOBBY_MODEL in the unit.')

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused: following one would send the key to an address the file does not name."""
    def redirect_request(self, *a, **k): return None

_open = urllib.request.build_opener(_NoRedirect).open

def _detail(e, secret):
    """The service's own words for an error, cut, and without the key. '' when there are none."""
    try:
        j = json.loads(e.read(65536))
        err = j.get('error') if isinstance(j, dict) else None
        text = err.get('message') if isinstance(err, dict) else err if isinstance(err, str) else None
        text = ' '.join(str(text or '').split())[:DETAIL]
    except Exception: return ''
    if secret: text = text.replace(secret, '***')
    return f' The service said: {text}' if text else ''

def send(svc, address, body=None, timeout=300, secret=None):
    """One request to a service -> the reply, parsed. A GET when there is no body. Raises Error."""
    name = svc['name']
    secret = key(svc) if secret is None else secret
    headers = dict(svc['module'].headers(secret))
    data = None
    if body is not None:
        data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
    try:
        with _open(urllib.request.Request(address, data=data, headers=headers), timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Error('refused', f'The model service "{name}" refused the key ({e.code}). Check the private item "{svc["key"]}".'
                        if svc['key'] else f'The model service "{name}" refused the request ({e.code}): it wants a key, and {svc["source"]} names none.')
        if 300 <= e.code < 400:
            raise Error('redirect', f'The model service "{name}" answered with a redirect ({e.code}), which is not followed. '
                                    f'Check "url" in {svc["source"]}.')
        raise Error(f'http_{e.code}', f'The model service "{name}" answered {e.code}.{_detail(e, secret)}')
    except Exception as e:
        reason = getattr(e, 'reason', e)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise Error('timeout', f'The model service "{name}" did not answer within {timeout} seconds.')
        raise Error('no_answer', f'The model service "{name}" gave no answer at {svc["url"]} ({type(reason).__name__}). '
                                 f'Is it running, and is "url" in {svc["source"]} right?')
    try: return json.loads(raw)
    except ValueError: raise Error('bad_reply', f'The model service "{name}" gave a reply that is not JSON. Check "url" and "form" in {svc["source"]}.')

def ask(instructions, input=None, service=None, model=None, timeout=300):
    """Instructions and text in, text out. See the top of this file. Raises Error."""
    rec = {'agent': os.environ.get('NOBBY_AGENT') or None, 'ok': False, 'service': service, 'model': model}
    start = time.time_ns()
    try:
        svc = chosen(service)
        rec.update(service=svc['name'], form=svc['form'], model=model or svc['model'])
        if not rec['model']:
            raise Error('no_model', f'This call names no model and {svc["source"]} has no "model" line. Add one, or name a model.')
        text = None if input is None else input.decode('utf-8', 'replace') if isinstance(input, bytes) else str(input)
        address, body = svc['module'].ask(svc['url'], rec['model'], str(instructions), text, svc['request'])
        reply = send(svc, address, body, timeout)
        try: answer, usage = svc['module'].answer(reply)
        except Exception:
            raise Error('bad_reply', f'The model service "{svc["name"]}" gave a reply the form {svc["form"]} cannot read. '
                                     f'Check "form" in {svc["source"]}.')
        rec.update({k: v for k, v in usage.items() if v not in (None, [])}, ok=True)
        return answer
    except Error as e:
        rec['error_type'] = e.type
        raise
    finally:
        otel.span('model.ask', start, time.time_ns(), rec, rec['service'] or 'model')

def answers(svc, timeout=10):
    """Whether a service is there, without asking a model anything -> a few words for a person.
    A GET to the address the form gives for it. Any reply that is not a refusal of the key counts:
    it shows that the address answers, not that a model does."""
    try: secret = key(svc)
    except Error as e: return 'key not readable' if 'cannot be read' in str(e) else 'key is empty'
    try: send(svc, svc['module'].check(svc['url']), None, timeout, secret=secret or '')
    except Error as e:
        return {'refused': 'refused the key', 'no_answer': 'no answer', 'timeout': 'no answer', 'redirect': 'redirects'}.get(e.type, 'answers')
    return 'answers'
