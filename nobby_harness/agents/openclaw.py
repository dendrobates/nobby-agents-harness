# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""OpenClaw. Its gateway is started as: node [options] <code>/dist/index.js gateway ...; its own
command line program is <code>/openclaw.mjs, run by the same node. It takes a provider's address
as a setting and a key on its input, and applies both to a gateway that is running."""
SUMMARY = 'OpenClaw'

def cli(command):
    for word in command[1:]:
        if word.endswith('/dist/index.js'): return [command[0], word[:-len('dist/index.js')] + 'openclaw.mjs']
    return None

def steps(address, provider):
    return [(['config', 'set', f'models.providers.{provider}.baseUrl', address], None, False),
            (['models', 'auth', 'paste-api-key', '--provider', provider], '{token}\n', False)]

def wrong(address, provider): return ''
