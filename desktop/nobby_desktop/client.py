# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The one place nobby-desktop starts a process (docs/design/desktop.md, "Process invocation").

nobby-desktop reads agents with the installed nobby command and its --json output, and with
nothing else: it does not import nobby_harness, reads no file of the harness, and opens no
socket. Every command it runs is one of COMMANDS, with an argument vector and no shell.

It changes an agent with the same command (docs/design/desktop-operations.md): a preview as
the signed-in user, then the apply as "pkexec /usr/bin/nobby ... --yes --expect SHA256 --json",
which polkit authorizes. A Request with privileged set is such an apply.

    request('show', 'mail')            what to run: Request(command, argv)
    text_form(request)                 the text form of the command, for "Copy command"
    interpret(request, outcome)        what the process printed -> Result(request, document, failure)
    Runner().run(view, request, done)  runs it with Gio.Subprocess and calls done(Result)
    adopt(name, command, edited)       the preview of nobby adopt: Request
    adopt(name, command, edited, sha)  its apply through pkexec: a privileged Request
    Runner().apply(request, done)      runs a privileged Request -> False when one is running

request(), text_form() and interpret() use the Python standard library only, so that they are
tested with no display. Runner imports gi when it is constructed.

    Timeout                TIMEOUT seconds for each command; SIGTERM, then SIGKILL after KILL seconds
    Standard output        at most LIMIT bytes; beyond it the process is ended and the read fails
    A newer request        ends the process of the same view; a result is given to done() only when
                           its request is the latest for that view
    schema above SCHEMA    a failure that names the version of nobby
    An error document      a failure with nobby's own code and sentence

    A privileged request  has no timeout and is never ended by this program: it runs as root,
                           and a change ended part-way is worse than one that is late. One
                           runs at a time. Its standard error is read, the last ERR bytes kept
    pkexec exits 126, 127  with no document: the failures not_authorized, no_authorization

A Result has either a document, with status ok or partial, or a Failure(code, message).
message is one English sentence with the command. Text from a document is passed through
clean() before it is put in a message: no control character, and at most SHOWN characters.
"""
import collections, json, os, re, shlex, signal

NOBBY = '/usr/bin/nobby'
PKEXEC = '/usr/bin/pkexec'
SCHEMA = 1                         # the schema of nobby --json this version reads
LIMIT = 8 * 1024 * 1024            # the bytes read of standard output
TIMEOUT = {'list': 15, 'show': 15, 'network show': 15, 'telemetry show': 30, 'adopt': 30}     # seconds, for each command run as the signed-in user
COMMANDS = tuple(TIMEOUT)
ERR = 64 * 1024                    # the bytes kept of the standard error of a privileged request: the last ones
GRACE = 1                          # seconds a pipe may stay open after the process exited
SHA = re.compile(r'[0-9a-f]{64}\Z')
KILL = 2                           # seconds between SIGTERM and SIGKILL
SHOWN = 300                        # the characters shown of text a document holds
AGENT = re.compile(r'[a-z0-9][a-z0-9-]*\Z')        # an agent's name, as nobby new accepts it
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')

# text: the text form, when it is not the argument vector without --json. privileged: an apply through pkexec.
Request = collections.namedtuple('Request', 'command argv text privileged', defaults=(None, False))
# stdout: the bytes read. status: the exit status, or None when the process did not exit by itself.
# ended: None, or why this program ended it or did not start it: timeout, too_large, cancelled, not_installed, not_started.
Outcome = collections.namedtuple('Outcome', 'stdout status ended stderr', defaults=(b'',))
Failure = collections.namedtuple('Failure', 'code message')
# stderr: what a privileged request printed on standard error, as text.
Result = collections.namedtuple('Result', 'request document failure stderr', defaults=('',))

def clean(text, most=SHOWN):
    """Text as it is shown: each control character replaced with "?", and at most `most` characters."""
    text = _CONTROL.sub('?', str(text))
    return text if len(text) <= most else text[:most - 3] + '...'

def request(command, agent=None, since=None):
    """The process to start for a command of COMMANDS -> Request. ValueError for a command that is
    not one of them, an agent's name that is not a name, and --since on a command that takes none."""
    if command not in TIMEOUT or command == 'adopt': raise ValueError(f'not a command nobby-desktop reads with: {command!r}')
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

# The values of the adopt preview document that the window sends back as options, in the order
# the options are written. Each: the key of "values" -> the option words for a value.
def _one(option): return lambda v: [option, _value(v)]
def _each(option): return lambda v: [w for p in _list_of(v) for w in (option, _value(p))]
def _choice(option, *among):
    def words(v):
        if v not in among: raise ValueError(f'{option} takes one of {", ".join(among)}: {v!r}')
        return [option, v]
    return words
def _switch(on, off):
    def words(v):
        if not isinstance(v, bool): raise ValueError(f'not true or false: {v!r}')
        return list(on if v else off)
    return words
def _mode(v):
    if v not in ('scheduled', 'daemon'): raise ValueError(f'not scheduled or daemon: {v!r}')
    return ['--daemon'] if v == 'daemon' else []
def _model(v): return ['--no-model'] if v is None else ['--model', _value(v)]

def _value(v):
    """A value given to nobby as one argument: text with no control character that is not empty
    and does not begin with "-"."""
    if not isinstance(v, str) or not v or v.startswith('-') or _CONTROL.search(v): raise ValueError(f'not a value nobby-desktop gives to nobby: {v!r}')
    return v

def _list_of(v):
    if not isinstance(v, (list, tuple)): raise ValueError(f'not a list of paths: {v!r}')
    return v

ADOPT = collections.OrderedDict((
    ('code', _one('--code')), ('copy', _switch(['--copy'], ['--in-place'])), ('user', _one('--user')), ('ro', _each('--ro')), ('rw', _each('--rw')),
    ('model', _model), ('mode', _mode), ('every', _one('--every')), ('memory', _one('--memory')), ('cgroup', _one('--cgroup')),
    ('network', _choice('--network', 'limited', 'open')), ('kind', _one('--kind')), ('keys', _one('--keys')),
    ('telemetry', _switch([], ['--no-telemetry'])), ('run', _switch([], ['--no-run']))))

def adopt(name, command, edited=None, expect=None):
    """nobby adopt for the window -> Request. command: the agent's command, a list of words.
    edited: the values of the preview document the owner changed, key -> value; a value not in it
    is not sent, and nobby takes its default. Without expect: the preview, as the signed-in
    user. With expect, the sha256 of the preview shown: the apply through pkexec.
    ValueError for a name, a word, a key or a value that is not given to nobby."""
    if not isinstance(name, str) or not AGENT.match(name): raise ValueError(f'not the name of an agent: {name!r}')
    if not isinstance(command, (list, tuple)) or not command: raise ValueError('the command is empty')
    for word in command:
        if not isinstance(word, str) or not word or _CONTROL.search(word): raise ValueError(f'not a word of a command: {word!r}')
    if command[0].startswith('-'): raise ValueError(f'not a program: {command[0]!r}')
    edited = dict(edited or {})
    unknown = [k for k in edited if k not in ADOPT]
    if unknown: raise ValueError(f'not a value of nobby adopt: {unknown[0]!r}')
    options = [w for key, words in ADOPT.items() if key in edited for w in words(edited[key])]
    if expect is None:
        return Request('adopt', [NOBBY, 'adopt', name, *options, '--preview', '--json', '--', *command],
                       shlex.join(['nobby', 'adopt', name, *options, '--preview', '--', *command]))
    if not isinstance(expect, str) or not SHA.match(expect): raise ValueError(f'not a SHA-256: {expect!r}')
    return Request('adopt', [PKEXEC, NOBBY, 'adopt', name, *options, '--yes', '--expect', expect, '--json', '--', *command],
                   shlex.join(['sudo', 'nobby', 'adopt', name, *options, '--', *command]), True)

def words(text):
    """The words of a command typed on one line, split as a shell splits them, with no expansion.
    ValueError for a quote that is not closed."""
    return shlex.split(text)

def text_form(req):
    """The command as a person types it for the text output: "nobby show mail"."""
    return req.text or shlex.join(['nobby', *[w for w in req.argv[1:] if w != '--json']])

def interpret(req, outcome):
    """What a process printed -> Result. Never raises."""
    said, ended = text_form(req), outcome.ended
    printed = _CONTROL.sub(lambda m: m.group() if m.group() == '\n' else '?', outcome.stderr.decode('utf-8', 'replace')) if req.privileged else ''
    def failed(code, message): return Result(req, None, Failure(code, message), printed)
    if ended == 'cancelled': return failed('cancelled', f'"{said}" was ended for a newer request.')
    if ended == 'not_installed' and req.privileged:
        return failed('not_installed', f'{req.argv[0]} or {req.argv[1]} is not installed, and nobby-desktop changes an agent with them. Nothing was changed. The same change at a terminal: {said}')
    if ended == 'not_installed':
        return failed('not_installed', f'{req.argv[0]} is not installed, and nobby-desktop reads agents with the command "{said}".')
    if ended == 'not_started': return failed('not_started', f'The command "{said}" could not be started.')
    if ended == 'timeout': return failed('timeout', f'The command "{said}" did not finish in {TIMEOUT[req.command]} seconds and was ended.')
    if ended == 'too_large': return failed('too_large', f'The command "{said}" printed more than {LIMIT // (1024 * 1024)} MiB and was ended.')
    if req.privileged and not outcome.stdout.strip() and outcome.status == 126:
        return failed('not_authorized', 'The authentication was dismissed or did not succeed. Nothing was changed.')
    if req.privileged and not outcome.stdout.strip() and outcome.status == 127:
        return failed('no_authorization', f'pkexec did not run the command: no authentication agent answered in this session, or polkit refused. Nothing was changed. The same change at a terminal: {said}')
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
    return Result(req, doc, None, printed)

class Runner:
    """Runs requests with Gio.Subprocess, one at a time for each view. Use it from the main loop."""
    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.latest, self.running = {}, {}       # view -> the serial of its latest request; view -> its job in progress
        self.applying = None                     # the privileged job in progress

    def run(self, view, req, done):
        """Start req for a view, ending the view's request in progress. done(Result) is called from
        the main loop, and only when no newer request was made for the view."""
        if req.privileged: raise ValueError('a privileged request is run with apply()')
        serial = self.latest[view] = self.latest.get(view, 0) + 1
        self.cancel(view)
        def finished(result):
            if self.running.get(view) is job: del self.running[view]
            if serial == self.latest[view] and not (result.failure and result.failure.code == 'cancelled'): done(result)
        job = _Job(self.Gio, self.GLib, req, finished)
        self.running[view] = job
        job.start()

    def apply(self, req, done):
        """Start a privileged request -> False, with nothing started, when one is in progress.
        It is not ended by a newer request, by cancel() or by a timeout. done(Result) is called
        from the main loop."""
        if not req.privileged: raise ValueError('not a privileged request')
        if self.applying is not None: return False
        def finished(result):
            self.applying = None
            done(result)
        self.applying = _Job(self.Gio, self.GLib, req, finished)
        self.applying.start()
        return True

    def cancel(self, view):
        job = self.running.pop(view, None)
        if job is not None: job.stop('cancelled')

    def busy(self, view): return view in self.running

class _Job:
    """One process: its output read as it arrives, its timeout, and its end. It is over when the
    process has exited and its pipes are at their end, or GRACE seconds after the exit when a
    process it started still holds a pipe open."""
    def __init__(self, Gio, GLib, req, done):
        self.Gio, self.GLib, self.req, self.done = Gio, GLib, req, done
        self.data, self.err, self.ended, self.proc, self.timer, self.killer, self.over = bytearray(), bytearray(), None, None, 0, 0, False
        self.open, self.exited, self.waiter = 0, False, 0

    def start(self):
        if not all(os.path.exists(p) for p in self.req.argv[:2 if self.req.privileged else 1]):
            self.GLib.idle_add(self._finish, Outcome(b'', None, 'not_installed')); return
        flags = self.Gio.SubprocessFlags.STDOUT_PIPE | (self.Gio.SubprocessFlags.STDERR_PIPE if self.req.privileged else self.Gio.SubprocessFlags.STDERR_SILENCE)
        try: self.proc = self.Gio.Subprocess.new(self.req.argv, flags)
        except self.GLib.Error:
            self.GLib.idle_add(self._finish, Outcome(b'', None, 'not_started')); return
        if not self.req.privileged: self.timer = self.GLib.timeout_add_seconds(TIMEOUT[self.req.command], self._late)
        self.open = 1
        self._read(self.proc.get_stdout_pipe(), self._out)
        if self.req.privileged:
            self.open = 2
            self._read(self.proc.get_stderr_pipe(), self._err)
        self.proc.wait_async(None, self._exited)

    def _read(self, stream, take):
        def got(stream, task):
            try: chunk = stream.read_bytes_finish(task).get_data() or b''
            except self.GLib.Error: chunk = b''
            if chunk and take(chunk) and not self.over: return self._read(stream, take)
            self.open -= 1
            self._settle()
        stream.read_bytes_async(65536, self.GLib.PRIORITY_DEFAULT, None, got)

    def _out(self, chunk):
        """Keep what standard output gave -> whether to read on."""
        self.data += chunk
        if len(self.data) <= LIMIT: return True
        self.stop('too_large')
        return False

    def _err(self, chunk):
        self.err += chunk
        del self.err[:-ERR]
        return True

    def _exited(self, proc, task):
        try: proc.wait_finish(task)
        except self.GLib.Error: pass
        self.exited = True
        if self.open and not self.over: self.waiter = self.GLib.timeout_add_seconds(GRACE, self._waited)
        self._settle()

    def _waited(self):
        self.waiter = 0; self.open = 0; self._settle(); return False

    def _settle(self):
        if self.over or not self.exited or self.open > 0: return
        self._finish(Outcome(bytes(self.data), self.proc.get_exit_status() if self.proc.get_if_exited() else None, self.ended, bytes(self.err)))

    def stop(self, how):
        """End the process: SIGTERM now, SIGKILL after KILL seconds. A privileged one is left to finish."""
        if self.over or self.ended or self.req.privileged: return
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
        if self.over: return False
        for source in (self.timer, self.killer, self.waiter):
            if source: self.GLib.source_remove(source)
        self.timer = self.killer = self.waiter = 0; self.over = True
        if self.ended and outcome.ended is None: outcome = outcome._replace(ended=self.ended)
        self.done(interpret(self.req, outcome))
        return False
