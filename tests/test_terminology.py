# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The terminology test. It keeps coined phrases out of the repository.

What it is for
    CLAUDE.md, rule 9, requires the standard technical term: directory, secret, systemd
    credential, restart, retry, parse, forward, OOM kill, egress proxy. Earlier text in this
    repository replaced those terms with everyday words and invented phrases ("folder", "private
    item", "memory stop", "sent on", "the way out"). That text is being corrected one directory at
    a time. Until the correction is finished, new text copies the old text. This test stops that:
    it fails when any tracked file gains a match of a phrase in RULES.

How it works
    RULES below lists each coined phrase, as a regular expression, with the standard term to use.
    tests/terminology_baseline.txt records, for each rule and file, how many matches the file had
    when the line was written. The test counts the matches in every tracked file and compares.

    - More matches than the baseline allows: the test fails and prints the path, the line, the
      phrase and the standard term. A file with no line in the baseline is allowed none.
      Correct the text. Never raise a count: no command does it, and editing the baseline by hand
      to add or raise a line defeats the test.
    - Fewer matches than the baseline says: the test fails and says the baseline is out of date.
      Run `python3 tests/test_terminology.py --lower`. It lowers counts and removes lines that
      reached zero, and does nothing else. Commit the baseline with the correction.

    A count can only go down. When every count is zero the baseline has no lines, and the test
    is then a plain rule: no coined phrase anywhere.

What is scanned
    Every file `git ls-files` names, and every file that is untracked and not ignored, except
    this file, the baseline, images and licence texts.
    - Python (a .py file, or a script whose first line names python): comments, docstrings and
      string literals. Identifiers are not scanned, so a function named folder() is not a match.
      Renaming an identifier changes an interface and is decided separately.
    - Markdown: the text outside fenced code blocks and inline code.
    - Every other file (man pages, shell scripts, unit files, Debian packaging): the whole text.
    A phrase that continues on the next line is matched.

What it does not catch
    - A coined phrase with no rule. Add the rule, and a case for it in class Scanner, in the commit
      that corrects the first use.
    - Words that are standard in one context and coined in another ("kept", "mark", "limit",
      "answer", "shown"). Those are for review.
    - One match removed and another added in the same file: the count is unchanged.
    - Commit messages, GitHub issues, and text a program builds at run time from parts.

The test reads files and runs `git ls-files`. It writes nothing unless run with --lower, and
nothing in it leaves the machine. In a copy of the source that is not a git checkout, the two
tests of the repository are skipped."""
import io, os, re, subprocess, sys, tokenize, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = 'tests/terminology_baseline.txt'
NOT_SCANNED = ('tests/test_terminology.py', BASELINE, 'LICENSE', 'NOTICE', 'packaging/debian/copyright')
NOT_SCANNED_ENDINGS = ('.svg', '.png', '.jpg', '.gif', '.ico')

# (rule id, the coined phrase as a regular expression, the standard term to use).
# Matching ignores case, and any whitespace between two words matches, a line break included.
# A pattern is narrow on purpose where the same words are standard English in another use:
# "sent on TCP port 4318" and "the plugin does not read them" are not matches.
RULES = (
    ('private-item',     r'\bprivate items?\b',                                   'secret, or systemd credential when systemd delivers it to the unit'),
    ('folder',           r'\bfolders?\b',                                         'directory'),
    ('way-out',          r'\b(?:the|a) way out\b',                                'egress proxy, or egress'),
    ('name-server-file', r'\bname server files?\b',                               'resolver configuration, /etc/resolv.conf'),
    ('memory-stop',      r'\bmemory stops?\b',                                    'OOM kill'),
    ('stays-up',         r'\b(?:stay|stays|stayed|staying) up\b',                 'daemon'),
    ('long-running',     r'(?<!--)\blong[- ]running\b',                                  'daemon, for an agent whose unit is started once and keeps running'),
    ('sent-on',          r'\b(?:send|sends|sent|sending) (?:\w+ ){0,3}on to\b'
                         r'|\b(?:send|sends|sent|sending) on(?=\s*[.,;:)]|\s+(?:and|or|unchanged)\b)', 'forwarded, or exported'),
    ('does-not-read',    r'\b(?:does|do|did) not read(?=\s*[.,;:)\'"]|\s+(?:as|and|or|is|lets|grants)\b)', 'cannot be parsed, or invalid'),
    ('again',            r'\b(?:start|starts|started|starting) (?:\w+ )?again\b'
                         r'|\b(?:tries|tried|asks|asked) (?:\w+ )?again\b',       'restarted, or retried'),
    ('fixed-word',       r'\bfixed words?\b',                                     'enumerated value, or error code'),
    ('stand-in',         r'\bstand-ins?\b',                                       'mock, or stub'),
    ('request-head',     r'\brequest head\b|\bhead of (?:a|the|its) request\b',   'request line and headers'),
    ('link-in-the-way',  r'\blink in the way\b',                                  'symbolic link in the path'),
    ('taken-away',       r'\b(?:take|takes|took|taken|taking) away\b',            'revoked, or removed'),
)
COMPILED = tuple((rule, re.compile(pattern.replace(' ', r'\s+'), re.I), term) for rule, pattern, term in RULES)
TERMS = {rule: term for rule, _, term in RULES}

# The header of the baseline file. --lower writes it, so it is kept here and not edited there.
HEADER = """\
# The baseline of tests/test_terminology.py. Read the docstring of that file first.
#
# Each line: a rule, a count, a path. The path had that many matches of the rule's coined phrase
# when the line was written. The test fails when the path has more, and when it has fewer.
#
# A count only goes down. To correct text: edit the file, run
#     python3 tests/test_terminology.py --lower
# and commit this file with the correction. Never add a line or raise a count: a new match is
# corrected in the text, not recorded here.
"""
RECORDS = ('docs/trials/', 'docs/releases/', 'packaging/debian/changelog')
RECORDS_HEADER = """\
# Records. A trial record states what was run and observed on a date. Release notes and the
# changelog state what a released version shipped. Observed results and quoted program output in
# a record are never changed (CLAUDE.md, rule 10), so a match inside quoted output stays. The
# prose of a trial record, and the entry for an unreleased version, are corrected like other text.
"""
TEXT_HEADER = """\
# Text to correct: documentation, man pages, comments, docstrings and the strings programs print.
# These lines are removed as each directory is corrected.
"""

def of_python(text):
    """The comments and string literals of Python source, at their own positions; every other
    character is a space, so line numbers are those of the file. None when it does not tokenize."""
    lines = text.splitlines(keepends=True)
    at = [0]
    for line in lines: at.append(at[-1] + len(line))
    out = [c if c == '\n' else ' ' for c in text]
    kept = {'COMMENT', 'STRING', 'FSTRING_MIDDLE', 'TSTRING_MIDDLE'}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tokenize.tok_name[tok.type] not in kept: continue
            a, b = at[tok.start[0] - 1] + tok.start[1], at[tok.end[0] - 1] + tok.end[1]
            out[a:b] = text[a:b]
            if tok.type == tokenize.COMMENT: out[a] = ' '          # the '#', so a phrase continues on the next comment line
    except (tokenize.TokenError, SyntaxError, IndentationError, IndexError): return None
    return ''.join(out)

def of_markdown(text):
    """Markdown without its fenced code blocks and inline code: those characters are spaces."""
    out, fenced = [], False
    for line in text.splitlines(keepends=True):
        end = '\n' if line.endswith('\n') else ''
        if line.lstrip().startswith(('```', '~~~')):
            fenced = not fenced; out.append(' ' * (len(line) - len(end)) + end)
        elif fenced: out.append(' ' * (len(line) - len(end)) + end)
        else: out.append(re.sub(r'`[^`\n]*`', lambda m: ' ' * len(m.group()), line))
    return ''.join(out)

def prose(path, text):
    """The part of a file that is scanned, with every other character a space."""
    first = text.split('\n', 1)[0]
    if path.endswith('.py') or (first.startswith('#!') and 'python' in first):
        got = of_python(text)
        return text if got is None else got
    if path.endswith('.md'): return of_markdown(text)
    return text

def matches(path, text):
    """Every match of a rule in a file -> [(line number, rule, the matched phrase)], in file order."""
    body, out = prose(path, text), []
    for rule, pattern, _ in COMPILED:
        for m in pattern.finditer(body):
            out.append((body.count('\n', 0, m.start()) + 1, rule, ' '.join(m.group().split())))
    return sorted(out)

def tracked():
    """The files that are scanned -> [path], or None when this is not a git checkout: the tracked
    files, and the files that are untracked and not ignored. A new file is then scanned by the
    run before the commit that adds it, and not first by the run after."""
    try: got = subprocess.run(['git', '-C', REPO, 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError): return None
    if got.returncode != 0: return None
    paths = [p for p in set(got.stdout.decode('utf-8', 'surrogateescape').split('\0')) if p and os.path.isfile(os.path.join(REPO, p))]
    return sorted(p for p in paths if p not in NOT_SCANNED and not p.endswith(NOT_SCANNED_ENDINGS))

def scan():
    """Every match in the repository -> {(rule, path): [(line number, phrase)]}, or None."""
    paths = tracked()
    if paths is None: return None
    found = {}
    for path in paths:
        try:
            with open(os.path.join(REPO, path), encoding='utf-8') as f: text = f.read()
        except (OSError, UnicodeDecodeError): continue             # a deleted file not yet committed, or not text
        for line, rule, phrase in matches(path, text): found.setdefault((rule, path), []).append((line, phrase))
    return found

def parse(text):
    """The baseline file's text -> {(rule, path): count}. A line that is not `rule count path` raises ValueError."""
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'): continue
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[0] not in TERMS or not parts[1].isdigit() or int(parts[1]) < 1 or (parts[0], parts[2]) in out:
            raise ValueError(f'{BASELINE}:{n}: not "rule count path", an unknown rule, a count below 1, or a line given twice')
        out[(parts[0], parts[2])] = int(parts[1])
    return out

def written(counts):
    """{(rule, path): count} -> the baseline file's text: the records last, each part sorted by path."""
    def part(keys): return ''.join(f'{rule:<17}{counts[(rule, path)]:>4}  {path}\n' for path, rule in sorted((p, r) for r, p in keys))
    records = [k for k in counts if k[1].startswith(RECORDS)]
    text = [k for k in counts if not k[1].startswith(RECORDS)]
    return HEADER + ('\n' + TEXT_HEADER + part(text) if text else '') + ('\n' + RECORDS_HEADER + part(records) if records else '')

def compare(found, baseline):
    """-> (added, lowered). added: a line of text for each match beyond what the baseline allows.
    lowered: a line of text for each baseline line whose file now has fewer matches."""
    added, lowered = [], []
    for (rule, path), hits in sorted(found.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        allowed = baseline.get((rule, path), 0)
        if len(hits) > allowed:
            added.append(f'{path}: {len(hits)} of rule {rule}, the baseline allows {allowed}. Use: {TERMS[rule]}')
            added += [f'    {path}:{line}: "{phrase}"' for line, phrase in hits]
    for (rule, path), allowed in sorted(baseline.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        now = len(found.get((rule, path), ()))
        if now < allowed: lowered.append(f'{path}: {now} of rule {rule}, the baseline says {allowed}')
    return added, lowered

def read_baseline():
    with open(os.path.join(REPO, BASELINE), encoding='utf-8') as f: return parse(f.read())

class Scanner(unittest.TestCase):
    """The scanner itself, on text given here. No file of the repository is read."""
    def rules(self, path, text): return [(line, rule) for line, rule, _ in matches(path, text)]

    def test_every_rule_matches_its_coined_phrase(self):
        for rule, text in (('private-item', 'kept as a private item of the unit'), ('folder', 'the agent\'s own Folders'),
                           ('way-out', 'gives it a way out through the proxy'), ('name-server-file', 'the name server file'),
                           ('memory-stop', 'a memory stop ended the run'), ('stays-up', 'an agent that stays up'),
                           ('long-running', 'a long-running agent'), ('long-running', 'the agent is long running'),
                           ('sent-on', 'spans are sent on to a backend'), ('sent-on', 'sends telemetry on to a backend'),
                           ('sent-on', 'nothing is sent on.'), ('does-not-read', 'a file that does not read lets nothing through'),
                           ('does-not-read', 'the request does not read.'), ('again', 'the unit is started again'),
                           ('again', 'a busy backend is asked again'), ('again', 'starts it again'), ('fixed-word', 'answers with a fixed word'),
                           ('stand-in', 'outside services are stand-ins'), ('request-head', 'the head of a request'),
                           ('link-in-the-way', 'a link in the way'), ('taken-away', 'a token that was taken away')):
            self.assertEqual([r for _, r in self.rules('doc.txt', text)], [rule], text)

    def test_the_same_words_in_a_standard_use_are_not_matches(self):
        for text in ('a span sent on TCP port 4318', 'the plugin does not read them', 'it does not read the environment',
                     'Try again later.', 'the directory of the agent', 'a secret of the unit', 'the egress proxy', 'restarted and retried'):
            self.assertEqual(self.rules('doc.txt', text), [], text)

    def test_a_phrase_that_continues_on_the_next_line_is_matched_at_its_first_line(self):
        self.assertEqual(self.rules('doc.txt', 'one\nkept as a private\nitem of the unit\n'), [(2, 'private-item')])
        self.assertEqual(self.rules('x.py', 'x = 1\n# kept as a private\n# item of the unit\n'), [(2, 'private-item')])

    def test_python_comments_docstrings_and_strings_are_scanned_and_identifiers_are_not(self):
        source = ('def folder(): return 1\n'                           # line 1: an identifier
                  'folders = [folder()]\n'                             # line 2: identifiers
                  '# the folder of the agent\n'                        # line 3: a comment
                  'def f():\n    """Reads a folder."""\n'              # line 5: a docstring
                  '    name = "x"\n'
                  '    return f"no such folder: {folder()} {name}"\n') # line 7: an f-string, once: its text, not its expression
        self.assertEqual(self.rules('x.py', source), [(3, 'folder'), (5, 'folder'), (7, 'folder')])
        self.assertEqual(self.rules('bin/tool', '#!/usr/bin/python3\nfolder = 1  # a folder\n'), [(2, 'folder')])

    def test_markdown_code_is_not_scanned(self):
        text = 'A folder.\n\n```\nmkdir folder\n```\n\nRun `ls folder` in the folder.\n'
        self.assertEqual(self.rules('doc.md', text), [(1, 'folder'), (7, 'folder')])

    def test_more_matches_than_the_baseline_allows_fail_and_a_new_file_is_allowed_none(self):
        found = {('folder', 'a.md'): [(3, 'folder'), (9, 'folders')], ('folder', 'new.md'): [(1, 'folder')], ('stand-in', 'a.md'): [(4, 'stand-in')]}
        added, lowered = compare(found, {('folder', 'a.md'): 1, ('stand-in', 'a.md'): 1})
        self.assertEqual(lowered, [])
        self.assertEqual(added, ['a.md: 2 of rule folder, the baseline allows 1. Use: directory', '    a.md:3: "folder"', '    a.md:9: "folders"',
                                 'new.md: 1 of rule folder, the baseline allows 0. Use: directory', '    new.md:1: "folder"'])

    def test_fewer_matches_than_the_baseline_says_fail_until_the_baseline_is_lowered(self):
        added, lowered = compare({('folder', 'a.md'): [(3, 'folder')]}, {('folder', 'a.md'): 2, ('folder', 'gone.md'): 1})
        self.assertEqual(added, [])
        self.assertEqual(lowered, ['a.md: 1 of rule folder, the baseline says 2', 'gone.md: 0 of rule folder, the baseline says 1'])

    def test_the_baseline_file_is_written_and_parsed_the_same(self):
        counts = {('folder', 'docs/a.md'): 2, ('stand-in', 'tests/t.py'): 11, ('folder', 'docs/trials/b.md'): 1}
        self.assertEqual(parse(written(counts)), counts)
        self.assertEqual(parse(written({})), {})
        for bad in ('folder docs/a.md', 'no-such-rule 1 a.md', 'folder 0 a.md', 'folder 1 a.md\nfolder 2 a.md'):
            with self.assertRaises(ValueError, msg=bad): parse(bad)

BANNED_HEADINGS = ('Decided', 'Open', 'Tested', 'Design', 'Not proven', 'The problem', 'The design in short',
                   'Decisions still to make', 'Build order', 'What it does not prevent', 'What it does not do')
ISSUES = 'https://github.com/dendrobates/nobby-agents-harness/issues/'
_PROTECTED = re.compile(r'(\[[^\]\n]*\]\([^)\n]*\)|`[^`\n]*`|https?://\S+)')
_BARE_ISSUE = re.compile(r'(?<![\w/&\[])#(\d{1,3})\b')

def structure(path, text):
    """CLAUDE.md, rule 9, the two points a program can check in a Markdown document: a heading
    that does not name its content, and a GitHub issue written as a bare number. -> [(line, what)]"""
    out, fence = [], False
    for number, line in enumerate(text.split('\n'), 1):
        if line.strip().startswith('```'): fence = not fence; continue
        if fence or line.startswith('    '): continue
        m = re.match(r'#+\s+(.*?)\s*$', line)
        if m and m.group(1) in BANNED_HEADINGS: out.append((number, f'heading "{m.group(1)}" does not name its content'))
        for part in _PROTECTED.split(line)[0::2]:
            for i in _BARE_ISSUE.findall(part): out.append((number, f'issue #{i} is not a link: [#{i}]({ISSUES}{i})'))
    return out

class Structure(unittest.TestCase):
    """Headings and issue links in README.md and docs/, except released release notes."""
    def test_a_banned_heading_and_a_bare_issue_number_are_found(self):
        self.assertEqual([n for n, _ in structure('a.md', '## Decided\n\nSee #13 and [#14](x).\n\n    #15 in code\n\n`#16`\n')], [1, 3])
        self.assertEqual(structure('a.md', '## Design decisions\n\n[#13](x)\n'), [])

    def test_the_documents_have_no_banned_heading_and_no_bare_issue_number(self):
        import glob
        paths = ['README.md'] + sorted(glob.glob(os.path.join(REPO, 'docs', '**', '*.md'), recursive=True))
        found = []
        for p in paths:
            p = p if os.path.isabs(p) else os.path.join(REPO, p)
            rel = os.path.relpath(p, REPO)
            if rel.startswith('docs/releases/') and rel != 'docs/releases/0.8.3.md': continue
            with open(p, encoding='utf-8') as f: found += [f'{rel}:{n}: {what}' for n, what in structure(rel, f.read())]
        if found: self.fail('\n\nCLAUDE.md, rule 9. Correct the text.\n\n' + '\n'.join(found))

class Repository(unittest.TestCase):
    """The repository against tests/terminology_baseline.txt."""
    def setUp(self):
        self.found = scan()
        if self.found is None: self.skipTest('not a git checkout: the tracked files are not known')

    def test_a_file_that_is_not_yet_tracked_is_scanned_and_one_that_is_deleted_is_not(self):
        if tracked() is None: self.skipTest('not a git checkout')
        path = f'tests/not-tracked-{os.getpid()}.md'
        with open(os.path.join(REPO, path), 'w') as f: f.write('A new document.\n')
        try: self.assertIn(path, tracked())
        finally: os.unlink(os.path.join(REPO, path))
        self.assertNotIn(path, tracked())

    def test_no_file_has_more_matches_of_a_coined_phrase_than_the_baseline_allows(self):
        added, _ = compare(self.found, read_baseline())
        if added: self.fail('\n\nA coined phrase was added. CLAUDE.md, rule 9: use the standard technical term.\n'
                            'Correct the text. Do not edit the baseline.\n\n' + '\n'.join(added))

    def test_the_baseline_is_not_out_of_date(self):
        _, lowered = compare(self.found, read_baseline())
        if lowered: self.fail('\n\nText was corrected and the baseline still has the old counts.\n'
                              'Run: python3 tests/test_terminology.py --lower   and commit the baseline.\n\n' + '\n'.join(lowered))

def lower():
    """--lower: lower each count to what the file has now, and remove a line that reached zero.
    It refuses when any file has more matches than its line allows, and never adds or raises a line."""
    found = scan()
    if found is None: print('test_terminology: not a git checkout', file=sys.stderr); return 2
    baseline = read_baseline()
    added, lowered = compare(found, baseline)
    if added:
        print('test_terminology: not lowered. A coined phrase was added; correct the text first.\n' + '\n'.join(added), file=sys.stderr); return 1
    now = {k: min(n, len(found.get(k, ()))) for k, n in baseline.items()}
    with open(os.path.join(REPO, BASELINE), 'w', encoding='utf-8') as f: f.write(written({k: n for k, n in now.items() if n}))
    print(f'test_terminology: {len(lowered)} lines lowered, {sum(now.values())} matches left in {sum(1 for n in now.values() if n)} lines')
    return 0

if __name__ == '__main__':
    if sys.argv[1:] == ['--lower']: sys.exit(lower())
    unittest.main()
