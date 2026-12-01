# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Hermes Agent. Its gateway is started as: <code>/bin/hermes gateway run; that program is also
its command line. It takes the address as model.base_url and keeps keys in a pool: the key it
held is taken out of the pool and the token put in. For its Anthropic provider it accepts only an
address that looks like one of Anthropic's, which one that ends in /anthropic does."""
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
