# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""prompt: a system prompt built from a shipped template and a file the owner edits.

The template is code. It holds the task and the rules that must reach every install, with
{placeholders}. The owner's file holds what is theirs (a name, a voice, context) and survives
package updates. Its format:

    # a comment
    Name: Alex              a one-line value; these come before the first block

    Voice:                  a block: one capitalized word and a colon, alone on a line;
    - Direct, concise.      it runs to the next block or the end of the file

In the template, {name} is the value of Name and {voice} the text of the Voice block (keys in
lower case). A placeholder with nothing behind it becomes empty text.
A missing owner file is an error unless the caller names the shipped default to fall back to.
"""
import os, re, sys

def read(path):
    """{key: text} from the owner's file."""
    out, block = {}, None
    lines = open(path).read().splitlines()
    for l in lines:
        if l.startswith('#'): continue
        m = re.fullmatch(r'([A-Z][A-Za-z]*):', l.strip())
        if m: block = m.group(1).lower(); out[block] = []; continue
        if block is None:
            m = re.fullmatch(r'([A-Z][A-Za-z]*):\s*(\S.*)', l)
            if m: out[m.group(1).lower()] = m.group(2).strip()
            continue
        out[block].append(l)
    return {k: v if isinstance(v, str) else '\n'.join(v).strip('\n') for k, v in out.items()}

def build(template, owner, default=None):
    """The template's text with each {key} replaced from the owner's file. If that file does not
    exist, `default` (the shipped default of it) is used and stderr says so. An empty value also
    takes the one space after its placeholder, so no line starts with a stray space."""
    if default and not os.path.exists(owner):
        print(f'prompt: {owner} not found; using the default {default}', file=sys.stderr); owner = default
    vals = read(owner)
    def sub(m):
        v = vals.get(m.group(1), '')
        return v + m.group(2) if v else ''
    return re.sub(r'\{([a-z]+)\}( ?)', sub, open(template).read())

def write(template, owner, out, default=None):
    """build(), written to `out` (directories created); returns `out` for --system-prompt-file."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w') as f: f.write(build(template, owner, default))
    return out
