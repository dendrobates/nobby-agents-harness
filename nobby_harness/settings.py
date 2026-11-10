# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Private settings for an agent: only the items its unit grants, nothing else.

Values live in /etc/nobby-agents/private/ (one file per item, readable by root only, never in
git). An agent cannot read that folder. Its unit file grants items by name, for example
    LoadCredential=mail-account:/etc/nobby-agents/private/mail-account
and systemd copies just those into a private directory for that run ($CREDENTIALS_DIRECTORY).
This module reads only from there. An item the unit did not grant does not exist for the agent.

For a manual run, use nobby-run-agent, which starts the command the same way its unit would:
    nobby-run-agent mail -- /usr/bin/python3 triage.py --dry-run
"""
import json, os

def _read(name):
    d = os.environ.get('CREDENTIALS_DIRECTORY')
    if not d:
        raise SystemExit(f'settings: no credentials for this run (needed "{name}"). '
                         'Start it through its unit or with nobby-run-agent.')
    try:
        with open(os.path.join(d, name)) as f: return f.read()
    except FileNotFoundError:
        raise SystemExit(f'settings: "{name}" is not granted to this agent. '
                         f'Add a LoadCredential={name}:... line to its unit.')

def get(name):
    """One value (the file's text, trimmed)."""
    v = _read(name).strip()
    if not v: raise SystemExit(f'settings: "{name}" is empty.')
    return v

def get_list(name):
    """One value per line, blank lines ignored."""
    v = [l.strip() for l in _read(name).splitlines() if l.strip()]
    if not v: raise SystemExit(f'settings: "{name}" is empty.')
    return v

def get_json(name):
    """A JSON object."""
    return json.loads(get(name))
