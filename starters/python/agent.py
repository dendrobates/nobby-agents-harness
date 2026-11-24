#!/usr/bin/env python3
"""@NAME@: an agent made by `nobby-agent new`. It runs as it is. Edit it, then:

    sudo nobby-agent run @NAME@      run it now, the way its unit does, with its output here
    sudo nobby-agent see @NAME@      what its sandbox lets it see and reach

What it may see, which private items it holds and which model service it asks are in its unit,
/etc/systemd/system/agent-@NAME@.service, one line each.
"""
from nobby_harness import model, otel, paths

STATE = paths.state('@NAME@')       # the one folder this agent may write; it is still there next run
SETTINGS = paths.etc('@NAME@')      # what the administrator edits; the agent reads it and cannot write it

def main():
    print('hello from @NAME@')
    if model.names():                               # a model service the unit granted, by --model
        with otel.step('ask'):                      # one telemetry record: how long, and whether it failed
            answer = model.ask('Reply with the single word: ready')
        print('the model answered:', answer.strip())
    else:
        print('no model service is granted to this agent: sudo nobby-model setup, then add --model NAME to its unit')
    otel.note('done')                               # one moment, recorded

if __name__ == '__main__':
    main()
