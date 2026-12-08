# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-agent: an agent that is a shell script, or is written in any
language, records what it is doing. The spans are created in otel.py; this file reads arguments and
runs the command it is given.

    nobby-agent step NAME [KEY=VALUE...] -- COMMAND [ARGS...]   run a command and record it
    nobby-agent note NAME [KEY=VALUE...]                        record one point in time

step records the command's duration and its exit status, and everything the command records
itself is nested under that step. A value that parses as an integer, a decimal number, true or
false is sent as one; anything else is sent as text.

Exit status: note is 0 whether or not the record could be sent, because telemetry never stops
an agent. step is the command's own exit status: 127 when the command is not found, 126 when it
cannot be run, 128 plus the signal number when a signal killed it. 2 when the command line is
wrong.
"""
import os, re, signal, subprocess, sys, time
from . import otel

USAGE = __doc__.split('\n\n')[1]
KEY = re.compile(r'[A-Za-z_][A-Za-z0-9_.]*\Z')
FORWARD = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

def value(text):
    """'14' -> 14, '0.5' -> 0.5, 'true' -> True, anything else as it is."""
    if text in ('true', 'false'): return text == 'true'
    if re.fullmatch(r'-?\d+', text): return int(text)
    if re.fullmatch(r'-?\d+\.\d+', text): return float(text)
    return text

def values(words):
    """['messages=14', 'reason=nothing new'] -> {'messages': 14, 'reason': 'nothing new'}, or
    None when an argument is not KEY=VALUE."""
    out = {}
    for word in words:
        key, eq, text = word.partition('=')
        if not eq or not KEY.match(key): return None
        out[key] = value(text)
    return out

def run(name, given, command):
    """Run the command, record it as a step -> its exit status."""
    span = otel.new_span_id()
    # What the command records itself joins this trace, under this step.
    env = dict(os.environ, AGENT_TRACE_ID=otel.trace_id(), AGENT_PARENT_SPAN=span)
    start, child, error = time.time_ns(), None, None
    try: child = subprocess.Popen(command, env=env)
    except FileNotFoundError: status, error = 127, 'not_found'
    except OSError: status, error = 126, 'cannot_run'
    if child:
        # A signal sent to this command is meant for the one it runs: forward it and keep waiting,
        # so that the step is still recorded.
        def forward(number, frame):
            try: child.send_signal(number)
            except OSError: pass
        old = {s: signal.signal(s, forward) for s in FORWARD}
        try: code = child.wait()
        finally:
            for s, handler in old.items(): signal.signal(s, handler)
        if code < 0: status, error = 128 - code, f'signal_{-code}'
        else: status, error = code, f'exit_{code}' if code else None
    otel._emit('step', name, start, time.time_ns(), {**given, 'exit_status': status}, ok=status == 0, error=error,
               span_id=span, parent=otel._parent, root=False)
    return status

def main(argv, err=None):
    def usage(): print(USAGE, file=err or sys.stderr); return 2
    if len(argv) < 2 or not argv[1]: return usage()
    cmd, name, rest = argv[0], argv[1], argv[2:]
    if cmd == 'note':
        given = values(rest)
        if given is None: return usage()
        now = time.time_ns()
        otel._emit('note', name, now, now, given, parent=otel._parent, root=False)
        return 0
    if cmd == 'step' and '--' in rest:
        at = rest.index('--')
        given, command = values(rest[:at]), rest[at + 1:]
        if given is None or not command: return usage()
        return run(name, given, command)
    return usage()
