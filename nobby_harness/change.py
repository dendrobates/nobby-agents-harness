# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The preview of a command that changes an agent, and the check that the change it writes is
the change that was previewed (docs/design/desktop-operations.md, "Preview and apply").

nobby adopt, nobby paths add, nobby paths remove and nobby remove take three options:

    --preview        work out the change, write nothing, start nothing; no root is required
    --expect SHA256  work the change out again; when its hash is not SHA256, write nothing
    --json           one JSON document on standard output (nobby_harness/json_document.py)

The hash of a change is the SHA-256, in hexadecimal, of its plan: one JSON document with the
command's name, each file it writes with its text, the paths it deletes, the mounts it makes, the
network policy it sets with its hosts, and its effects in order (stop, start, replace_mounts,
create_user, ...), written with sorted keys and no white space (plan()). It is what the preview
document states the command will do. Through commit 00dc7b6 the hash was of the unit's text
alone, and an agent that had become active since the preview was stopped and started by an apply
whose hash still matched (docs/design/desktop-operations.md, decision 14).

A value that only describes what was found, and that a user who is not root may not be able to
read, is not in the plan: the entries of a directory that have another owner, whether the agent's
user can reach a path, the number of tokens.

    words, flags = change.options(words)       take the three options out of a command line
    change.valid(flags, sure)                  whether the three go together
    run = change.Run('adopt', out, err, flags) run.out is where the command prints

In JSON mode a command prints nothing but its document: what it would have printed is in
run.out, a buffer, and is returned as the lines of result.output. A refusal is an error
document with error.code 'refused', or 'preview_changed' for a hash that is not the expected one.

Python standard library only.
"""
import hashlib, io, json, os, re, sys

from . import json_document as jd

SHA = re.compile(r'[0-9a-f]{64}\Z')


class Changed(Exception):
    """The change the command would write is not the one that was previewed. Nothing was written."""


def plan(command, files=(), deletes=(), mounts=(), network=None, effects=(), **more):
    """The hash of a change -> 64 hexadecimal digits.
    files: (path, text) of each file written, in order. deletes: paths, hashed sorted.
    mounts: a dict for each mount, with what identifies it and nothing that is only counted.
    network: a dict, or None when the command sets none. effects: the effects of the preview
    document, {'effect', 'detail'}, in order. more: any other value that states what is done."""
    doc = {'command': command, 'files': [{'path': p, 'text': t} for p, t in files], 'deletes': sorted(deletes),
           'mounts': list(mounts), 'network': network, 'effects': [{'effect': e['effect'], 'detail': e['detail']} for e in effects], **more}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def options(words):
    """Take --preview, --expect SHA256 and --json out of the words of a command line
    -> (the other words, {'preview': bool, 'expect': str or None, 'json': bool}), or (words, None)
    when --expect has no value or is given twice. Words after '--' are an agent's command and
    are not read."""
    rest, flags, words = [], {'preview': False, 'expect': None, 'json': False}, list(words)
    while words:
        word = words.pop(0)
        if word == '--': rest += [word, *words]; break
        if word == '--preview': flags['preview'] = True
        elif word == '--json': flags['json'] = True
        elif word == '--expect' or word.startswith('--expect='):
            value = word.split('=', 1)[1] if '=' in word else (words.pop(0) if words else None)
            if value is None or flags['expect'] is not None: return rest, None
            flags['expect'] = value
        else: rest.append(word)
    return rest, flags


def valid(flags, sure):
    """Whether the options go together: --expect is 64 hexadecimal digits and is not given with
    --preview, and --json is given with --preview or with --yes, since a prompt and a JSON
    document are not combined."""
    if flags is None: return False
    if flags['expect'] is not None and (flags['preview'] or not SHA.match(flags['expect'])): return False
    return not flags['json'] or flags['preview'] or sure


class _Held:
    """Where a command prints while --expect has not been compared: what it prints is kept, and
    written when the hash is the expected one. A refusal for another hash then prints nothing of
    what the command had worked out."""
    def __init__(self, to): self.to, self.kept = to, []
    def write(self, text):
        if self.kept is None: return self.to.write(text)
        self.kept.append(text); return len(text)
    def flush(self):
        if self.kept is None: self.to.flush()
    def release(self):
        if self.kept is not None:
            kept, self.kept = self.kept, None
            self.to.write(''.join(kept)); self.to.flush()
    def readable(self): return False


class Run:
    """One run of a changing command: where it prints, the steps it took, and its document."""

    def __init__(self, command, out, err, flags=None):
        flags = flags or {'preview': False, 'expect': None, 'json': False}
        self.command, self.stdout, self.err = command, out, err
        self.preview, self.expect, self.json = flags['preview'], flags['expect'], flags['json']
        self.out = io.StringIO() if self.json else _Held(out) if self.expect is not None else out
        self.steps = []
        if self.json and out is sys.stdout: self._own_stdout()

    def _own_stdout(self):
        """In JSON mode standard output carries one document and nothing else. A program this
        command runs (the agent's first run, systemctl, useradd) inherits file descriptor 1: it is
        pointed at standard error, and the document is written to the descriptor it was."""
        try:
            sys.stdout.flush()
            kept = os.dup(1)
            os.dup2(2, 1)
            self.stdout = os.fdopen(kept, 'w')
        except (OSError, ValueError): pass

    def step(self, name, status='done', message=None):
        """A step of the apply: done, failed, or not_attempted for a step after one that failed and ended the
        command. message: the sentence for a failed one, or what a done one has to state."""
        self.steps.append({'step': name, 'status': status, 'message': message})

    def check(self, sha):
        """Changed when --expect was given and the hash of the change is another."""
        if self.expect is not None and sha != self.expect:
            raise Changed(f'the change is not the one that was previewed: its SHA-256 is {sha}, and --expect gave {self.expect}. '
                          'Something it depends on changed since the preview. Nothing was written. Preview it again.')
        self._release()

    def _release(self):
        if isinstance(self.out, _Held): self.out.release()

    def refused(self, message, code='refused'):
        """The command changed nothing -> exit status 1. In JSON mode an error document; otherwise
        the sentence on standard error."""
        if self.json: return jd.write(self.stdout, jd.error(self.command, code, f'nobby {self.command}: {message}'), self.err)
        print(f'nobby: {message}', file=self.err)
        return 1

    def document(self, sections):
        """The preview document -> exit status 0. In text mode nothing is printed here: the command
        has printed what it prints before its question."""
        if self.json: jd.write(self.stdout, jd.document(self.command, sections))
        return 0

    def result(self, status, **keys):
        """The end of an apply -> status. In JSON mode the result document: the steps, what the
        command would have printed, and any other key. A step that failed leaves status 1 with a
        document whose status is ok: the document was produced, and result.steps has the failure."""
        self._release()
        if self.json:
            lines = [jd.plain(line, 400) for line in self.out.getvalue().split('\n')]
            while lines and not lines[-1]: lines.pop()
            jd.write(self.stdout, jd.document(self.command, {'result': jd.ok(exit_status=status, steps=self.steps, output=lines, **keys)}))
        return status
