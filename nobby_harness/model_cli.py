# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-model: see the model services there are, and ask one.

    nobby-model list [--no-check]                         each service, and whether it answers
    nobby-model ask [SERVICE] [--model ID] [--input FILE] TEXT    ask a model and print its answer

list shows each service's name, address, form, whether it answers, and the model it asks when
none is named. "answers" means the address replied and did not refuse the key; no model is
asked anything. --no-check sends nothing.

ask prints the model's answer. With --input, TEXT is the instructions and the file is the text
they apply to; --input - reads standard input. Standard input is read only then: a command that
read it whenever it was not a terminal would wait for ever under a caller that leaves it open.
Without SERVICE it asks the service $NOBBY_MODEL names, or
the only one there is. --model asks another model of the same service.

A service's key is a private item. In an agent the unit grants it; at a terminal only root can
read the store, so run as root.

Exit status: 0; 1 when a service did not answer or its settings are wrong, with the reason on
standard error; 2 when the command line is wrong.
"""
import sys
from . import model

USAGE = __doc__.split('\n\n')[1]

def listing(check, out):
    """Print one line per service -> True when nothing is wrong with any of them."""
    rows, good = [], True
    for name in model.names():
        try:
            svc = model.service(name)
            state = model.answers(svc) if check else 'not checked'
            rows.append((name, svc['url'], svc['form'], state, svc['model'] or '-'))
            good = good and state in ('answers', 'not checked')
        except model.Error as e:
            rows.append((name, str(e)))
            good = False
    if not rows:
        print(f'No model services. A service is a file {model.folder()}/<name>.conf.', file=out)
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
                print(f'nobby-model: {source}: cannot be read ({e.strerror})', file=err)
                return 1
        try: answer = model.ask(words[-1], input=text, service=words[0] if len(words) == 2 else None, model=given.get('--model'))
        except model.Error as e:
            print(f'nobby-model: {e}', file=err)
            return 1
        print(answer, file=out)
        return 0
    return usage()
