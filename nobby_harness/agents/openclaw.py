# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""OpenClaw. Its gateway is started as: node [options] <code>/dist/index.js gateway ...; its own
command line program is <code>/openclaw.mjs, run by the same node. It takes a provider's address
as a setting and a key on its standard input, and applies both to a gateway that is running."""
import json
SUMMARY = 'OpenClaw'

def cli(command):
    for word in command[1:]:
        if word.endswith('/dist/index.js'): return [command[0], word[:-len('dist/index.js')] + 'openclaw.mjs']
    return None

def steps(address, provider):
    return [(['config', 'set', f'models.providers.{provider}.baseUrl', address], None, False),
            (['models', 'auth', 'paste-api-key', '--provider', provider], '{token}\n', False)]

def wrong(address, provider): return ''

# Its browser ignores the proxy environment variables: it is given the egress proxy as an argument. OpenClaw
# refuses to open a page through a proxy unless its own setting for private networks allows it. With
# the egress proxy in between, a page at a private address is refused there.
# Before its browser opens a page OpenClaw resolves the page's host name itself, and stops when it gets
# no answer (getaddrinfo EAI_AGAIN). So its unit allows it to reach the DNS resolver.
RESOLVER = True

def network(way):
    if way is None:
        return [(['config', 'unset', 'browser.extraArgs'], None, True),
                (['config', 'unset', 'browser.ssrfPolicy.dangerouslyAllowPrivateNetwork'], None, True)]
    return [(['config', 'set', 'browser.ssrfPolicy.dangerouslyAllowPrivateNetwork', 'true'], None, False),
            (['config', 'set', 'browser.extraArgs', json.dumps([f'--proxy-server={way}'])], None, False)]
