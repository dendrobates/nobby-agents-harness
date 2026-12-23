# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby model: set up a model service, list the existing ones, and query one.

    nobby model add                                          set up a model service, by questions
    nobby model list [--no-check]                            each service, and whether it responds
    nobby model ask [SERVICE] [--model ID] [--input FILE] TEXT   ask a model and print its answer

add prompts for the service, its URL, its key and the default model,
chosen from the list the service itself returns. It stores the key as a secret, writes the
service's file, sends one short request if allowed to, and prints the lines an agent's unit
needs. It offers a model server it finds listening on this machine first, then the templates
the package ships, then any other address. Run it as root. Nothing is written until every
question about the service is answered; ending it before then leaves nothing written.

list shows each service's name, address, API, whether it responds, and its default model, used when
none is named. "answers" means the address replied and did not refuse the key; no prompt is
sent. --no-check sends nothing.

ask prints the model's answer. With --input, TEXT is the instructions and the file is the text
they apply to; --input - reads standard input. Standard input is read only then: a command that
read it whenever it was not a terminal would wait for ever under a caller that leaves it open.
Without SERVICE it asks the service $NOBBY_MODEL names, or
the only one there is. --model asks another model of the same service.

A service's key is a secret. In an agent the unit grants it; at a terminal only root can
read the secrets directory, so run as root.

Exit status: 0; 1 when a service did not answer or its settings are wrong, with the reason on
standard error; 2 when the command line is wrong.
"""
import datetime, getpass, os, sys
from . import config, model, paths

USAGE = __doc__.split('\n\n')[1]
LOCAL_PORTS = (8080, 11434, 1234, 8000)     # where model servers that run on a machine usually listen
SHOWN = 60                                  # the most models listed for choosing; the rest are typed
TEST = 'Reply with the single word: ready'
LIBEXEC = '/usr/libexec/nobby-agents-harness'

class Stopped(Exception):
    """The person gave no answer, or said no: add ends and writes nothing more."""

def _listed(svc, secret, timeout=10):
    """The service's response to a request for its model list -> ('responds', [id]), or (why not, [])."""
    try: reply = model.send(svc, svc['module'].check(svc['url']), None, timeout, secret=secret or '')
    except model.Error as e:
        return {'refused': 'refused', 'no_answer': 'no response', 'timeout': 'no response'}.get(e.type, 'responds'), []
    # An id is text the service chose. One with a character that is not printable, a newline among them, is not
    # listed: printed, it could move the cursor or hide text on root's terminal, and written into the service's
    # file as `model = ID` it would add lines to that file, a section [env] among them.
    try: return 'responds', [i for i in svc['module'].models(reply) if i and i.isprintable()]
    except Exception: return 'responds', []

def _write(path, text, mode):
    """Write a whole file, with its mode set at creation, replacing any existing one."""
    tmp = f'{path}.new'
    try: os.unlink(tmp)
    except FileNotFoundError: pass
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), 'w') as f: f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)

def add(out, err, stdin):
    def say(text=''): print(text, file=out)
    def ask(prompt, default=None, secret=False):
        text = f'{prompt} [{default}]: ' if default else f'{prompt}: '
        if secret and stdin is sys.stdin and stdin.isatty(): answer = getpass.getpass(text, stream=out)
        else:
            out.write(text); out.flush()
            line = stdin.readline()
            if not line: raise Stopped('no answer')
            answer = line.strip()
        return answer or default or ''
    def yes(prompt, default):
        answer = ask(f'{prompt} [{"Y/n" if default else "y/N"}]').lower()
        return default if not answer else answer.startswith('y')
    def needed(prompt, default=None, secret=False):
        for _ in range(3):
            answer = ask(prompt, default, secret)
            if answer: return answer
        raise Stopped('no answer')

    store, folder = paths.etc('private'), model.directory()
    try:
        os.makedirs(folder, 0o755, exist_ok=True); os.makedirs(store, 0o700, exist_ok=True)
        if not (os.access(folder, os.W_OK) and os.access(store, os.W_OK)): raise PermissionError
    except OSError:
        print(f'nobby model: add writes in {folder} and {store}. Run it as root.', file=err)
        return 1

    # 1. Which service. A server found on this machine, then the templates, then any address.
    choices = []
    for port in LOCAL_PORTS:
        url = f'http://127.0.0.1:{port}/v1'
        state, ids = _listed(model.sketch('local', 'openai-chat', url), None, timeout=1)
        if state == 'responds' and ids:
            choices.append((f'the model server found on this machine at {url}', {'service': {'api': 'openai-chat', 'url': url}}, 'local'))
    templates = model.templates()
    for name, sections in templates.items():
        if name == 'local' and choices: continue
        choices.append((f'{name}: {sections["service"].get("summary") or sections["service"]["url"]}', sections, name))
    choices.append(('another address', None, None))
    say('Which model service?')
    for n, (title, _, _) in enumerate(choices, 1): say(f'  {n}  {title}')
    for _ in range(3):
        pick = ask('Choice', '1')
        if pick.isdigit() and 1 <= int(pick) <= len(choices): break
    else: raise Stopped('no choice')
    _, sections, name = choices[int(pick) - 1]
    start = dict(sections['service']) if sections else {}

    # 2. Its name, its API and its address.
    for _ in range(3):
        name = needed('Name for this service', name)
        if not config.NAME.match(name): say('A name is lower-case letters, digits, "-", "_" and ".".'); name = None; continue
        if name in model.names() and not yes(f'There is a service "{name}" already. Replace it?', False): name = None; continue
        break
    else: raise Stopped('no name')
    if not sections:
        say(f'APIs: {", ".join(model.api_names())}')
        start['api'] = needed('API', 'openai-chat')
    module = model.api(start['api'])
    for _ in range(3):
        url = needed('Address', start.get('url'))
        if url.startswith(('http://', 'https://')): break
        say('An address begins with http:// or https://.')
    else: raise Stopped('no address')
    headers = dict(sections.get('headers', {})) if sections else {}
    svc = model.sketch(name, start['api'], url, headers)

    # 3. Its key, tested at once, and the models it offers.
    wants = bool(start.get('key')) if sections else None
    secret, ids = None, []
    for _ in range(3):
        if wants: secret = needed('Key', secret=True)
        elif wants is None: secret = ask('Key (empty if the service has none)', secret=True) or None
        state, ids = _listed(svc, secret)
        if state == 'refused':
            say('The service refused that key.' if secret else 'The service requires a key.'); wants = True; continue
        if state != 'responds' and not yes(f'The service gave {state} at {url}. Set it up anyway?', False): raise Stopped('no response from the service')
        break
    else: raise Stopped('the key was refused')

    # 4. The model to ask when an agent names none.
    chosen = start.get('model') if start.get('model') not in (None, '', 'CHANGE-ME') else None
    if ids:
        say(f'The service offers {len(ids)} models:')
        for n, i in enumerate(ids[:SHOWN], 1): say(f'  {n}  {i}')
        if len(ids) > SHOWN: say(f'  and {len(ids) - SHOWN} more; type the id of one of those.')
    answer = ask('Default model, used when an agent names none (a number from the list, an id, or empty for none)' if ids
                 else 'Default model, used when an agent names none (its id, or empty for none)', chosen)
    chosen = ids[int(answer) - 1] if answer.isdigit() and 1 <= int(answer) <= min(len(ids), SHOWN) else answer or None

    # 5. What the API requires.
    request = {k: v for k, v in (sections.get('request', {}) if sections else {}).items() if v != 'CHANGE-ME'}
    for need in module.REQUIRED:
        if need not in request: request[need] = needed(f'{need} (the API {start["api"]} requires it in every request)')

    # 6. Write: the key first, so that the file never names a secret that does not exist.
    item = f'model-{name}' if secret else None
    lines = [f'# Written by nobby model add on {datetime.date.today().isoformat()}. docs/model-access.md says what each line means.',
             '[service]', f'api = {start["api"]}', f'url = {url}']
    if start.get('summary'): lines.append(f'summary = {start["summary"]}')
    if item: lines.append(f'key = {item}')
    if chosen: lines.append(f'model = {chosen}')
    for title, values in (('request', request), ('headers', headers), ('env', dict(sections.get('env', {})) if sections else {})):
        if values: lines += ['', f'[{title}]'] + [f'{k} = {v}' for k, v in values.items()]
    # Each line is one setting. A value with a newline or another character that is not printable, typed or
    # taken from the service's answer, would be read as more lines than one: nothing is written.
    for line in lines:
        if not line.isprintable(): raise Stopped('a value has a character that is not printable, such as a newline, and a service file has one setting on a line')
    if item: _write(os.path.join(store, item), secret + '\n', 0o600)
    _write(os.path.join(folder, f'{name}.conf'), '\n'.join(lines) + '\n', 0o644)
    say()
    say(f'Wrote {os.path.join(folder, name + ".conf")}' + (f' and the secret {item}.' if item else '.'))
    if not item and os.path.exists(os.path.join(store, f'model-{name}')):
        say(f'The secret model-{name} from an earlier setup is no longer used. It was left where it is.')
    try: model.service(name)
    except model.Error as e:
        print(f'nobby model: {e}', file=err)
        return 1

    # 7. One short request, if allowed, and the lines a unit needs.
    status = 0
    try: send = bool(chosen) and yes(f'Send one short request to {chosen} now?', True)
    except Stopped: send = False; say()
    if send:
        try: say(f'It answered: {model.ask(TEST, service=name, timeout=120).strip()}')
        except model.Error as e:
            say(f'The request failed: {e}'); say(f'The service is set up. When that is fixed: nobby model ask {name} "hello"')
            status = 1
    say()
    say("An agent's unit names the service to the sandbox" + (', and is granted its key:' if item else ':'))
    say(f'    ExecStart={LIBEXEC}/sandbox --model {name} ... -- COMMAND')
    if item: say(f'    LoadCredential={item}:{os.path.join(store, item)}')
    return status

def listing(check, out):
    """Print one line per service -> True when nothing is wrong with any of them."""
    rows, good = [], True
    for name in model.names():
        try:
            svc = model.service(name)
            state = model.answers(svc) if check else 'not checked'
            rows.append((name, svc['url'], svc['api'], state, svc['model'] or '-'))
            good = good and state in ('responds', 'not checked')
        except model.Error as e:
            rows.append((name, str(e)))
            good = False
    if not rows:
        print(f'No model services. A service is a file {model.directory()}/<name>.conf.', file=out)
        return True
    full = [r for r in rows if len(r) > 2]
    widths = [max(len(r[i]) for r in full) for i in range(4)] if full else []
    for r in rows:
        if len(r) > 2: print('   '.join(c.ljust(w) for c, w in zip(r, widths)) + '   ' + r[4], file=out)
        else: print(f'{r[0]}   wrong settings: {r[1]}', file=out)
    return good

def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    cmd, rest = argv[0], argv[1:]
    if cmd == 'add':
        if rest: return usage()
        try: return add(out, err, stdin)
        except Stopped as e:
            print(f'nobby model: stopped ({e}).', file=err)
            return 1
        except model.Error as e:
            print(f'nobby model: {e}', file=err)
            return 1
    if cmd == 'list':
        if rest not in ([], ['--no-check']): return usage()
        return 0 if listing(not rest, out) else 1
    if cmd == 'ask':
        given, words = {}, []
        while rest:
            word = rest.pop(0)
            name, eq, value = word.partition('=')
            if name in ('--model', '--input') and name not in given and (eq or rest): given[name] = value if eq else rest.pop(0)
            elif word.startswith('--'): return usage()
            else: words.append(word)
        if len(words) not in (1, 2) or not words[-1] or '' in given.values(): return usage()
        text, source = None, given.get('--input')
        if source == '-': text = stdin.read()
        elif source:
            try:
                with open(source, errors='replace') as f: text = f.read()
            except OSError as e:
                print(f'nobby model: {source}: cannot be read ({e.strerror})', file=err)
                return 1
        try: answer = model.ask(words[-1], input=text, service=words[0] if len(words) == 2 else None, model=given.get('--model'))
        except model.Error as e:
            print(f'nobby model: {e}', file=err)
            return 1
        print(answer, file=out)
        return 0
    return usage()
