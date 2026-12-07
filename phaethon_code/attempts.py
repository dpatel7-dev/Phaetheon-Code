"""Several attempts at the same task, each in its own copy of the project, all at the same time; then the tests
decide which one you get.

    solve(task, project, brain, attempts=3, test='python3 -m pytest -q')   -> Outcome

1. Before anything changes, the test command runs once on an untouched copy (so you know what was failing).
2. Every attempt gets its own copy and works on its own; the brain works on all of them together.
3. In each copy, the project's own test files are put back as they were (so a change can't pass by changing
   the tests), and the test command runs.
4. The winner: of the attempts that pass, the one that changed the fewest lines. With no test command and more
   than one attempt, the brain reads every attempt's changes and picks one.

Everything is saved in runs/<when>/: each attempt's patch and conversation, report.md, and best.patch.
"""
import os
import re
import threading
import time

from . import agent, workspace
from .tools import Workbench

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Attempt:
    def __init__(self, k, folder, work, home):
        self.k, self.folder, self.work, self.home = k, folder, work, home
        self.result = None
        self.error = None
        self.changes = workspace.Changes()
        self.passed = None
        self.code = None
        self.test_output = ''
        self.tests_touched = []
        self.bench = None

    @property
    def summary(self):
        return self.result.summary if self.result else ''

    def line(self):
        if self.error:
            return 'stopped by an error: %s' % self.error
        if self.passed is True:
            v = 'passed'
        elif self.passed is False:
            v = 'did not pass (exit code %s)' % self.code
        else:
            v = 'not tested'
        extra = '' if not self.result or self.result.done else ', ran out of steps'
        return '%s · %s%s' % (v, self.changes.short(), extra)


class Outcome:
    def __init__(self, run, task, project, snap, attempts, test, before, best, why):
        self.run, self.task, self.project, self.snap = run, task, project, snap
        self.attempts, self.test, self.before, self.best, self.why = attempts, test, before, best, why

    @property
    def winner(self):
        return self.attempts[self.best - 1] if self.best else None


def stamp():
    return time.strftime('%Y-%m-%d-%H%M%S')


def where(run, sandbox):
    """The folder the copies go in: the run's own, unless the box's user can't get into it (then /tmp)."""
    if sandbox.reachable(run):
        return run
    return os.path.join('/tmp', 'phaethon-code', os.path.basename(run))


def prepare(project, base, sandbox, name, leave_out=()):
    """A copy of the project, with a home folder for its commands: (the copy, the home)."""
    folder = os.path.join(base, name)
    work, home = os.path.join(folder, 'project'), os.path.join(folder, 'home')
    workspace.copy(project, work, leave_out=leave_out)
    os.makedirs(home, exist_ok=True)
    sandbox.give(folder)
    return folder, work, home


def solve(task, project, brain, sandbox, attempts=1, test=None, protect=workspace.TESTS, steps=40, runs=None,
          say=print, before=True, test_timeout=900, context_chars=135000, use_family=True):
    project = os.path.realpath(project)
    if not os.path.isdir(project):
        raise ValueError('there is no folder %s' % project)
    if workspace.size(project) > workspace.TOO_BIG:
        raise ValueError('%s is over 2 GB (not counting .git): give me a smaller folder' % project)
    runs = os.path.realpath(runs or os.path.join(HERE, 'runs'))
    run = os.path.join(runs, stamp())
    os.makedirs(run, exist_ok=True)
    snap = workspace.snapshot(project)
    base = where(run, sandbox)
    leave = [runs, base]
    tries = [Attempt(k, *prepare(project, base, sandbox, 'attempt-%d' % k, leave)) for k in range(1, attempts + 1)]
    lock = threading.Lock()

    def tell(text):
        with lock:
            say(text)

    was = None
    if test and before:
        tell('Running the tests once before any change...')
        _, work, home = prepare(project, base, sandbox, 'before', leave)
        code, out, secs = sandbox.run(test, work, home, test_timeout)
        was = (code, out, secs)
        tell('  before any change, the tests %s (exit code %d, %.0f s)' % ('pass' if code == 0 else 'fail', code, secs))

    def one(a):
        a.bench = Workbench(a.work, sandbox, a.home, test, test_timeout, use_family)
        prefix = '[%d] ' % a.k if attempts > 1 else '  '
        try:
            a.result = agent.work(brain, a.bench, task, steps,
                                  log=agent.jsonl(os.path.join(run, 'attempt-%d.jsonl' % a.k)),
                                  say=lambda s: tell(prefix + s), context_chars=context_chars)
            tell('%sdone after %d steps' % (prefix, a.result.steps) if a.result.done
                 else '%sran out of steps (%d)' % (prefix, a.result.steps))
        except Exception as e:                      # one attempt failing doesn't stop the others
            a.error = str(e)
            tell('%sstopped: %s' % (prefix, e))

    threads = [threading.Thread(target=one, args=(a,), daemon=True) for a in tries]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    if test:
        tell('Checking each attempt with the tests (with your test files put back as they were)...')
    for a in tries:
        if test and not a.error:
            a.tests_touched = workspace.put_back_tests(project, a.work, protect)
            sandbox.give(a.work)
            a.code, a.test_output, _ = sandbox.run(test, a.work, a.home, test_timeout)
            a.passed = a.code == 0
        a.changes = workspace.changes(project, a.work)
        with open(os.path.join(run, 'attempt-%d.patch' % a.k), 'w', encoding='utf-8') as f:
            f.write(a.changes.patch)
        tell('  attempt %d: %s' % (a.k, a.line()) if attempts > 1 else '  %s' % a.line())

    best, why = pick(tries, test, brain, task)
    out = Outcome(run, task, project, snap, tries, test, was, best, why)
    if best:
        with open(os.path.join(run, 'best.patch'), 'w', encoding='utf-8') as f:
            f.write(out.winner.changes.patch)
    with open(os.path.join(run, 'report.md'), 'w', encoding='utf-8') as f:
        f.write(report(out))
    return out


def pick(tries, test, brain, task):
    """(the winning attempt's number or None, why)."""
    made = [a for a in tries if not a.error and a.changes.files]
    if test:
        ok = [a for a in made if a.passed]
        if ok:
            a = min(ok, key=lambda a: (a.changes.lines, a.k))
            why = 'it passes the tests' + (' and changes the fewest lines of the %d that pass' % len(ok) if len(ok) > 1 else '')
            return a.k, why
        if made:
            return None, 'no attempt passes the tests: none is applied, but every patch is saved to look at'
        return None, 'no attempt changed anything'
    if not made:
        return None, 'no attempt changed anything'
    if len(made) == 1:
        return made[0].k, 'it is the only attempt that changed anything' if len(tries) > 1 else 'it is the only attempt'
    k = judge(brain, task, made)
    if k:
        return k, 'with no tests to run, the brain read every attempt\'s changes and picked it'
    a = min(made, key=lambda a: (a.changes.lines, a.k))
    return a.k, 'with no tests to run, it is the smallest change'


JUDGE = ('Here is a task, and %d different attempts at it, each shown as its changes (a unified diff) and its own '
         'summary. Which attempt does the task best: correct, complete, and no bigger than it needs to be? '
         'Answer with just the attempt\'s number.')


def judge(brain, task, made):
    parts = ['Task:\n' + task]
    for a in made:
        patch = a.changes.patch
        if len(patch) > 12000:
            patch = patch[:12000] + '\n... (the rest of this change is left out)'
        parts.append('Attempt %d (%s). Its summary: %s\n%s' % (a.k, a.changes.short(), a.summary[:1500], patch))
    msgs = [{'role': 'system', 'content': JUDGE % len(made)}, {'role': 'user', 'content': '\n\n'.join(parts)}]
    try:
        r = brain.reply(msgs)
    except Exception:
        return None
    nums = [int(x) for x in re.findall(r'\d+', r.text or '')]
    ks = {a.k for a in made}
    for n in reversed(nums):                 # the last number it says is its answer
        if n in ks:
            return n
    return None


def report(o):
    out = ['# Phaethon Code: %s' % time.strftime('%Y-%m-%d %H:%M'), '', '**Task:** ' + o.task, '',
           '**Project:** `%s`' % o.project]
    if o.test:
        out.append('**Tests:** `%s`' % o.test)
        if o.before:
            out.append('**Before any change:** the tests %s (exit code %d)' % ('passed' if o.before[0] == 0 else 'failed', o.before[0]))
    out += ['', '**Result:** ' + ('attempt %d, because %s.' % (o.best, o.why) if o.best else o.why[0].upper() + o.why[1:] + '.'), '']
    for a in o.attempts:
        out += ['## Attempt %d: %s' % (a.k, a.line()), '']
        if a.result:
            out += ['%d steps, %.0f s, %d tokens.' % (a.result.steps, a.result.seconds, a.result.tokens), '']
            out += ['What it says it did:', '', '> ' + (a.summary or '(nothing)').replace('\n', '\n> '), '']
        if a.tests_touched:
            out += ['It changed these test files, which were put back before checking: ' +
                    ', '.join('`%s`' % t for t in a.tests_touched), '']
        if a.changes.files:
            out += ['Files: ' + ', '.join('`%s` (%s)' % f for f in a.changes.files), '']
        if a.test_output and a.passed is False:
            tail = a.test_output[-3000:]
            out += ['The end of the test output:', '', '```', tail.strip(), '```', '']
        if a.bench and a.bench.ran:
            out += ['Commands it ran: ' + ', '.join('`%s` (%d)' % (c[:80], code) for c, code, _ in a.bench.ran[:30]), '']
    return '\n'.join(out) + '\n'
