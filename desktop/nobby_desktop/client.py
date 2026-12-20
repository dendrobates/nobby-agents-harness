# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The one place nobby-desktop starts a process (docs/design/desktop.md, "Process invocation").

nobby-desktop reads agents with the installed nobby command and its --json output, and with
nothing else: it does not import nobby_harness, reads no file of the harness, and opens no
socket. Every command it runs is one of COMMANDS, with an argument vector and no shell.

    request('show', 'mail')            what to run: Request(command, argv)
    text_form(request)                 the text form of the command, for "Copy command"
    interpret(request, outcome)        what the process printed -> Result(request, document, failure)
    Runner().run(view, request, done)  runs it with Gio.Subprocess and calls done(Result)

request(), text_form() and interpret() use the Python standard library only, so that they are
tested with no display. Runner imports gi when it is constructed.

    Timeout                TIMEOUT seconds for each command; SIGTERM, then SIGKILL after KILL seconds
    Standard output        at most LIMIT bytes; beyond it the process is ended and the read fails
    A newer request        ends the process of the same view; a result is given to done() only when
                           its request is the latest for that view
    schema above SCHEMA    a failure that names the version of nobby
    An error document      a failure with nobby's own code and sentence

A Result has either a document, with status ok or partial, or a Failure(code, message).
message is one English sentence with the command. Text from a document is passed through
clean() before it is put in a message: no control character, and at most SHOWN characters.
"""
import collections, json, os, re, shlex, signal

NOBBY = '/usr/bin/nobby'
SCHEMA = 1                         # the schema of nobby --json this version reads
LIMIT = 8 * 1024 * 1024            # the bytes read of standard output
TIMEOUT = {'list': 15, 'show': 15, 'network show': 15, 'telemetry show': 30}     # seconds, for each command
COMMANDS = tuple(TIMEOUT)
KILL = 2                           # seconds between SIGTERM and SIGKILL
SHOWN = 300                        # the characters shown of text a document holds
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')        # an agent's name, as nobby new accepts it
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')

Request = collections.namedtuple('Request', 'command argv')
# stdout: the bytes read. status: the exit status, or None when the process did not exit by itself.
# ended: None, or why this program ended it or did not start it: timeout, too_large, cancelled, not_installed, not_started.
Outcome = collections.namedtuple('Outcome', 'stdout status ended')
Failure = collections.namedtuple('Failure', 'code message')
Result = collections.namedtuple('Result', 'request document failure')

def clean(text, most=SHOWN):
    """Text as it is shown: each control character replaced with "?", and at most `most` characters."""
    text = _CONTROL.sub('?', str(text))
    return text if len(text) <= most else text[:most - 3] + '...'

def request(command, agent=None, since=None):
    """The process to start for a command of COMMANDS -> Request. ValueError for a command that is
    not one of them, an agent's name that is not a name, and --since on a command that takes none."""
    if command not in TIMEOUT: raise ValueError(f'not a command nobby-desktop runs: {command!r}')
    words = command.split()
    if command == 'list':
        if agent is not None: raise ValueError('nobby list takes no agent')
    else:
        if not isinstance(agent, str) or not AGENT.match(agent): raise ValueError(f'not the name of an agent: {agent!r}')
        words.append(agent)
    if since is not None:
        if command not in ('network show', 'telemetry show') or not isinstance(since, str) or not since.strip() or since.startswith('-'):
            raise ValueError(f'--since is not accepted here: {since!r}')
        words += ['--since', since]
    return Request(command, [NOBBY, *words, '--json'])

def text_form(req):
    """The command as a person types it for the text output: "nobby show mail"."""
    return shlex.join(['nobby', *[w for w in req.argv[1:] if w != '--json']])

def interpret(req, outcome):
    """What a process printed -> Result. Never raises."""
    said, ended = text_form(req), outcome.ended
    def failed(code, message): return Result(req, None, Failure(code, message))
    if ended == 'cancelled': return failed('cancelled', f'"{said}" was ended for a newer request.')
    if ended == 'not_installed':
        return failed('not_installed', f'{req.argv[0]} is not installed, and nobby-desktop reads agents with the command "{said}".')
    if ended == 'not_started': return failed('not_started', f'The command "{said}" could not be started.')
    if ended == 'timeout': return failed('timeout', f'The command "{said}" did not finish in {TIMEOUT[req.command]} seconds and was ended.')
    if ended == 'too_large': return failed('too_large', f'The command "{said}" printed more than {LIMIT // (1024 * 1024)} MiB and was ended.')
    how = 'no exit status' if outcome.status is None else f'exit status {outcome.status}'
    unread = failed('not_json', f'The command "{said}" did not print one JSON document of nobby ({how}).')
    try: doc = json.loads(outcome.stdout.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError): return unread
    if not isinstance(doc, dict) or isinstance(doc.get('schema'), bool) or not isinstance(doc.get('schema'), int): return unread
    if doc['schema'] > SCHEMA:
        return failed('schema', f'This version of nobby-desktop does not read the output of nobby {clean(doc.get("nobby", "?"), 40)}.')
    if doc.get('command') != req.command: return unread
    if doc.get('status') == 'error':
        error = doc.get('error') if isinstance(doc.get('error'), dict) else {}
        return failed(clean(error.get('code') or 'error', 60), clean(error.get('message') or f'The command "{said}" reported an error and gave no message.'))
    if doc.get('status') not in ('ok', 'partial'): return unread
    return Result(req, doc, None)

class Runner:
    """Runs requests with Gio.Subprocess, one at a time for each view. Use it from the main loop."""
    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.latest, self.running = {}, {}       # view -> the serial of its latest request; view -> its job in progress

    def run(self, view, req, done):
        """Start req for a view, ending the view's request in progress. done(Result) is called from
        the main loop, and only when no newer request was made for the view."""
        serial = self.latest[view] = self.latest.get(view, 0) + 1
        self.cancel(view)
        def finished(result):
            if self.running.get(view) is job: del self.running[view]
            if serial == self.latest[view] and not (result.failure and result.failure.code == 'cancelled'): done(result)
        job = _Job(self.Gio, self.GLib, req, finished)
        self.running[view] = job
        job.start()

    def cancel(self, view):
        job = self.running.pop(view, None)
        if job is not None: job.stop('cancelled')

    def busy(self, view): return view in self.running

class _Job:
    """One process: its output read as it arrives, its timeout, and its end."""
    def __init__(self, Gio, GLib, req, done):
        self.Gio, self.GLib, self.req, self.done = Gio, GLib, req, done
        self.data, self.ended, self.proc, self.stream, self.timer, self.killer, self.over = bytearray(), None, None, None, 0, 0, False

    def start(self):
        if not os.path.exists(self.req.argv[0]):
            self.GLib.idle_add(self._finish, Outcome(b'', None, 'not_installed')); return
        try: self.proc = self.Gio.Subprocess.new(self.req.argv, self.Gio.SubprocessFlags.STDOUT_PIPE | self.Gio.SubprocessFlags.STDERR_SILENCE)
        except self.GLib.Error:
            self.GLib.idle_add(self._finish, Outcome(b'', None, 'not_started')); return
        self.timer = self.GLib.timeout_add_seconds(TIMEOUT[self.req.command], self._late)
        self.stream = self.proc.get_stdout_pipe()
        self._read()

    def _read(self): self.stream.read_bytes_async(65536, self.GLib.PRIORITY_DEFAULT, None, self._got)

    def _got(self, stream, task):
        try: chunk = stream.read_bytes_finish(task).get_data() or b''
        except self.GLib.Error: chunk = b''
        if chunk:
            self.data += chunk
            if len(self.data) <= LIMIT: return self._read()
            self.stop('too_large')
        self.proc.wait_async(None, self._exited)

    def _exited(self, proc, task):
        try: proc.wait_finish(task)
        except self.GLib.Error: pass
        self._finish(Outcome(bytes(self.data), proc.get_exit_status() if proc.get_if_exited() else None, self.ended))

    def stop(self, how):
        """End the process: SIGTERM now, SIGKILL after KILL seconds."""
        if self.over or self.ended: return
        self.ended = how
        if self.proc is not None:
            self.proc.send_signal(signal.SIGTERM)
            self.killer = self.GLib.timeout_add_seconds(KILL, self._kill)

    def _late(self):
        self.timer = 0; self.stop('timeout'); return False

    def _kill(self):
        self.killer = 0
        if not self.over and self.proc is not None: self.proc.force_exit()
        return False

    def _finish(self, outcome):
        for source in (self.timer, self.killer):
            if source: self.GLib.source_remove(source)
        self.timer = self.killer = 0; self.over = True
        if self.ended and outcome.ended is None: outcome = outcome._replace(ended=self.ended)
        self.done(interpret(self.req, outcome))
        return False
