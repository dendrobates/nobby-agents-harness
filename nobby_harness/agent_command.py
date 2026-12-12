# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-agent: what an agent's own code calls from inside its sandbox
(docs/design/commands.md). The owner's command is nobby (cli.py).

    nobby-agent step NAME [KEY=VALUE...] -- COMMAND [ARGS...]   run a command and record it
    nobby-agent note NAME [KEY=VALUE...]                        record one point in time
    nobby-agent notify TITLE [MESSAGE] [PRIORITY]               send the owner a notification
    nobby-agent ask [SERVICE] [--model ID] [--input FILE] TEXT  ask a model and print its answer

An agent in Python has the library for each of these (nobby_harness.otel, notify, model). This
is the same for a shell script and for an agent in any other language. step and note are
implemented here: no other command has them. notify is notify_cli.py and ask is model_cli.py,
which the owner's command uses too.

step records the command's duration and its exit status, and everything the command records
itself is nested under that step. A value that parses as an integer, a decimal number, true or
false is sent as one; anything else is sent as text. The spans are created in otel.py.

Until 0.8.2 nobby-agent was the owner's command, and step and note were nobby-telemetry. The
name nobby-telemetry still runs step and note, for agents written before; it is removed in 0.9.

Exit status: each part's own. note is 0 whether or not the record could be sent, because
telemetry never stops an agent. step is the command's own exit status: 127 when the command is
not found, 126 when it cannot be run, 128 plus the signal number when a signal killed it.
--help prints this and exits with 0; a command line that is wrong gets it on standard error,
and 2.
"""
import os, re, signal, subprocess, sys, time
from . import __version__, model_cli, notify_cli, otel

USAGE = __doc__.split('\n\n')[1]
RECORD = '\n'.join(USAGE.split('\n')[:2])           # the usage of step and note alone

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

def step(name, given, command):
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
               span_id=span, parent=otel.top(), root=False)
    return status

def record(argv, err=None):
    """nobby-agent step and nobby-agent note: argv begins with the word step or note -> the exit
    status. bin/nobby-telemetry, the name the two had before 0.8.2, calls this too."""
    def usage(): print(RECORD, file=err or sys.stderr); return 2
    if len(argv) < 2 or not argv[1]: return usage()
    cmd, name, rest = argv[0], argv[1], argv[2:]
    if cmd == 'note':
        given = values(rest)
        if given is None: return usage()
        now = time.time_ns()
        otel._emit('note', name, now, now, given, parent=otel.top(), root=False)
        return 0
    if cmd == 'step' and '--' in rest:
        at = rest.index('--')
        given, command = values(rest[:at]), rest[at + 1:]
        if given is None or not command: return usage()
        return step(name, given, command)
    return usage()


def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    cmd, rest = argv[0], list(argv[1:])
    if cmd == '--version' and not rest:
        print(f'nobby-agent {__version__}', file=out); return 0
    if cmd in ('-h', '--help', 'help'):
        print(USAGE, file=out); return 0
    if cmd in ('step', 'note'): return record(argv, err)
    if cmd == 'notify':
        # The checks of the settings are the owner's (nobby check, nobby notify test).
        if not rest or rest[0].startswith('--') or len(rest) > 3: return usage()
        return notify_cli.main(rest, out, err)
    if cmd == 'ask': return model_cli.main(argv, out, err, stdin)
    return usage()
