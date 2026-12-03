# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What the harness knows about agents other people make: for each, how its own client is given
the key proxy's address and a token in place of the key (nobby-keys give, nobby-agent adopt
--keys). One file each, named for the agent. An agent that is not here is given its address and
token by hand (nobby-keys token).

A file has:
    SUMMARY                      the agent's name, as its makers write it
    cli(command) -> [words]      the agent's own command line program, worked out from the command
                                 that starts the agent; None when it cannot be
    steps(address, provider)     what to run with that program, in order: (words, input, may fail).
                                 "{token}" in a word or in the input stands for the token.
    wrong(address, provider)     a sentence when this agent cannot use that address; '' otherwise

And, for an agent whose network is limited (nobby-hosts limit --as, nobby-agent adopt), when it
needs them:
    network(way) -> steps        what to run, as above, so that a part of the agent that does not go by
                                 the proxy variables goes through the way out; way None: what takes that back
    RESOLVER = True              it looks names up itself, so its unit lets it reach the name service
"""
import importlib, pkgutil

def names():
    return sorted(m.name.replace('_', '-') for m in pkgutil.iter_modules(__path__))

def recipe(kind):
    """The file of one agent, by its name. KeyError when there is none."""
    if kind not in names(): raise KeyError(kind)
    return importlib.import_module(f'{__name__}.{kind.replace("-", "_")}')
