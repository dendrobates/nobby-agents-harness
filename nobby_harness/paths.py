# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Where code, state and configuration live.

Each root comes from the environment. Unset, it is the packaged location. To run from a
checkout, set the variables.

  variable                packaged location                    holds
  NOBBY_AGENTS_CODE       /usr/share/nobby-agents              agent code and prompts
  NOBBY_AGENTS_STATE      /var/lib/nobby-agents                state, tokens, work directories
  NOBBY_AGENTS_ETC        /etc/nobby-agents                    what the admin edits
  NOBBY_HARNESS_LIBEXEC   /usr/libexec/nobby-agents-harness    notify.sh, sandbox
  NOBBY_HARNESS_STATE     /var/lib/nobby-agents/harness        the two usage logs
  NOBBY_HARNESS_CHANNELS  /usr/local/lib/nobby-agents-harness/channels   notification channels the owner added
  NOBBY_HARNESS_APPROVALS /var/lib/nobby-agents-harness/approvals        approval requests and decisions
  NOBBY_HARNESS_APPROVAL_SERVICE /var/lib/nobby-agents-harness/approval-service   what the approval service showed where
  NOBBY_HARNESS_MODELS    /usr/share/nobby-agents-harness/models     templates `nobby model add` offers (read in model.py)
  NOBBY_HARNESS_TELEMETRY_BACKENDS /usr/share/nobby-agents-harness/telemetry-backends   backends the package ships (read in telemetry_proxy.py)

A path under a root is the same wherever the root is: state('mail/state') is
/var/lib/nobby-agents/mail/state unless NOBBY_AGENTS_STATE says otherwise.

Shared services (docs/design/services.md) have four roots, and everything a service has is found under
them by the service's name, so a new service adds no line here:

  NOBBY_HARNESS_SERVICES        /usr/share/nobby-agents-harness/services        declarations a package ships
  NOBBY_HARNESS_SERVICES_ADDED  /usr/local/share/nobby-agents-harness/services  declarations the owner added
  NOBBY_HARNESS_SERVICES_RUN    /run/nobby-agents-harness/services              sockets: <name>/<agent>/socket
  NOBBY_HARNESS_SERVICES_STATE  /var/lib/nobby-agents-harness/services          each service's own state: <name>/
"""
import os

def _root(var, packaged):
    return os.environ.get(var) or packaged

CODE = _root('NOBBY_AGENTS_CODE', '/usr/share/nobby-agents')
STATE = _root('NOBBY_AGENTS_STATE', '/var/lib/nobby-agents')
ETC = _root('NOBBY_AGENTS_ETC', '/etc/nobby-agents')
LIBEXEC = _root('NOBBY_HARNESS_LIBEXEC', '/usr/libexec/nobby-agents-harness')
CHANNELS = _root('NOBBY_HARNESS_CHANNELS', '/usr/local/lib/nobby-agents-harness/channels')
APPROVALS = _root('NOBBY_HARNESS_APPROVALS', '/var/lib/nobby-agents-harness/approvals')

def code(*p): return os.path.join(CODE, *p)
def state(*p): return os.path.join(STATE, *p)
def etc(*p): return os.path.join(ETC, *p)
def tool(name): return os.path.join(LIBEXEC, name)
def approvals(*p): return os.path.join(APPROVALS, *p)
def approval_service(*p):
    return os.path.join(os.environ.get('NOBBY_HARNESS_APPROVAL_SERVICE') or '/var/lib/nobby-agents-harness/approval-service', *p)
def harness_state(*p):
    return os.path.join(os.environ.get('NOBBY_HARNESS_STATE') or state('harness'), *p)

_SERVICE = {'declared': ('NOBBY_HARNESS_SERVICES', '/usr/share/nobby-agents-harness/services'),
            'added': ('NOBBY_HARNESS_SERVICES_ADDED', '/usr/local/share/nobby-agents-harness/services'),
            'run': ('NOBBY_HARNESS_SERVICES_RUN', '/run/nobby-agents-harness/services'),
            'state': ('NOBBY_HARNESS_SERVICES_STATE', '/var/lib/nobby-agents-harness/services')}
def service(kind, *p):
    """A path under one of the four service roots: service('run', 'mail-send', 'scheduler', 'socket')."""
    var, packaged = _SERVICE[kind]
    return os.path.join(os.environ.get(var) or packaged, *p)
