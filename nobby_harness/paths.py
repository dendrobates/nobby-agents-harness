# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Where code, state and configuration live.

Each root comes from the environment. Unset, it points at the development tree (the checkout
this file is in) when the library runs from one, and at the packaged location otherwise.

  variable                packaged location                    holds
  NOBBY_AGENTS_CODE       /usr/share/nobby-agents              agent code and prompts
  NOBBY_AGENTS_STATE      /var/lib/nobby-agents                state, tokens, work folders
  NOBBY_AGENTS_ETC        /etc/nobby-agents                    what the admin edits
  NOBBY_HARNESS_LIBEXEC   /usr/libexec/nobby-agents-harness    notify.sh, sandbox
  NOBBY_HARNESS_STATE     /var/lib/nobby-agents/harness        the two usage logs

A path under a root is the same in every layout: state('ust/mail/state') is
~/agents/ust/mail/state in the tree and /var/lib/nobby-agents/ust/mail/state when packaged.
"""
import os

_here = os.path.dirname(os.path.abspath(__file__))
# .../_lib/nobby_harness/paths.py means a development tree whose root is two levels up.
_tree = os.path.dirname(os.path.dirname(_here)) if os.path.basename(os.path.dirname(_here)) == '_lib' else None

def _root(var, packaged, sub=None):
    v = os.environ.get(var)
    if v: return v
    if _tree: return os.path.join(_tree, sub) if sub else _tree
    return packaged

CODE = _root('NOBBY_AGENTS_CODE', '/usr/share/nobby-agents')
STATE = _root('NOBBY_AGENTS_STATE', '/var/lib/nobby-agents')
ETC = _root('NOBBY_AGENTS_ETC', '/etc/nobby-agents')
LIBEXEC = _root('NOBBY_HARNESS_LIBEXEC', '/usr/libexec/nobby-agents-harness', '_lib')

def code(*p): return os.path.join(CODE, *p)
def state(*p): return os.path.join(STATE, *p)
def etc(*p): return os.path.join(ETC, *p)
def tool(name): return os.path.join(LIBEXEC, name)
def harness_state(*p):
    default = state('_lib', 'state') if _tree else state('harness')
    return os.path.join(os.environ.get('NOBBY_HARNESS_STATE') or default, *p)
