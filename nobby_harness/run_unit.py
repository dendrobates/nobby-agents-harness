# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby run AGENT: start the agent's own unit and print what that invocation writes
(docs/design/agent-configuration.md, decision 9).

    run_unit.run(agent, out, err) -> exit status

There is no second unit and no copy of a setting: systemd starts agent-NAME.service as a timer
would, with its start record, its run span and its limits. What is printed is what the
invocation wrote to the journal, both streams together, in the journal's order. There is no
terminal and no input.

Programs, by absolute path:

    journalctl --sync                                 journald writes what it has received, before the next
    journalctl -n 0 --show-cursor                     the place in the journal before the start
    systemctl show UNIT -p ActiveState -p InvocationID    whether the unit is running already
    journalctl -f -o json --after-cursor C -u UNIT    the entries of the unit, as they are written
    systemctl start --wait UNIT                       starts the unit and waits until it has ended;
                                                      not run for a unit that is running already
    systemctl show UNIT -p ActiveState -p SubState -p InvocationID     once before, and every POLL seconds while a joined invocation runs
    journalctl --sync                                 journald writes what it has received
    journalctl -o json --after-cursor C -u UNIT       the entries after the last one printed

The invocation is the one PID 1 names in its first entry about the unit after the start, or
the one the unit holds when it is running already: `nobby run` then joins that invocation and
says so. It issues no start for a unit that is running: `systemctl start --wait` for a unit
whose invocation ended a moment before starts a second one (both test targets, 2026-12-25).
It waits for PID 1's entry that the joined invocation ended, which the follower gives. An entry
can be lost, so every POLL seconds it asks systemd for the unit's state and invocation ID, and
stops when the unit holds another invocation, or is inactive or failed (over()). An entry of the unit that PID 1 did not write is printed when its
_SYSTEMD_INVOCATION_ID is that invocation's, and also when it has none and no later invocation
of the unit has begun. journald looks up a unit's invocation ID when it writes an entry, and
writes what a process printed some time after the unit ended: the lines of a process that
ends at once then have the unit and no invocation ID (systemd issue 2913; 2 of 6 runs on one
test target, 2026-12-24). For the same reason the end of the output is read after
`journalctl --sync`: without it lines were missing on both test targets.

The exit status is the invocation's, from PID 1's entries about it, because systemd unloads a
unit that has ended and then reports no result for it:

    0          PID 1 wrote that the unit was deactivated successfully
    N          the main process exited with status N (EXIT_CODE=exited, EXIT_STATUS=N)
    1          any other failure: a signal, a timeout, a memory limit; the result is printed
    systemctl's own, when it did not start the unit: its message is printed
    1          a joined invocation ended and the journal has no entry of how, or systemd stopped
               answering while it ran: which one is printed

System units, as root. A user's own unit is not started here: its manager is not PID 1 and its
entries are named otherwise; `nobby run` as a user who is not root runs libexec/run-agent, as
before. Ctrl-C ends the output and leaves the unit running.

Python standard library only.
"""
import json, subprocess, sys, threading

SYSTEMCTL, JOURNALCTL = '/usr/bin/systemctl', '/usr/bin/journalctl'
SUCCESS, FAILED = '7ad2d189f7e94e70a38c781354912448', 'd9b373ed55a64feb8242e02dbe79a49c'      # systemd's message IDs: a unit deactivated successfully, a unit failed
STARTING = '7d4958e842da4a758f6c1cdc7b36dcc5'                                                   # "Starting UNIT": PID 1 writes it with the ID of the invocation that begins
ENDED = ('inactive', 'failed')     # the states in which no invocation of the unit runs
RUNNING = ('active', 'activating', 'reloading')
FIELDS = 'MESSAGE,_PID,_SYSTEMD_INVOCATION_ID,INVOCATION_ID,EXIT_CODE,EXIT_STATUS,UNIT_RESULT,MESSAGE_ID'
WAIT = 10                          # seconds, for a program that answers at once
POLL = 3                           # seconds between two questions to systemd while a joined invocation runs
SILENT = 5                         # questions in a row with no answer after which the wait is given up


def _out(argv):
    try: return subprocess.run(argv, capture_output=True, text=True, timeout=WAIT).stdout
    except (OSError, subprocess.SubprocessError): return ''


def _text(message):
    """The MESSAGE of a journal entry as text: journalctl gives bytes that are not UTF-8 as a list of numbers."""
    if isinstance(message, list):
        try: return bytes(message).decode(errors='replace')
        except (ValueError, TypeError): return ''
    return '' if message is None else str(message)


def held(unit):
    """What systemd says of the unit -> (ActiveState, SubState, InvocationID), or None when it did not answer."""
    got = dict(l.split('=', 1) for l in _out([SYSTEMCTL, 'show', unit, '-p', 'ActiveState', '-p', 'SubState', '-p', 'InvocationID']).splitlines() if '=' in l)
    if 'ActiveState' not in got or 'InvocationID' not in got: return None
    return got['ActiveState'].strip(), got.get('SubState', '').strip(), got['InvocationID'].strip()


def over(now, invocation):
    """Whether what systemd says of the unit shows that `invocation` has ended. systemd keeps the invocation ID of a
    unit that is failed until it is reset, and of one that is inactive for a moment (both test targets,
    2026-12-25), so the ID alone does not say it: through commit d02c66c it was the only test, and a joined run
    whose end the journal did not give waited without end for a unit that had failed. A unit with Restart= does
    not come here: `nobby run` restarts a daemon agent and follows its log (agent_cli.py), so no automatic
    restart is pending for a unit this module waits for."""
    state, sub, holds = now
    return holds != invocation or state in ENDED


def await_end(unit, invocation, ended):
    """Waits for the end of an invocation that was not started here -> True, or False when systemd gave no answer
    SILENT times in a row. `ended` is set when PID 1's entry of the end was read. No start is issued."""
    silent = 0
    while not ended.wait(POLL):
        now = held(unit)
        if now is None:
            silent += 1
            if silent >= SILENT: return False
        elif over(now, invocation): return True             # the entry of the end was not read; systemd says the invocation is over
        else: silent = 0
    return True


class Invocation:
    """What the entries of one invocation state. feed() takes one line of `journalctl -o json`."""
    def __init__(self, out, known=None):
        """known: the ID of the invocation joined. None for a run this command starts: its invocation is then the
        first one PID 1 writes "Starting UNIT" for. An invocation that ended between the cursor and the start has
        entries after the cursor too, and through commit d02c66c the first invocation PID 1 named was taken."""
        self.out, self.id, self.cursor = out, known, None
        self.lines, self.code, self.status, self.result, self.ended = 0, None, None, None, False
        self.later = False             # PID 1 has written about a later invocation of the unit

    def feed(self, line):
        try: e = json.loads(line)
        except ValueError: return
        if not isinstance(e, dict): return
        if isinstance(e.get('__CURSOR'), str): self.cursor = e['__CURSOR']
        if e.get('_PID') == '1':
            named = e.get('INVOCATION_ID')
            if self.id is None and isinstance(named, str) and named and e.get('MESSAGE_ID') == STARTING: self.id = named
            if self.id and isinstance(named, str) and named and named != self.id: self.later = True
            if not self.id or named != self.id: return
            if 'EXIT_STATUS' in e: self.code, self.status = e.get('EXIT_CODE'), e['EXIT_STATUS']
            if 'UNIT_RESULT' in e: self.result = e['UNIT_RESULT']
            if e.get('MESSAGE_ID') == SUCCESS: self.result, self.ended = self.result or 'success', True
            elif e.get('MESSAGE_ID') == FAILED: self.ended = True
        elif self.id and (e.get('_SYSTEMD_INVOCATION_ID') == self.id or (not e.get('_SYSTEMD_INVOCATION_ID') and not self.later)):
            self.lines += 1
            print(_text(e.get('MESSAGE')), file=self.out, flush=True)

    def exit_status(self):
        """The invocation's exit status, or None when PID 1's entries do not state how it ended."""
        if self.result == 'success': return 0
        if self.code == 'exited' and str(self.status).isdigit() and int(self.status): return int(self.status)
        return 1 if self.ended or self.result else None


def run(agent, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    unit = f'agent-{agent}.service'
    _out([JOURNALCTL, '--sync'])                            # what an earlier invocation printed is before the cursor
    cursor = next((l.split(': ', 1)[1] for l in _out([JOURNALCTL, '-n', '0', '--show-cursor']).splitlines() if l.startswith('-- cursor: ')), None)
    if cursor is None:
        print(f'nobby run: the journal could not be read, so the output of {unit} would not be printed. Nothing was started.', file=err); return 1
    shown = held(unit) or ('', '', '')
    runs = shown[0] in RUNNING
    if runs and not shown[2]:
        print(f'nobby run: systemd reports {unit} as {shown[0]} with no invocation ID, so which run to follow is not known. Nothing was started.', file=err); return 1
    joined = runs
    if joined:
        print(f'{unit} is running already (invocation {shown[2]}). Nothing new was started: what it writes from now follows, until it ends.', file=out, flush=True)
    seen = Invocation(out, shown[2] if joined else None)
    entries = [JOURNALCTL, '-q', '-o', 'json', f'--output-fields={FIELDS}']
    try: follower = subprocess.Popen([*entries, '-f', '--after-cursor', cursor, '-u', unit], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors='replace')
    except OSError as e:
        print(f'nobby run: journalctl could not be run ({e.strerror}). Nothing was started.', file=err); return 1
    ended = threading.Event()
    def read():
        for line in follower.stdout:
            seen.feed(line)
            if seen.ended: ended.set()
    reader = threading.Thread(target=read, daemon=True); reader.start()
    interrupted, started, answered = False, None, True
    try:
        if joined: answered = await_end(unit, seen.id, ended)
        else: started = subprocess.run([SYSTEMCTL, 'start', '--wait', unit], capture_output=True, text=True)
    except KeyboardInterrupt: interrupted = True
    except OSError as e: print(f'nobby run: systemctl could not be run ({e.strerror}).', file=err)
    _out([JOURNALCTL, '--sync'])
    follower.terminate(); reader.join(WAIT)
    try: follower.wait(WAIT)
    except subprocess.SubprocessError: pass
    for line in _out([*entries, '--after-cursor', seen.cursor or cursor, '-u', unit]).splitlines(): seen.feed(line)
    if interrupted:
        print(f'{unit} was left running. Its log: journalctl -u {unit} -f', file=out); return 130
    status = seen.exit_status()
    if joined:
        if status is not None:
            if status and seen.code != 'exited': print(f'{unit}: {seen.result or "failed"}', file=out)
            return status
        if answered: print(f'nobby run: invocation {seen.id} of {unit} ended, and the journal has no entry of how it ended.', file=err)
        else: print(f'nobby run: systemd did not answer, so whether invocation {seen.id} of {unit} has ended is not known. Its log: journalctl -u {unit} -f', file=err)
        return 1
    if started is None: return 1 if status is None else status
    if status is None:                                      # PID 1 wrote nothing about an invocation: systemd did not start the unit
        said = (started.stderr or '').strip()
        if said: print(said, file=err)
        if started.returncode == 0: print(f'nobby run: systemd reported no result for {unit}.', file=err)
        return started.returncode or 1
    if status and seen.code != 'exited': print(f'{unit}: {seen.result or "failed"}', file=out)
    return status
