# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Settings files: one format, one loader, one way to say what is wrong.

Every part of the harness that takes settings uses this module and adds no parser of its own.

The format is sections of `key = value` lines:

    # a comment, on a line of its own
    [routes]
    default = ntfy
    5 = ntfy slack

    [ntfy]
    url = https://ntfy.sh/topic

- A value is the rest of the line, trimmed. It may be empty and may contain `=` and `#`.
- There are no inline comments, continuation lines, quoting or substitutions.
- A section or a key may appear once. Names use a-z, 0-9, `_`, `-` and `.`.

Python's configparser is not used on purpose: it folds an indented line into the value above it
without an error, which is the wrong behavior for a file that holds secrets.

A module declares what each of its sections accepts, as key -> flags:

    ACCEPTS = {'url': 'required secret', 'timeout': 'optional'}

`required` or `optional`, then `secret` for a value that must never be shown. The key `*` accepts
any key and gives the flags for keys not named. check() validates a section against its declaration.

Where settings live is this module's business, not the caller's. load(name) looks in two places:

  1. the secret `name` granted to this run (see settings.py), for settings with secrets
  2. `<name>.conf` in the configuration root (paths.etc), for settings without

Errors are ConfigError and always name the source, then the line, section or key. They never
include a value, so an error in a secret cannot put its value in a log.
"""
import os, re
from . import paths

NAME = re.compile(r'[a-z0-9][a-z0-9_.-]*\Z')
WORDS = {'required', 'optional', 'secret'}

class ConfigError(Exception):
    """Something is wrong with a settings file or with a module's declaration."""

class Missing(ConfigError):
    """There are no settings by that name. A caller with a fallback catches this one."""

def parse(text, source):
    """Text in the format above -> {section: {key: value}}. `source` names the file in errors."""
    out, section = {}, None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'): continue
        if line.startswith('['):
            name = line[1:-1].strip() if line.endswith(']') else ''
            if not NAME.match(name): raise ConfigError(f'{source}, line {n}: not a section heading')
            if name in out: raise ConfigError(f'{source}, line {n}: section [{name}] appears twice')
            section = out[name] = {}
            continue
        key, eq, value = line.partition('=')
        key = key.strip()
        if not eq or not NAME.match(key): raise ConfigError(f'{source}, line {n}: not a "key = value" line')
        if section is None: raise ConfigError(f'{source}, line {n}: "{key}" comes before any [section]')
        if key in section: raise ConfigError(f'{source}, line {n}: "{key}" appears twice in this section')
        section[key] = value.strip()
    return out

def _words(accepts, key, source, section):
    w = accepts.get(key, accepts.get('*'))
    if w is None: return None
    w = set(w.split())
    if w - WORDS or len(w & {'required', 'optional'}) != 1:
        raise ConfigError(f'{source} [{section}]: the declaration for "{key}" must say required or optional')
    return w

def check(values, accepts, source, section):
    """Validate one section's values against its declaration. Returns the values, or raises ConfigError."""
    for key in values:
        if _words(accepts, key, source, section) is None:
            raise ConfigError(f'{source} [{section}]: "{key}" is not a setting here')
    for key in accepts:
        if key != '*' and 'required' in _words(accepts, key, source, section) and not values.get(key):
            raise ConfigError(f'{source} [{section}]: "{key}" is required')
    return values

def shown(values, accepts):
    """The values as safe to print: a secret, or a key with no declaration, shows as ***."""
    def one(key):
        w = accepts.get(key, accepts.get('*'))
        return '***' if w is None or 'secret' in w.split() else values[key]
    return {key: one(key) for key in values}

def load(name):
    """The settings called `name` for this run -> {section: {key: value}}."""
    if not NAME.match(name): raise ConfigError(f'"{name}" is not a settings name')
    d = os.environ.get('CREDENTIALS_DIRECTORY')
    plain = paths.etc(name + '.conf')
    for path, source in ((os.path.join(d, name) if d else None, f'secret "{name}"'), (plain, plain)):
        if not path: continue
        try:
            with open(path) as f: return parse(f.read(), source)
        except FileNotFoundError: continue
        except OSError as e: raise ConfigError(f'{source}: cannot be read ({e.strerror})')
    raise Missing(f'no settings named "{name}": not granted to this run as a secret, and no {plain}')
