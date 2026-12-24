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

A command that takes settings out of a file uses without() for the new text and rewrite() to put
it in place (design/agent-removal.md, "Rewriting services.conf and approvals.conf"). without()
removes whole lines, or one word of a value, and changes no other byte. Nothing here adds a
setting or changes one: the owner's editor does that.
"""
import os, re, stat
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

def without(text, source, lines=(), words=(), empty=False):
    """The text of a settings file with some settings taken out -> the new text. Nothing is written.
    lines: (section, key) pairs; the line of each is removed.
    words: (section, key, word) triples; the value of that key is words separated by whitespace, and every
    occurrence of the word is removed with the whitespace before it, or after it when it is the first. A value
    left with no word: the line is removed.
    empty: True removes the heading of a section in which this call removed a line and no key is left.
    A pair or triple that names nothing in the text removes nothing. Every other byte stays: comments, blank
    lines, order, spacing and line endings. The new text is parsed and compared with the settings of `text`
    less what was to be removed; a difference raises ConfigError, as does a text that does not parse."""
    was = parse(text, source)
    lines, by = set(lines), {}
    for section, key, word in words: by.setdefault((section, key), set()).add(word)
    want = {name: dict(keys) for name, keys in was.items()}
    for (section, key) in lines: want.get(section, {}).pop(key, None)
    for (section, key), gone in by.items():
        if key not in want.get(section, {}): continue
        left = [w for w in want[section][key].split() if w not in gone]
        if left: want[section][key] = left
        else: del want[section][key]
    touched = {s for s in was if want[s] != was[s]}
    if empty:
        for name in touched:
            if not want[name]: del want[name]
    out, section = [], None
    for raw in text.splitlines(keepends=True):
        line = raw.strip()
        if line.startswith('['):
            section = line[1:-1].strip()
            if section in was and section not in want: continue        # the heading of a section left with no key
        elif line and not line.startswith('#'):
            key = line.partition('=')[0].strip()
            if key not in want.get(section, {}): continue              # the line is removed
            if (section, key) in by: raw = _less(raw, by[section, key])
        out.append(raw)
    new = ''.join(out)
    got = parse(new, source)
    same = got.keys() == want.keys() and all(
        got[s].keys() == want[s].keys() and all(got[s][k].split() == v if isinstance(v, list) else got[s][k] == v for k, v in want[s].items())
        for s in want)
    if not same: raise ConfigError(f'{source}: the text with those settings removed does not have the settings that were to stay; nothing was written')
    return new

def _less(raw, gone):
    """One "key = value" line without the words in `gone`: each with the whitespace before it, or after it
    when it is the first word of the value. At least one word stays; without() removes the line otherwise."""
    head, eq, rest = raw.partition('=')
    parts = re.split(r'(\s+)', rest)                  # words at even indexes, the whitespace between at odd ones
    first = next(i for i in range(0, len(parts), 2) if parts[i])
    for i in range(0, len(parts), 2):
        if parts[i] not in gone: continue
        parts[i] = ''
        if i == first:
            if i + 1 < len(parts) and any(parts[j] for j in range(i + 2, len(parts), 2)): parts[i + 1] = ''
            first = next((j for j in range(i + 2, len(parts), 2) if parts[j]), first)
        else: parts[i - 1] = ''
    return head + eq + ''.join(parts)

def rewrite(path, new, was):
    """Replaces the settings file `path`, whose text was `was` when `new` was computed from it, with `new`.
    The text is written to PATH.new, in the same directory, with the owner, group and mode of the existing
    file, and that file replaces the existing one with os.replace(): a reader gets the earlier text or the new
    one. Refused, with ConfigError and `path` unchanged: a path that is not a regular file, and a file whose
    text is no longer `was`. Two commands that rewrite one file at the same time are not excluded: the second
    is refused only when it reads after the first has replaced the file."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode): raise ConfigError(f'{path}: not a regular file, so it is not rewritten')
        with open(path) as f: now = f.read()
    except OSError as e: raise ConfigError(f'{path}: cannot be read ({e.strerror})') from None
    if now != was: raise ConfigError(f'{path}: it changed after it was read; nothing was written')
    temp = path + '.new'
    try:
        try: os.unlink(temp)                                  # what an interrupted rewrite left
        except FileNotFoundError: pass
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            if (st.st_uid, st.st_gid) != (os.geteuid(), os.getegid()): os.fchown(fd, st.st_uid, st.st_gid)
            os.fchmod(fd, stat.S_IMODE(st.st_mode))
            data = new.encode()
            while data: data = data[os.write(fd, data):]
            os.fsync(fd)
        finally: os.close(fd)
        os.replace(temp, path)
    except OSError as e:
        try: os.unlink(temp)
        except OSError: pass
        raise ConfigError(f'{path}: cannot be replaced ({e.strerror}); it is unchanged') from None
