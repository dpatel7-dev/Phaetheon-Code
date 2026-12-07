"""Phaethon Code never works in your project itself: every attempt gets its own copy, and what it changed comes
back as a patch you can read, and accept or not.

    copy(project, to)            a copy of the project (all but .git)
    snapshot(project)            {file: fingerprint}, to notice later if you changed a file yourself meanwhile
    changes(project, copy)       what the copy changed: Changes (files, lines added and removed, the patch)
    put_back_tests(...)          the project's own test files, put back as they were (so a change can't pass
                                 the tests by changing them)
    apply(changes, project, snapshot)   write the changes into the project, file by file, never over a file
                                 that has changed since the attempt started
"""
import difflib
import fnmatch
import hashlib
import os
import shutil

SKIP_DIRS = {'.git', '.hg', '.svn'}
QUIET_DIRS = {'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox', '.nox', 'node_modules',
              '.venv', 'venv', '.gradle', '.next', '.cache', '.ipynb_checkpoints'}
QUIET_FILES = ('*.pyc', '*.pyo', '.DS_Store', '.coverage', '.coverage.*', '*.egg-info')
TESTS = ('tests/*', 'test/*', '*/tests/*', '*/test/*', 'test_*.py', '*/test_*.py', '*_test.py', '*_test.go',
         '*.test.*', '*.spec.*', 'spec/*', '*/spec/*', '__tests__/*', '*/__tests__/*', 'conftest.py', '*/conftest.py')
TOO_BIG = 2 * 1024 ** 3


def _quiet(rel, isdir=False):
    parts = rel.replace(os.sep, '/').split('/')
    if any(p in QUIET_DIRS or p in SKIP_DIRS or p.endswith('.egg-info') for p in (parts if isdir else parts[:-1])):
        return True
    return not isdir and any(fnmatch.fnmatch(parts[-1], q) for q in QUIET_FILES)


def files(root):
    """Every file under root that a change can be about (not .git, caches, node_modules or virtualenvs)."""
    out = []
    for d, dirs, names in os.walk(root):
        rel_d = os.path.relpath(d, root)
        keep = []
        for x in sorted(dirs):
            rel = os.path.normpath(os.path.join(rel_d, x)).replace(os.sep, '/')
            if _quiet(rel, True):
                continue
            if os.path.islink(os.path.join(d, x)):
                out.append(rel)                     # a link to a folder is one thing, not a folder to go into
            else:
                keep.append(x)
        dirs[:] = keep
        for n in sorted(names):
            rel = os.path.normpath(os.path.join(rel_d, n)).replace(os.sep, '/')
            if not _quiet(rel):
                out.append(rel)
    return sorted(out)


def size(root):
    total = 0
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in names:
            try:
                total += os.lstat(os.path.join(d, n)).st_size
            except OSError:
                pass
    return total


def copy(project, to, leave_out=()):
    """A copy of project at `to` (all but .git and anything in leave_out, such as Phaethon Code's own runs)."""
    project = os.path.realpath(project)
    leave_out = {os.path.realpath(x) for x in leave_out}

    def ignore(d, names):
        out = [n for n in names if n in SKIP_DIRS]
        out += [n for n in names if os.path.realpath(os.path.join(d, n)) in leave_out]
        return out

    shutil.copytree(project, to, symlinks=True, ignore=ignore)
    return to


def fingerprint(path):
    if os.path.islink(path):
        return 'link:' + os.readlink(path)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def snapshot(project):
    return {rel: fingerprint(os.path.join(project, rel)) for rel in files(project)}


def _read(path):
    if os.path.islink(path):
        return ('link -> ' + os.readlink(path) + '\n').encode()
    with open(path, 'rb') as f:
        return f.read()


def _text(b):
    if b'\0' in b[:8192]:
        return None
    try:
        return b.decode('utf-8')
    except UnicodeDecodeError:
        return None


class Changes:
    def __init__(self):
        self.files = []        # [(file, 'added' | 'changed' | 'deleted')]
        self.added = 0         # lines
        self.removed = 0
        self.patch = ''

    @property
    def lines(self):
        return self.added + self.removed

    def short(self):
        if not self.files:
            return 'no changes'
        return '%d file%s, +%d -%d' % (len(self.files), '' if len(self.files) == 1 else 's', self.added, self.removed)


def changes(project, work):
    out, parts = Changes(), []
    a, b = set(files(project)), set(files(work))
    for rel in sorted(a | b):
        pa, pb = os.path.join(project, rel), os.path.join(work, rel)
        old = _read(pa) if rel in a else None
        new = _read(pb) if rel in b else None
        if old == new:
            continue
        kind = 'added' if old is None else 'deleted' if new is None else 'changed'
        out.files.append((rel, kind))
        to, tn = _text(old or b''), _text(new or b'')
        if to is None or tn is None:
            parts.append('Binary file %s %s\n' % (rel, kind))
            continue
        lines = list(difflib.unified_diff(to.splitlines(True), tn.splitlines(True),
                                          'a/' + rel if old is not None else '/dev/null',
                                          'b/' + rel if new is not None else '/dev/null'))
        for ln in lines:
            if ln.startswith('+') and not ln.startswith('+++'):
                out.added += 1
            elif ln.startswith('-') and not ln.startswith('---'):
                out.removed += 1
        parts.append(''.join(x if x.endswith('\n') else x + '\n\\ No newline at end of file\n' for x in lines))
    out.patch = ''.join(parts)
    return out


def is_test(rel, patterns=TESTS):
    return any(fnmatch.fnmatch(rel, p) for p in patterns)


def put_back_tests(project, work, patterns=TESTS):
    """The project's test files, as they were in the project, back in the copy. Returns the ones the attempt
    had changed or deleted (new test files it wrote stay: they're its own)."""
    touched = []
    if not patterns:
        return touched
    for rel in files(project):
        if not is_test(rel, patterns):
            continue
        src, dst = os.path.join(project, rel), os.path.join(work, rel)
        if os.path.lexists(dst) and _read(src) == _read(dst):
            continue
        touched.append(rel)
        os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
        if os.path.lexists(dst) and (os.path.isdir(dst) and not os.path.islink(dst)):
            shutil.rmtree(dst)
        elif os.path.lexists(dst):
            os.remove(dst)
        shutil.copy2(src, dst, follow_symlinks=False)
    return touched


def apply(ch, project, work, snap):
    """Write the attempt's changes into the project. Returns (files written, files skipped because you'd changed
    them since the attempt began)."""
    done, skipped = [], []
    for rel, kind in ch.files:
        dst, src = os.path.join(project, rel), os.path.join(work, rel)
        now = fingerprint(dst) if os.path.lexists(dst) else None
        if now != snap.get(rel):
            skipped.append(rel)
            continue
        if kind == 'deleted':
            os.remove(dst)
        else:
            os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
            if os.path.lexists(dst):
                os.remove(dst)
            shutil.copy2(src, dst, follow_symlinks=False)
        done.append(rel)
    return done, skipped
