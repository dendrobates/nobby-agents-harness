# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The preview of a command that changes an agent, and the check that the change it writes is
the change that was previewed (docs/design/desktop-operations.md, "Preview and apply").

nobby adopt, nobby paths add, nobby paths remove and nobby remove take three options:

    --preview        work out the change, write nothing, start nothing; no root is required
    --expect SHA256  work the change out again; when its hash is not SHA256, write nothing
    --json           one JSON document on standard output (nobby_harness/json_document.py)

The hash of a change is the SHA-256, in hexadecimal, of the bytes the command would write to
the agent's unit and its timer, with one newline between them, or of the unit alone when it
writes no timer. nobby remove writes no unit: its hash is of the sorted paths it would delete,
one on each line.

    words, flags = change.options(words)       take the three options out of a command line
    change.valid(flags, sure)                  whether the three go together
    run = change.Run('adopt', out, err, flags) run.out is where the command prints

In JSON mode a command prints nothing but its document: what it would have printed is in
run.out, a buffer, and is returned as the lines of result.output. A refusal is an error
document with error.code 'refused', or 'preview_changed' for a hash that is not the expected one.

Python standard library only.
"""
import hashlib, io, os, re, sys

from . import json_document as jd

SHA = re.compile(r'[0-9a-f]{64}\Z')


class Changed(Exception):
    """The change the command would write is not the one that was previewed. Nothing was written."""


def sha256(unit, timer=None):
    """The hash of the text of a unit, and of its timer when one is written."""
    return hashlib.sha256((unit if timer is None else unit + '\n' + timer).encode()).hexdigest()


def sha256_paths(found):
    """The hash of a set of paths: sorted, one on each line."""
    return hashlib.sha256('\n'.join(sorted(found)).encode()).hexdigest()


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


class Run:
    """One run of a changing command: where it prints, the steps it took, and its document."""

    def __init__(self, command, out, err, flags=None):
        flags = flags or {'preview': False, 'expect': None, 'json': False}
        self.command, self.stdout, self.err = command, out, err
        self.preview, self.expect, self.json = flags['preview'], flags['expect'], flags['json']
        self.out = io.StringIO() if self.json else out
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
        """A step of the apply: done, failed or skipped. message: the sentence for a failed one."""
        self.steps.append({'step': name, 'status': status, 'message': message})

    def check(self, sha):
        """Changed when --expect was given and the hash of the change is another."""
        if self.expect is not None and sha != self.expect:
            raise Changed(f'the change is not the one that was previewed: its SHA-256 is {sha}, and --expect gave {self.expect}. '
                          'Something it depends on changed since the preview. Nothing was written. Preview it again.')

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
        if self.json:
            lines = [jd.plain(line, 400) for line in self.out.getvalue().split('\n')]
            while lines and not lines[-1]: lines.pop()
            jd.write(self.stdout, jd.document(self.command, {'result': jd.ok(exit_status=status, steps=self.steps, output=lines, **keys)}))
        return status
