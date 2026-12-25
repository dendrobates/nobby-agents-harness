# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""A command the harness runs for its own purpose: an agent's own program, run to set a token, a
plugin or a proxy in the agent's own settings (nobby keys grant, nobby telemetry on and off, nobby
network limit and open). docs/design/agent-configuration.md, decision 16.

    status, said = own_command.run('mail', ['/opt/agent/bin/agent', 'auth', 'add', '--api-key', token])

It runs in a transient unit with the agent's user, sandbox, limits and environment
(libexec/run-agent AGENT -- COMMAND), whether the agent is running or not. Nothing of a running
agent's process is read for it: through release 0.8.6.1 the command of a running agent got the
environment of /proc/PID/environ, which the agent's process chooses (issue #114).

The command and its input go to the unit through a pipe, and libexec/command-from-pipe inside
the sandbox reads them and becomes the command. They are not in the transient unit's ExecStart=
or its description, which any user reads with systemctl show and which systemd writes to the
journal.

Not enforced: the command is the agent's program, at a path the agent can often write, run as
the agent's user. A compromised agent runs its code in it. It is given nothing the agent does
not hold, and what it prints is not evidence of anything.

Not the same as a command inside the running agent (nobby exec): it has a /tmp of its own, sees
no process of the agent, and is in a unit of its own with the agent's limits.

Python standard library only.
"""
import json, subprocess

RUN_AGENT = '/usr/libexec/nobby-agents-harness/run-agent'
FROM_PIPE = '/usr/libexec/nobby-agents-harness/command-from-pipe'
WAIT = 300                         # seconds for one command


def framed(argv, text=None):
    """What command-from-pipe reads -> bytes: the length of the command, the command as a JSON
    array, then the command's own input."""
    body = json.dumps([str(w) for w in argv]).encode()
    return str(len(body)).encode() + b'\n' + body + (text or '').encode()


def run(agent, argv, text=None):
    """Run a command for an agent -> (exit status, what it printed on standard output and standard
    error). text: its standard input. Never raises: (1, why) when the helper cannot be run or the
    command does not end within WAIT seconds. The status is the command's; 125 and 127 are
    command-from-pipe's, and 1 or 2 with a line that begins "nobby run:" is libexec/run-agent's,
    when the unit could not be read or its mounts did not start."""
    try: r = subprocess.run([RUN_AGENT, agent, '--', FROM_PIPE], input=framed(argv, text), capture_output=True, timeout=WAIT)
    except subprocess.TimeoutExpired: return 1, f'the command did not end within {WAIT} seconds'
    except OSError as e: return 1, f'{RUN_AGENT} could not be run ({e.strerror})'
    return r.returncode, (r.stdout + r.stderr).decode(errors='replace')
