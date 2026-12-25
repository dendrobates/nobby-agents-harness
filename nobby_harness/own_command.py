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

The time is bounded by systemd, on the unit: libexec/run-agent --max-seconds MAX sets
RuntimeMaxSec=MAX and TimeoutStopSec=10, so systemd stops the unit MAX seconds after its start
and kills what is left 10 seconds later. Through commit a9e22d1 only this process stopped
waiting, after 300 seconds, and the unit stayed with its command running (both test targets,
2026-12-25). This process waits MAX + GRACE seconds, so that the result is the unit's.

Not the same as a command inside the running agent (nobby exec): it has a /tmp of its own, sees
no process of the agent, and is in a unit of its own with the agent's limits.

Python standard library only.
"""
import json, subprocess, time

RUN_AGENT = '/usr/libexec/nobby-agents-harness/run-agent'
FROM_PIPE = '/usr/libexec/nobby-agents-harness/command-from-pipe'
MAX = 300                          # seconds after which systemd stops the unit of one command
GRACE = 30                         # more seconds this process waits: the 10 of TimeoutStopSec=, and the unit's start and end


def framed(argv, text=None):
    """What command-from-pipe reads -> bytes: the length of the command, the command as a JSON
    array, then the command's own input."""
    body = json.dumps([str(w) for w in argv]).encode()
    return str(len(body)).encode() + b'\n' + body + (text or '').encode()


def run(agent, argv, text=None):
    """Run a command for an agent -> (exit status, what it printed on standard output and standard
    error). text: its standard input. Never raises: (1, why) when the helper cannot be run or the
    unit does not end within MAX + GRACE seconds. A command that systemd stopped at MAX seconds has a status that
    is not 0, and `said` ends with the sentence that it was stopped. The status is the command's; 125 and 127 are
    command-from-pipe's, and 1 or 2 with a line that begins "nobby run:" is libexec/run-agent's,
    when the unit could not be read or its mounts did not start."""
    began = time.monotonic()
    try: r = subprocess.run([RUN_AGENT, '--max-seconds', str(MAX), agent, '--', FROM_PIPE], input=framed(argv, text), capture_output=True, timeout=MAX + GRACE)
    except subprocess.TimeoutExpired: return 1, f'the command did not end within {MAX + GRACE} seconds, and its transient unit may still be there: systemctl list-units "agent-{agent}.cmd-*"'
    except OSError as e: return 1, f'{RUN_AGENT} could not be run ({e.strerror})'
    said = (r.stdout + r.stderr).decode(errors='replace')
    if r.returncode and time.monotonic() - began >= MAX:
        said += ('' if not said or said.endswith('\n') else '\n') + f'the command did not end within {MAX} seconds, and systemd stopped its unit (RuntimeMaxSec={MAX})'
    return r.returncode, said
