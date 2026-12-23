# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Ask a model, with no address and no key in the agent's code (docs/model-access.md).

    from nobby_harness import model
    text = model.ask('Summarise this.', input=mail)
    text = model.ask('Sort this.', input=mail, service='local', model='another-model')

A model service is a file the owner wrote, <configuration root>/models/<name>.conf:

    [service]
    api = openai-chat
    url = https://api.example.com/v1
    key = model-hosted
    model = some-model

    [request]
    max_tokens = 4096

api    the request format the service accepts; one file per API in nobby_harness/apis.
url    the service's base URL, as the API's official clients take it.
key    the name of the secret that holds the key, never the key. Left out when the
       service has none.
model  the default model, used when a call names none. The owner's choice.
summary  a line about the service, for a person. `nobby model add` shows it for a template.
[request]  settings sent with every request to this service, as written: whatever its model
       needs or the owner wants. A whole number, a decimal number, true and false are
       sent as such, anything else as text.
[headers]  headers sent with every request, as written, in place of the API's own of the same
       name. {key} in a value stands for the key. For a service that wants another version of
       its API, or reads the key from another header.
[env]  extra variables for an agent whose client reads the usual ones differently. A name is
       written in lower case and set in upper case. In a value, {url}, {key} and {model} stand
       for the service's own. Set when a unit names the service to the sandbox.

Nothing here knows a model: no name, no limit, no price.

ask() sends instructions and text and returns text. Without `input` the first argument is the
whole question. Which service: the one named, else $NOBBY_MODEL, else the only one there is.

In an agent the unit names the service to the sandbox and grants the key:

    ExecStart=.../sandbox --model hosted ... -- COMMAND
    LoadCredential=model-hosted:/etc/nobby-agents/private/model-hosted

The sandbox then binds that service's file into the agent's view, so ask() finds it, and gives the agent's command
the variables environment() below computes, so a client the agent already has finds the
service too, with no change to the agent.

At a terminal the key is read from the secrets directory, which only root can read.

A failure raises Error. Its `type` is one of: no_service, bad_settings, no_model, no_key,
no_answer, timeout, refused, redirect, http_<status>, bad_reply. Its message says what to do and
never holds the key. Each call is one telemetry record (otel.py) under the step the agent is
in: service, API, model, the tokens the service reports, the duration, and the failure's type,
never its message.
"""
import importlib, json, os, pkgutil, re, socket, time, urllib.error, urllib.request
from . import config, apis, otel, paths

ACCEPTS = {'service': {'api': 'required', 'url': 'required', 'key': 'optional', 'model': 'optional', 'summary': 'optional'},
           'request': {'*': 'optional'}, 'headers': {'*': 'optional'}, 'env': {'*': 'optional'}}
API = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*\Z')
DETAIL = 300        # the most characters of a service's own error message that are shown
LIMIT = 16 << 20    # the most bytes of a response that send() reads: 16 MiB. A model's answer and a service's model list are
                    # smaller; without a limit a service could make the caller, `nobby model add` as root among them, allocate memory until the OOM kill

class Error(Exception):
    """A call that failed. `type` is an error code; the message says what to do."""
    def __init__(self, type, message):
        super().__init__(message)
        self.type = type

def directory():
    return paths.etc('models')

def names():
    """The names of the existing services, sorted."""
    try: found = os.listdir(directory())
    except OSError: return []
    return sorted(n[:-5] for n in found if n.endswith('.conf') and config.NAME.match(n[:-5]))

def api_names():
    return sorted(m.name.replace('_', '-') for m in pkgutil.iter_modules(apis.__path__))

def api(name, source='nobby model'):
    """An API's file, by the API's name. Raises Error when there is none."""
    module = None
    if API.match(name or ''):
        try: module = importlib.import_module(f'{apis.__name__}.{name.replace("-", "_")}')
        except ImportError: pass
    if module is None:
        raise Error('bad_settings', f'{source}: there is no API "{name}". There are: {", ".join(api_names())}.')
    return module

def sketch(name, api_name, url, headers=None):
    """A service that has no file yet, for `nobby model add` to ask before it writes one: the
    same structure service() returns, with no key item, no model and no request settings."""
    return {'name': name, 'source': 'what was entered', 'api': api_name, 'module': api(api_name), 'url': url, 'key': None,
            'model': None, 'request': {}, 'headers': dict(headers or {}), 'env': {}}

def templates():
    """Services `nobby model add` offers to start from -> {name: sections}. One file each, in the
    format of a service's file, in $NOBBY_HARNESS_MODELS or /usr/share/nobby-agents-harness/models.
    A new one is a new file. A file that cannot be parsed is left out."""
    d = os.environ.get('NOBBY_HARNESS_MODELS') or '/usr/share/nobby-agents-harness/models'
    out = {}
    try: found = sorted(os.listdir(d))
    except OSError: return out
    for n in found:
        if not n.endswith('.conf') or not config.NAME.match(n[:-5]): continue
        try:
            with open(os.path.join(d, n)) as f: sections = config.parse(f.read(), n)
        except (OSError, config.ConfigError): continue
        if sections.get('service', {}).get('api') and sections['service'].get('url'): out[n[:-5]] = sections
    return out

def _value(text):
    if text in ('true', 'false'): return text == 'true'
    if re.fullmatch(r'-?\d+', text): return int(text)
    if re.fullmatch(r'-?\d+\.\d+', text): return float(text)
    return text

def service(name):
    """One service's file, checked -> {name, source, api, module, url, key, model, request,
    headers, env}."""
    source = os.path.join(directory(), f'{name}.conf')
    if not config.NAME.match(name or '') or not os.path.isfile(source):
        there = names()
        raise Error('no_service', f'No model service named "{name}". ' + (
            f'There are: {", ".join(there)}.' if there else f'There are none. A service is a file {directory()}/<name>.conf.'))
    try:
        with open(source) as f: sections = config.parse(f.read(), source)
        named = sections.get('service', {})
        if 'form' in named and 'api' not in named: named['api'] = named.pop('form')      # form: the setting's name before 0.8.3
        for section in sections:
            if section not in ACCEPTS: raise config.ConfigError(f'{source}: [{section}] is not a section here')
            config.check(sections[section], ACCEPTS[section], source, section)
        s = config.check(sections.get('service', {}), ACCEPTS['service'], source, 'service')
    except OSError as e: raise Error('bad_settings', f'{source}: cannot be read ({e.strerror})')
    except config.ConfigError as e: raise Error('bad_settings', str(e))
    if not re.match(r'https?://[^/\s]+', s['url']):
        raise Error('bad_settings', f'{source} [service]: "url" must begin with http:// or https://')
    if s.get('key') and not config.NAME.match(s['key']):
        raise Error('bad_settings', f'{source} [service]: "key" is the name of a secret, not the key itself')
    module = api(s['api'], f'{source} [service]')
    request = {k: _value(v) for k, v in sections.get('request', {}).items()}
    for need in module.REQUIRED:
        if need not in request:
            raise Error('bad_settings', f'{source}: the API {s["api"]} requires "{need}" in every request. Add it under [request].')
    return {'name': name, 'source': source, 'api': s['api'], 'module': module, 'url': s['url'], 'key': s.get('key') or None,
            'model': s.get('model') or None, 'request': request, 'headers': dict(sections.get('headers', {})),
            'env': dict(sections.get('env', {}))}

def key(svc, granted_only=False):
    """The service's key, or None when it has none.

    In a run that has systemd credentials (a unit's run), only from those: a secret the unit did not
    grant does not exist for the agent, whatever user it runs as. Otherwise, at a terminal, from the
    secrets directory, which only root can read. granted_only: never from the directory."""
    item = svc['key']
    if not item: return None
    store = paths.etc('private', item)
    d = os.environ.get('CREDENTIALS_DIRECTORY')
    for path in ([os.path.join(d, item)] if d else [] if granted_only else [store]):
        try:
            with open(path) as f: value = f.read().strip()
        except OSError: continue
        if value: return value
        raise Error('no_key', f'The secret "{item}", the key of the model service "{svc["name"]}", is empty.')
    raise Error('no_key', f'The key of the model service "{svc["name"]}" is the secret "{item}", and it cannot be read here. '
                          f'In a unit, add: LoadCredential={item}:{store}. At a terminal, run as root.')

def chosen(name=None):
    """The service a call means: the one named, else $NOBBY_MODEL, else the only one there is."""
    name = name or os.environ.get('NOBBY_MODEL')
    if name: return service(name)
    there = names()
    if len(there) == 1: return service(there[0])
    if not there: raise Error('no_service', f'There is no model service. A service is a file {directory()}/<name>.conf.')
    raise Error('no_service', f'This call names no model service and there are {len(there)}: {", ".join(there)}. '
                              'Name one, or set NOBBY_MODEL in the unit.')

VARIABLE = re.compile(r'[A-Z_][A-Z0-9_]*\Z')

def environment(names, environ=None):
    """What `sandbox --model NAME...` gives an agent's command -> ({variable: value}, [the
    services' files]). Raises Error when a service is wrong or its key cannot be read.

    Every service, under its own name: NOBBY_MODEL_<NAME>_URL, _API, _MODEL when the file has
    one, _KEY when the service has one. <NAME> is the service's name in upper case, with _ for
    anything that is not a letter or a digit.
    The first service of each API also gives the two variables that API's official clients
    read, its ENV: the address and the key. A service without a key gives the string "none" for
    the key, because a client refuses to start without one. A variable the unit already set is
    left as the unit set it.
    Then what each file has under [env], which the owner set and which takes precedence.
    NOBBY_MODEL is the first service named, unless the unit set it."""
    environ = os.environ if environ is None else environ
    out, files, apis_seen = {}, [], set()
    for name in names:
        svc = service(name)
        secret = key(svc, granted_only=True)    # what the unit granted, and nothing the sandbox could read besides
        prefix = 'NOBBY_MODEL_' + re.sub(r'[^A-Z0-9]', '_', name.upper())
        if prefix + '_URL' in out:
            raise Error('bad_settings', f'The model service "{name}" would have the same variables as another one named here.')
        files.append(svc['source'])
        out.update({prefix + '_URL': svc['url'], prefix + '_API': svc['api']})
        if svc['model']: out[prefix + '_MODEL'] = svc['model']
        if secret: out[prefix + '_KEY'] = secret
        usual = getattr(svc['module'], 'ENV', {})
        if svc['api'] not in apis_seen:
            apis_seen.add(svc['api'])
            for what, value in (('url', svc['url']), ('key', secret or 'none')):
                if usual.get(what) and usual[what] not in environ: out[usual[what]] = value
        for k, value in svc['env'].items():
            variable = re.sub(r'[^A-Z0-9]', '_', k.upper())
            if not VARIABLE.match(variable):
                raise Error('bad_settings', f'{svc["source"]} [env]: "{k}" cannot be the name of a variable')
            out[variable] = value.replace('{url}', svc['url']).replace('{key}', secret or '').replace('{model}', svc['model'] or '')
    if names and 'NOBBY_MODEL' not in environ: out['NOBBY_MODEL'] = names[0]
    return out, files

def for_sandbox(names, out=None, err=None):
    """environment() for libexec/sandbox, which is a shell script: each variable as
    E<name>=<value> and each file as F<path>, every one ended by a zero byte, on standard output.
    -> 0, or 3 with the reason on standard error; 3 so that the sandbox can tell it from Python
    failing to start or to find this library. Values are passed through a pipe and never as command-line arguments,
    where another process could read a key."""
    import sys
    try: variables, files = environment(names)
    except Error as e:
        print(f'sandbox: --model: {e}', file=err or sys.stderr)
        return 3
    out = out or sys.stdout.buffer
    for k, v in variables.items(): out.write(f'E{k}={v}'.encode() + b'\0')
    for f in files: out.write(f'F{f}'.encode() + b'\0')
    return 0

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused: following one would send the key to an address the file does not name."""
    def redirect_request(self, *a, **k): return None

_open = urllib.request.build_opener(_NoRedirect).open

def _detail(e, secret):
    """The service's own error message, truncated, with the key removed. '' when there are none."""
    try:
        j = json.loads(e.read(65536))
        err = j.get('error') if isinstance(j, dict) else None
        text = err.get('message') if isinstance(err, dict) else err if isinstance(err, str) else None
        text = ' '.join(str(text or '').split())
    except Exception: return ''
    if secret: text = text.replace(secret, '***')       # before the truncation: a key that the truncation divides would not match
    text = text[:DETAIL]
    return f' The service returned: {text}' if text else ''

def send(svc, address, body=None, timeout=300, secret=None):
    """One request to a service -> the reply, parsed. A GET when there is no body. Raises Error.
    At most LIMIT bytes of the response are read; a longer response is the error bad_reply."""
    name = svc['name']
    secret = key(svc) if secret is None else secret
    headers = {k.lower(): v for k, v in svc['module'].headers(secret).items()}
    headers.update({k.lower(): v.replace('{key}', secret or '') for k, v in svc['headers'].items()})
    data = None
    if body is not None:
        data, headers['content-type'] = json.dumps(body).encode(), 'application/json'
    try:
        with _open(urllib.request.Request(address, data=data, headers=headers), timeout=timeout) as r:
            raw = r.read(LIMIT + 1)
    except urllib.error.HTTPError as e:
        with e:
            if e.code in (401, 403):
                raise Error('refused', f'The model service "{name}" refused the key ({e.code}). Check the secret "{svc["key"]}".'
                            if svc['key'] else f'The model service "{name}" refused the request ({e.code}): it requires a key, and {svc["source"]} names none.')
            if 300 <= e.code < 400:
                raise Error('redirect', f'The model service "{name}" responded with a redirect ({e.code}), which is not followed. '
                                        f'Check "url" in {svc["source"]}.')
            raise Error(f'http_{e.code}', f'The model service "{name}" answered {e.code}.{_detail(e, secret)}')
    except Exception as e:
        reason = getattr(e, 'reason', e)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise Error('timeout', f'The model service "{name}" did not respond within {timeout} seconds.')
        raise Error('no_answer', f'The model service "{name}" did not respond at {svc["url"]} ({type(reason).__name__}). '
                                 f'Is it running, and is "url" in {svc["source"]} right?')
    if len(raw) > LIMIT:
        raise Error('bad_reply', f'The model service "{name}" returned a response longer than {LIMIT >> 20} MiB, which is not read. Check "url" and "api" in {svc["source"]}.')
    try: return json.loads(raw)
    except ValueError: raise Error('bad_reply', f'The model service "{name}" returned a response that is not JSON. Check "url" and "api" in {svc["source"]}.')

def ask(instructions, input=None, service=None, model=None, timeout=300):
    """Instructions and text in, text out. See the top of this file. Raises Error."""
    rec = {'agent': os.environ.get('NOBBY_AGENT') or None, 'ok': False, 'service': service, 'model': model}
    start = time.time_ns()
    try:
        svc = chosen(service)
        rec.update(service=svc['name'], api=svc['api'], model=model or svc['model'])
        if not rec['model']:
            raise Error('no_model', f'This call names no model and {svc["source"]} has no "model" line. Add one, or name a model.')
        text = None if input is None else input.decode('utf-8', 'replace') if isinstance(input, bytes) else str(input)
        address, body = svc['module'].ask(svc['url'], rec['model'], str(instructions), text, svc['request'])
        reply = send(svc, address, body, timeout)
        try: answer, usage = svc['module'].answer(reply)
        except Exception:
            raise Error('bad_reply', f'The model service "{svc["name"]}" returned a response the API {svc["api"]} cannot parse. '
                                     f'Check "api" in {svc["source"]}.')
        rec.update({k: v for k, v in usage.items() if v not in (None, [])}, ok=True)
        return answer
    except Error as e:
        rec['error_type'] = e.type
        raise
    finally:
        otel.span('model.ask', start, time.time_ns(), rec, rec['service'] or 'model')

def answers(svc, timeout=10):
    """Whether a service is reachable, without sending a prompt -> a few words for a person.
    A GET to the address the API gives for it. Any reply that is not a refusal of the key counts:
    it shows that the address answers, not that a model does."""
    try: secret = key(svc)
    except Error as e: return 'key not readable' if 'cannot be read' in str(e) else 'key is empty'
    try: send(svc, svc['module'].check(svc['url']), None, timeout, secret=secret or '')
    except Error as e:
        return {'refused': 'refused the key', 'no_answer': 'no response', 'timeout': 'no response', 'redirect': 'redirects'}.get(e.type, 'responds')
    return 'responds'
