# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-agent: what an agent's own code calls from inside its sandbox
(docs/design/commands.md). The owner's command is nobby (cli.py).

    nobby-agent step NAME [KEY=VALUE...] -- COMMAND [ARGS...]   run a command and record it
    nobby-agent note NAME [KEY=VALUE...]                        record one point in time
    nobby-agent notify TITLE [MESSAGE] [PRIORITY]               send the owner a notification
    nobby-agent ask [SERVICE] [--model ID] [--input FILE] TEXT  ask a model and print its answer

An agent in Python has the library for each of these (nobby_harness.otel, notify, model). This
is the same for a shell script and for an agent in any other language. This file implements no
command: step and note are telemetry_cli.py, notify is notify_cli.py, ask is model_cli.py.

Until 0.8.2 nobby-agent was the owner's command, and step and note were nobby-telemetry. The
name nobby-telemetry still runs step and note, for agents written before; it is removed in 0.9.

Exit status: each part's own. step is the command's own status. --help prints this and exits
with 0; a command line that is wrong gets it on standard error, and 2.
"""
import sys
from . import __version__, model_cli, notify_cli, telemetry_cli

USAGE = __doc__.split('\n\n')[1]


def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    cmd, rest = argv[0], list(argv[1:])
    if cmd == '--version' and not rest:
        print(f'nobby-agent {__version__}', file=out); return 0
    if cmd in ('-h', '--help', 'help'):
        print(USAGE, file=out); return 0
    if cmd in ('step', 'note'): return telemetry_cli.main(argv, err)
    if cmd == 'notify':
        # The checks of the settings are the owner's (nobby check, nobby notify test).
        if not rest or rest[0].startswith('--') or len(rest) > 3: return usage()
        return notify_cli.main(rest, out, err)
    if cmd == 'ask': return model_cli.main(argv, out, err, stdin)
    return usage()
