#!/bin/sh
# @NAME@: an agent made by `nobby-agent new --shell`. It runs as it is. Edit it, then:
#
#     sudo nobby-agent run @NAME@      run it now, the way its unit does, with its output here
#     sudo nobby-agent see @NAME@      what its sandbox lets it see and reach
#
# What it may see, which private items it holds and which model service it asks are in its unit,
# /etc/systemd/system/agent-@NAME@.service, one line each.
set -eu
STATE="${NOBBY_AGENTS_STATE:-/var/lib/nobby-agents}/@NAME@"      # the one folder this agent may write
SETTINGS="${NOBBY_AGENTS_ETC:-/etc/nobby-agents}/@NAME@"         # what the administrator edits; read-only here

echo "hello from @NAME@"
if [ -n "${NOBBY_MODEL:-}" ]; then          # a model service the unit granted, by --model
    # nobby-telemetry step records how long the command took and whether it failed.
    answer=$(nobby-telemetry step ask -- nobby-model ask "Reply with the single word: ready")
    echo "the model answered: $answer"
else
    echo "no model service is granted to this agent: sudo nobby-model setup, then add --model NAME to its unit"
fi
nobby-telemetry note done                   # one moment, recorded
