# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Hermes Agent. Its gateway is started as: <code>/bin/hermes gateway run; that program is also
its command line. It takes the address as model.base_url and stores keys in a pool: the key it
held is removed from the pool and the token added. For its Anthropic provider it accepts only an
address that looks like one of Anthropic's, which one that ends in /anthropic does.

It supports plugins: a directory under plugins/ in its own directory, ~/.hermes, enabled and removed with
its own commands. The harness's plugin for it is plugins/hermes (docs/design/hermes-plugin.md),
and nobby telemetry on installs it. Which plugins are enabled is a list in its config.yaml."""
import os
SUMMARY = 'Hermes Agent'

def cli(command):
    return [command[0]] if command and os.path.basename(command[0]) == 'hermes' else None

def steps(address, provider):
    return [(['config', 'set', 'model.base_url', address], None, False),
            (['auth', 'remove', provider, '1'], None, True),
            (['auth', 'add', provider, '--type', 'api-key', '--api-key', '{token}'], None, False)]

def wrong(address, provider):
    if provider == 'anthropic' and not address.endswith('/anthropic'):
        return ('Hermes Agent uses an address for its Anthropic provider only when it ends in /anthropic: '
                'the model service has to be named "anthropic" for it')
    return ''


PLUGIN = 'nobby'                   # the name of the harness's plugin, as Hermes Agent knows it

def plugin_home(grants):
    """Hermes Agent's own directory, from the grants of the agent's unit: the one it may write
    that is named .hermes. None when no grant is."""
    for option, path in grants:
        if option == '--rw' and path and os.path.basename(path.rstrip('/')) == '.hermes': return path.rstrip('/')
    return None

def plugin_parts(): return ('plugins', PLUGIN)       # the plugin's path under that directory

def plugin_on(): return [(['plugins', 'enable', PLUGIN], False)]     # (arguments of its own command, may fail)

def plugin_off(): return [(['plugins', 'remove', PLUGIN], False)]    # removes the directory and its name from the settings

def plugin_enabled(home):
    """Whether Hermes Agent's settings list the plugin as enabled: under "plugins:" in its
    config.yaml, the list "enabled:". False when the file cannot be read."""
    try:
        with open(os.path.join(home, 'config.yaml')) as f: lines = f.read().splitlines()
    except OSError: return False
    for i, line in enumerate(lines):
        if line.rstrip() == '  enabled:':
            for below in lines[i + 1:]:
                if not below.startswith('    - '): break
                if below[6:].strip().strip('"\'') == PLUGIN: return True
    return False
