"""Phaethon Code's hands: what the brain can do in its copy of the project.

    list_files   the project's files, as a tree
    read_file    a file, with line numbers (a part of it, for long files)
    search       where a pattern appears (a regular expression), across the project
    write_file   make a file, or replace one completely
    edit_file    change one exact piece of a file (it has to appear exactly once)
    run          a shell command, in the box (see sandbox.py)
    run_tests    the project's tests (when you gave a test command)

and, if Phaethon is in the folder next to this one, Hyperion's other models (Kepler's exact calculator,
Orion's delivery planner, Hermes's heating pilot), through Phaethon's own tools.

Every path has to stay inside the copy: '../' and links out of it are refused.
"""
import fnmatch
import os
import re
import sys

from . import workspace
from .sandbox import clip

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOST = 16000                    # characters of a tool's answer the brain sees
READ_LINES = 400


def _fn(name, about, props, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': about, 'parameters': {
        'type': 'object', 'properties': props, 'required': list(required)}}}


S = {'type': 'string'}
I = {'type': 'integer'}
SPECS = [
    _fn('list_files', 'The project\'s files and folders as a tree (not .git, caches, node_modules or virtualenvs).',
        {'path': dict(S, description='a folder in the project (default: all of it)'),
         'depth': dict(I, description='how many folders deep (default 3)')}),
    _fn('read_file', 'A file, with line numbers. Long files come %d lines at a time: use start to read on.' % READ_LINES,
        {'path': S, 'start': dict(I, description='the first line to show (default 1)'),
         'lines': dict(I, description='how many lines (default %d)' % READ_LINES)}, ['path']),
    _fn('search', 'Every line that matches a regular expression (Python syntax), across the project\'s text files.',
        {'pattern': S, 'path': dict(S, description='a folder or file to look in (default: everywhere)'),
         'files': dict(S, description='only files whose names match this, like *.py (optional)')}, ['pattern']),
    _fn('write_file', 'Make a file, or replace a whole file, with this content. For a small change to an existing file '
        'use edit_file instead.', {'path': S, 'content': S}, ['path', 'content']),
    _fn('edit_file', 'Change a file: `old` must appear in it exactly once, exactly as written (spaces and all); it is '
        'replaced by `new`. Include enough lines around the change to make `old` appear only once.',
        {'path': S, 'old': S, 'new': S}, ['path', 'old', 'new']),
    _fn('run', 'Run a shell command in the project\'s folder, in a box. You get its output and exit code. Use it to '
        'run code, try things, and look around (ls, git diff...). Nothing runs in the background after it ends.',
        {'command': S, 'timeout': dict(I, description='seconds before it is stopped (default 120, at most 900)')},
        ['command']),
]
TESTS = _fn('run_tests', 'Run the project\'s tests (the command the user gave). You get the exit code (0 means they '
            'passed) and the end of the output.', {})


def _beside(*names):
    for n in names:
        p = os.path.join(os.path.dirname(HERE), n)
        if os.path.isdir(os.path.join(p, 'phaethon')):
            return p
    return None


def family(root):
    """Phaethon's tools (Kepler, Orion, Hermes), if Phaethon is next to this folder. None if it isn't."""
    p = _beside('Phaethon', 'phaethon')
    if not p:
        return None
    if p not in sys.path:
        sys.path.insert(0, p)
    try:
        from phaethon.tools import Tools
    except Exception:
        return None
    return Tools(root)


class Workbench:
    def __init__(self, root, sandbox, home=None, test=None, test_timeout=900, use_family=True):
        self.root = os.path.realpath(root)
        self.sandbox, self.home, self.test, self.test_timeout = sandbox, home or self.root, test, test_timeout
        self.family = family(self.root) if use_family else None
        self.ran = []          # [(command, exit code, seconds)]

    def specs(self):
        out = list(SPECS)
        if self.test:
            out.append(TESTS)
        if self.family:
            out += self.family.specs()
        return out

    # ── paths ───────────────────────────────────────────────────────────────────────────────────────────
    def path(self, p, want=None):
        p = str(p or '.').strip()
        if p.startswith(self.root + os.sep) or p == self.root:
            full = p
        else:
            full = os.path.join(self.root, p.lstrip('/') if p.startswith('/') else p)
        real = os.path.realpath(full)
        if real != self.root and not real.startswith(self.root + os.sep):
            raise ValueError('%s is outside the project' % p)
        rel = os.path.relpath(real, self.root).replace(os.sep, '/')
        if rel.split('/')[0] in workspace.SKIP_DIRS:
            raise ValueError('%s is inside .git: leave that alone' % p)
        if want == 'file' and not os.path.isfile(real):
            raise ValueError('there is no file %s' % p if not os.path.isdir(real) else '%s is a folder' % p)
        return real, ('.' if rel == '.' else rel)

    # ── the tools ───────────────────────────────────────────────────────────────────────────────────────
    def run(self, name, args):
        """The tool's answer, as text: errors are answers too (the brain reads them and tries again)."""
        try:
            if not isinstance(args, dict) or '_unreadable' in (args or {}):
                raise ValueError('I couldn\'t read the arguments (they must be JSON): %s' % str(args)[:200])
            f = getattr(self, 't_' + name, None)
            if f is None:
                if self.family and any(s['function']['name'] == name for s in self.family.specs()):
                    return clip(self.family.run(name, args), MOST)
                return 'error: there is no tool called %s' % name
            return clip(f(**args), MOST)
        except TypeError as e:
            return 'error: %s' % str(e).replace('t_', '', 1)
        except (ValueError, OSError, re.error) as e:
            return 'error: %s' % e

    def t_list_files(self, path='.', depth=3):
        full, rel = self.path(path)
        if not os.path.isdir(full):
            raise ValueError('%s is not a folder' % path)
        depth = max(1, min(int(depth), 8))
        out, every = [], workspace.files(full)
        for f in every:
            parts = f.split('/')
            if len(parts) > depth:
                key = '/'.join(parts[:depth]) + '/...'
                if out and out[-1] == key:
                    continue
                out.append(key)
            else:
                out.append(f)
            if len(out) >= 600:
                out.append('... (more)')
                break
        head = '%s (%d files)' % ('the project' if rel == '.' else rel, len(every))
        return head + '\n' + '\n'.join(out) if out else head + ': empty'

    def t_read_file(self, path, start=1, lines=READ_LINES):
        full, rel = self.path(path, 'file')
        with open(full, 'rb') as f:
            data = f.read(4 * 1024 * 1024)
        if b'\0' in data[:8192]:
            return '%s is a binary file (%d bytes)' % (rel, os.path.getsize(full))
        text = data.decode('utf-8', 'replace').splitlines()
        start, lines = max(1, int(start)), max(1, min(int(lines), 2000))
        part = text[start - 1:start - 1 + lines]
        out = ['%s: lines %d-%d of %d' % (rel, start, start + len(part) - 1, len(text))] if len(text) > len(part) \
            else ['%s (%d lines)' % (rel, len(text))]
        out += ['%5d  %s' % (start + i, ln[:2000]) for i, ln in enumerate(part)]
        return '\n'.join(out)

    def t_search(self, pattern, path='.', files=None):
        rx = re.compile(pattern)
        full, rel = self.path(path)
        if os.path.isfile(full):
            todo = [rel]
        else:
            todo = [os.path.normpath(os.path.join(rel, f)).replace(os.sep, '/') for f in workspace.files(full)]
        hits = []
        for f in todo:
            if files and not fnmatch.fnmatch(os.path.basename(f), files):
                continue
            p = os.path.join(self.root, f)
            try:
                if os.path.islink(p) or os.path.getsize(p) > 2 * 1024 * 1024:
                    continue
                with open(p, 'rb') as fh:
                    data = fh.read()
            except OSError:
                continue
            if b'\0' in data[:8192]:
                continue
            for i, ln in enumerate(data.decode('utf-8', 'replace').splitlines(), 1):
                if rx.search(ln):
                    hits.append('%s:%d: %s' % (f, i, ln.strip()[:200]))
                    if len(hits) >= 100:
                        return '\n'.join(hits) + '\n... (stopped at 100 matches: make the pattern narrower)'
        return '\n'.join(hits) if hits else 'nothing matches %r' % pattern

    def t_write_file(self, path, content):
        full, rel = self.path(path)
        if os.path.isdir(full):
            raise ValueError('%s is a folder' % path)
        new = not os.path.exists(full)
        made = self._mkdirs(os.path.dirname(full))
        content = str(content)
        if content and not content.endswith('\n'):
            content += '\n'                         # files end with a new line
        with open(full, 'w', encoding='utf-8', newline='') as f:
            f.write(content)
        for d in made:
            self.sandbox.give(d)
        self.sandbox.give(full)
        return '%s %s (%d lines)' % ('made' if new else 'replaced', rel, content.count('\n'))

    def _mkdirs(self, d):
        made = []
        while d != self.root and not os.path.isdir(d):
            made.append(d)
            d = os.path.dirname(d)
        for x in reversed(made):
            os.mkdir(x)
        return made

    def t_edit_file(self, path, old, new):
        full, rel = self.path(path, 'file')
        with open(full, encoding='utf-8', errors='surrogateescape', newline='') as f:
            text = f.read()
        old, new = str(old), str(new)
        if not old:
            raise ValueError('old is empty: say what to replace (or use write_file for a whole new file)')
        n = text.count(old)
        if n == 0 and '\r\n' in text and old.replace('\r\n', '\n').replace('\n', '\r\n') in text:
            old, new = old.replace('\r\n', '\n').replace('\n', '\r\n'), new.replace('\r\n', '\n').replace('\n', '\r\n')
            n = text.count(old)
        if n == 0:
            near = self._near(text, old)
            raise ValueError('that text isn\'t in %s, exactly as written.%s Read the file again and copy it exactly.'
                             % (rel, (' The closest part is around line %d.' % near) if near else ''))
        if n > 1:
            raise ValueError('that text is in %s %d times: include more of the lines around it so it\'s only once'
                             % (rel, n))
        at = text.index(old)
        text = text[:at] + new + text[at + len(old):]
        with open(full, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
            f.write(text)
        self.sandbox.give(full)
        line = text[:at].count('\n') + 1
        return 'edited %s at line %d: %d lines became %d' % (rel, line, old.count('\n') + 1, new.count('\n') + 1)

    @staticmethod
    def _near(text, old):
        first = old.strip().splitlines()[0].strip() if old.strip() else ''
        if not first:
            return None
        for i, ln in enumerate(text.splitlines(), 1):
            if first in ln:
                return i
        return None

    def t_run(self, command, timeout=120):
        timeout = max(1, min(int(timeout), 900))
        code, out, secs = self.sandbox.run(str(command), self.root, self.home, timeout)
        self.ran.append((str(command), code, secs))
        return 'exit code %d (%.1f s)\n%s' % (code, secs, out)

    def t_run_tests(self):
        if not self.test:
            raise ValueError('no test command was given: use run instead')
        code, out, secs = self.sandbox.run(self.test, self.root, self.home, self.test_timeout)
        self.ran.append((self.test, code, secs))
        verdict = 'passed' if code == 0 else 'did not pass'
        return 'the tests %s: exit code %d (%.1f s)\n%s' % (verdict, code, secs, clip(out, 8000))
