# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of notify.sh. The work is in notify.py; this file only reads arguments,
prints, and chooses the exit status.

    notify.sh "title" ["message"] [priority 1-5]    send an alert
    notify.sh --check                               check the settings; show them, secrets masked
    notify.sh --test [priority 1-5]                 send a labeled test to every configured channel

Exit status: 0 when everything asked for worked, 1 when a channel failed or the settings are
wrong, 2 when the command line is.
"""
import sys
from . import config, notify

USAGE = __doc__.split('\n\n')[1]

def _channels(all_settings):
    return [name for name in all_settings if name != 'routes']

def check(out):
    """Print what the settings say and everything wrong with them -> True when nothing is."""
    all_settings, source = notify.settings()
    problems = []
    print(f'settings: {source}', file=out)
    routes = all_settings.get('routes')
    if routes is None: problems.append(f'{source}: no [routes] section')
    else:
        print('[routes]', file=out)
        for key, value in routes.items(): print(f'  {key} = {value}', file=out)
        try: notify.route(routes, 3, source)     # every key is a priority
        except config.ConfigError as e: problems.append(str(e))
        for key, value in routes.items():
            for name in dict.fromkeys(value.split()):
                if name not in all_settings: problems.append(f'{source} [routes]: "{key}" names {name}, which has no [{name}] section')
    for name in _channels(all_settings):
        print(f'[{name}]', file=out)
        try:
            module = notify.channel(name)
        except Exception as e:
            problems.append(f'{source} [{name}]: {e if isinstance(e, notify.Failed) else type(e).__name__}')
            for key in all_settings[name]: print(f'  {key} = ***', file=out)
            continue
        for key, value in config.shown(all_settings[name], module.SETTINGS).items(): print(f'  {key} = {value}', file=out)
        try: config.check(all_settings[name], module.SETTINGS, source, name)
        except config.ConfigError as e: problems.append(str(e))
    for p in problems: print(f'WRONG: {p}', file=out)
    print('nothing wrong found' if not problems else f'{len(problems)} thing(s) wrong', file=out)
    return not problems

def test(priority, out):
    """Send one labeled message through every configured channel -> True when all accepted it."""
    if notify.off():
        print('notifications are switched off by NOBBY_NOTIFY or NOBBY_NTFY: nothing was sent', file=out); return False
    all_settings, source = notify.settings()
    names = _channels(all_settings)
    if not names: print(f'{source}: no channel is configured', file=out); return False
    ok = True
    for name in names:
        why = notify.deliver(name, f'Test of the {name} channel', f'Sent by notify.sh --test at priority {priority}. '
                             'If you are reading this, the channel works.', priority, all_settings, source)
        print(f'{name}: ' + (f'FAILED: {why}' if why else 'accepted'), file=out)
        ok = ok and not why
    return ok

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv or argv[0] in ('-h', '--help'): return usage()
    try:
        if argv[0] == '--check':
            if len(argv) != 1: return usage()
            return 0 if check(out) else 1
        if argv[0] == '--test':
            if len(argv) > 2 or (len(argv) == 2 and argv[1] not in notify.ROUTES[1:]): return usage()
            return 0 if test(int(argv[1]) if len(argv) == 2 else 3, out) else 1
    except config.ConfigError as e:
        print(f'WRONG: {e}', file=out); return 1
    if len(argv) > 3: return usage()
    title = argv[0]
    message = argv[1] if len(argv) > 1 else ''
    priority = (argv[2] if len(argv) > 2 else '') or 3     # an empty third argument has always meant 3
    return 0 if notify.send(title, message, priority, log=err) else 1
