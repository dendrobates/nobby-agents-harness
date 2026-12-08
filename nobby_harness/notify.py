# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Alerts: which channels an alert goes to, and handing it to each one.

An agent says what happened and how urgent it is (priority 1 to 5; 3 default, 4 high, 5 urgent).
It never names a channel. The owner's settings decide where each priority goes. This module
knows nothing about any channel: it reads the routes, finds each channel's file by name and
calls it. Design: docs/design/notifications.md.

Settings, the secret `notify` (read through config.py):

    [routes]
    default = ntfy
    5 = ntfy slack

    [ntfy]
    url = https://ntfy.sh/topic

A priority with no line of its own uses `default`. An empty route sends nothing. Every other
section belongs to the channel of that name and is passed to it unparsed.

A channel is one Python file named after the channel, holding two things:

    SETTINGS = {'url': 'required secret'}          # what its section accepts (see config.py)

    def send(title, message, priority, settings):  # deliver one alert, or raise
        ...

send() returns when the service accepted the alert. To report a failure it raises
notify.Failed('a plain reason') and puts no secret in the reason. Any other exception also counts
as a failure, but only its type is recorded, because its text cannot be trusted to be free of
secrets. post.py has the one HTTPS request most channels need.

Channel files are searched for in two places, in this order:

  1. the `channels` directory beside this file: channels shipped with the harness or by a package
  2. paths.CHANNELS (/usr/local/lib/nobby-agents-harness/channels): channels the owner added

Everything in those directories runs inside every alerting agent, so only root may write there.

Before the `notify` item existed, a unit granted the single item `ntfy-url`. A run that still has
only that behaves as it always did: every alert to that ntfy topic.

Switches (environment): NOBBY_NOTIFY=off sends nothing (NOBBY_NTFY=off is the older name);
NOBBY_NTFY_URL=... sends everything to that ntfy topic, for a run from a checkout.
"""
import importlib.util, os, sys, threading, time
from . import config, paths

ROUTES = ('default', '1', '2', '3', '4', '5')
SHIPPED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'channels')
LIMIT = 25   # seconds for all channels together. Agents allow notify.sh 30 before giving up on it.

class Failed(Exception):
    """A channel did not deliver. The text is a plain reason, safe to record."""

def off():
    """True when the environment switches notifications off."""
    return any(os.environ.get(v, 'on').lower() in ('off', '0', 'false', 'no') for v in ('NOBBY_NOTIFY', 'NOBBY_NTFY'))

def _ntfy_only(url):
    return {'routes': {'default': 'ntfy'}, 'ntfy': {'url': url}}

def settings():
    """The settings for this run -> (settings, the name to use for them in errors)."""
    url = os.environ.get('NOBBY_NTFY_URL')
    if url: return _ntfy_only(url), 'NOBBY_NTFY_URL'
    try:
        return config.load('notify'), 'notify'
    except config.Missing as missing:
        d = os.environ.get('CREDENTIALS_DIRECTORY')
        if not d: raise
        try:
            with open(os.path.join(d, 'ntfy-url')) as f: return _ntfy_only(f.read().strip()), 'secret "ntfy-url"'
        except OSError:
            raise missing

def route(routes, priority, source):
    """The channel names for this priority, in order, each once."""
    for key in routes:
        if key not in ROUTES: raise config.ConfigError(f'{source} [routes]: "{key}" is not a priority (1 to 5, or default)')
    names = routes.get(str(priority), routes.get('default', '')).split()
    return list(dict.fromkeys(names))

def channel(name):
    """The channel called `name` -> its module. Shipped channels take precedence over added ones."""
    if not config.NAME.match(name): raise Failed('not a channel name')
    for folder in (SHIPPED, paths.CHANNELS):
        path = os.path.join(folder, name + '.py')
        if not os.path.isfile(path): continue
        spec = importlib.util.spec_from_file_location('nobby_harness_channel_' + name.replace('-', '_').replace('.', '_'), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not isinstance(getattr(module, 'SETTINGS', None), dict) or not callable(getattr(module, 'send', None)):
            raise Failed('its file does not follow the channel contract (SETTINGS and send)')
        return module
    raise Failed('no channel file by that name is installed')

def deliver(name, title, message, priority, all_settings, source):
    """Hand one alert to one channel. Returns None when it was accepted, else the reason as text
    that is safe to record."""
    try:
        if name not in all_settings: raise config.ConfigError(f'{source}: no [{name}] section')
        module = channel(name)
        module.send(title, message, priority, config.check(all_settings[name], module.SETTINGS, source, name))
    except (Failed, config.ConfigError) as e:
        return str(e)
    except Exception as e:
        return type(e).__name__

def send(title, message, priority=3, log=None):
    """Send one alert to every channel on its route -> True when none failed.

    The channels are called at the same time, so the whole send takes as long as the slowest one
    and never more than LIMIT. One channel failing does not stop the others. Each failure is one
    line on `log` (standard error unless given): the channel, the title and the reason.
    Never raises."""
    log = log or sys.stderr
    def say(what): print(f'notify: {what}', file=log)
    try:
        if off(): return True
        if str(priority) not in ROUTES[1:]:
            say(f'"{title}": priority is not 1 to 5, sent as 3'); priority = 3
        priority = int(priority)
        all_settings, source = settings()
        if 'routes' not in all_settings: raise config.ConfigError(f'{source}: no [routes] section')
        names = route(all_settings['routes'], priority, source)
    except config.ConfigError as e:
        say(f'"{title}" was not sent: {e}'); return False
    done = {}
    def one(name): done[name] = deliver(name, title, message, priority, all_settings, source)
    threads = [threading.Thread(target=one, args=(name,), daemon=True) for name in names]
    for t in threads: t.start()
    end = time.monotonic() + LIMIT
    for t in threads: t.join(max(0, end - time.monotonic()))
    failed = {name: done.get(name, f'no answer in {LIMIT} seconds') for name in names}
    for name, why in failed.items():
        if why: say(f'{name}: "{title}": {why}')
    return not any(failed.values())
