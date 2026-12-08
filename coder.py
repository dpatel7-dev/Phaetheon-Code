"""Phaethon Code: give it a project and a task; it works on copies, checks them with your tests, and shows you
the change. You decide whether it goes into your project.

    python3 coder.py --check                                   is the brain up, and what box do commands run in?
    python3 coder.py --project ~/shop "the total is wrong when a discount code is used: fix it"
    python3 coder.py --project ~/shop --test "python3 -m pytest -q" --attempts 4 "add a 'buy 2 get 1 free' offer"
    python3 coder.py --project ~/shop                          talk to it: it keeps working on one copy

Everything it does is saved in runs/<when>/ (report.md, each attempt's patch and conversation, best.patch).
"""
import argparse
import os
import sys

from phaethon_code import agent, attempts, sandbox as box, workspace
from phaethon_code.brain import Brain, BrainError
from phaethon_code.tools import Workbench

COLOR = sys.stdout.isatty() and os.environ.get('NO_COLOR') is None


def paint(text, code):
    return '\033[%sm%s\033[0m' % (code, text) if COLOR else text


def show_patch(patch, most=400):
    lines = patch.splitlines()
    for ln in lines[:most]:
        if ln.startswith('+++') or ln.startswith('---'):
            print(paint(ln, '1'))
        elif ln.startswith('+'):
            print(paint(ln, '32'))
        elif ln.startswith('-'):
            print(paint(ln, '31'))
        elif ln.startswith('@@'):
            print(paint(ln, '36'))
        else:
            print(ln)
    if len(lines) > most:
        print('... (%d more lines in the patch file)' % (len(lines) - most))


def yes(question, default=False):
    if not sys.stdin.isatty():
        return default
    try:
        a = input(question + (' [Y/n] ' if default else ' [y/N] ')).strip().lower()
    except EOFError:
        return default
    return default if not a else a.startswith('y')


RUNPOD = 'https://api.runpod.ai/v2/%s/openai/v1'


def make_brain(a):
    """The brain on this pod, at another address, or on RunPod's API (--runpod ENDPOINT: Phaethon-Code-Nyx, served
    for you; the key comes from RUNPOD_API_KEY, or --key)."""
    url, key = a.brain, a.key
    if a.runpod:
        url = RUNPOD % a.runpod.strip().strip('/')
        key = key or os.environ.get('RUNPOD_API_KEY') or os.environ.get('PHAETHON_BRAIN_KEY')
        if not key:
            raise SystemExit('RunPod needs your API key: export RUNPOD_API_KEY=... (runpod.io: Settings, API Keys), or --key.')
    return Brain(url, a.model, key=key, temperature=a.temperature, effort=a.effort, most=a.most, wait=a.wait)


def make_box(a):
    ask = True if a.ask else (False if a.yes else None)
    return box.Sandbox(a.sandbox, ask=ask)


def header(brain, sb, a):
    print(paint('Phaethon Code', '1') + ' · brain: %s (%s)' % (brain.model, brain.url))
    print('  commands run in %s' % box.ABOUT[sb.mode] + ('; I ask you before each one' if sb.ask else ''))
    if sb.mode == 'plain' and not sb.ask:
        print(paint('  careful: no box here and you said not to ask, so commands run as you, straight away', '33'))


def check(a):
    ok = True
    try:
        brain = make_brain(a)
        print('The brain: %s at %s' % (brain.model, brain.url))
        try:
            r = brain.reply([{'role': 'user', 'content': 'Say "ready" and nothing else.'}])
            print('  it says: %s' % (r.text or '(nothing)')[:200])
        except BrainError as e:
            print('  it didn\'t answer: %s' % e)
            ok = False
    except BrainError as e:
        print('The brain: %s' % e)
        ok = False
    sb = make_box(a)
    print('The box: %s: %s' % (sb.mode, box.ABOUT[sb.mode]))
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        sb.give(t)
        sb.ask = False
        code, out, _ = sb.run('echo "hello from the box: $(id -un 2>/dev/null || whoami)"', t, t, 30)
        print('  %s' % out.strip())
        if sb.mode == 'user':
            code, out, _ = sb.run('ls /root >/dev/null 2>&1 && echo "it CAN see /root" || echo "it can\'t see /root (good)"', t, t, 30)
            print('  %s' % out.strip())
    return 0 if ok else 1


def chat(a, brain, sb):
    project = os.path.realpath(a.project)
    run = os.path.join(os.path.realpath(a.runs or os.path.join(attempts.HERE, 'runs')), attempts.stamp() + '-chat')
    os.makedirs(run, exist_ok=True)
    base = attempts.where(run, sb)
    leave = [os.path.dirname(run), base]
    _, work, home = attempts.prepare(project, base, sb, 'copy', leave)
    snap = workspace.snapshot(project)
    bench = Workbench(work, sb, home, a.test, use_family=not a.no_family)
    history = None
    log = agent.jsonl(os.path.join(run, 'chat.jsonl'))
    print('Working on a copy of %s. Say what you want done.' % project)
    print('  /diff its changes so far   /test run the tests   /apply put them in your project   /new start over   /quit')
    while True:
        try:
            said = input(paint('\nyou> ', '1')).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not said:
            continue
        if said in ('/quit', '/exit', '/q'):
            break
        ch = workspace.changes(project, work)
        if said == '/diff':
            show_patch(ch.patch) if ch.files else print('no changes yet')
            continue
        if said == '/test':
            if not a.test:
                print('give a test command with --test when you start, to use /test')
                continue
            code, out, secs = sb.run(a.test, work, home, a.test_timeout)
            print(out[-4000:])
            print('the tests %s (exit code %d, %.0f s)' % ('pass' if code == 0 else 'do not pass', code, secs))
            continue
        if said == '/apply':
            if not ch.files:
                print('nothing to apply')
                continue
            show_patch(ch.patch)
            if yes('Put these changes into %s?' % project):
                done, skipped = workspace.apply(ch, project, work, snap)
                print('wrote %d file%s' % (len(done), '' if len(done) == 1 else 's'))
                for s in skipped:
                    print(paint('  left %s alone: it changed in your project since I copied it' % s, '33'))
                snap = workspace.snapshot(project)
                with open(os.path.join(run, 'applied-%s.patch' % attempts.stamp()), 'w', encoding='utf-8') as f:
                    f.write(ch.patch)
            continue
        if said == '/new':
            import shutil
            shutil.rmtree(work)
            workspace.copy(project, work, leave_out=leave)
            sb.give(work)
            snap = workspace.snapshot(project)
            history = None
            print('a fresh copy, and a fresh conversation')
            continue
        try:
            r = agent.work(brain, bench, said, a.steps, history=history, log=log, say=lambda s: print('  ' + s),
                           context_chars=a.context_chars)
        except BrainError as e:
            print(paint(str(e), '31'))
            continue
        except KeyboardInterrupt:
            print('\n(stopped)')
            continue
        history = r.messages
        print(paint('\nPhaethon Code: ', '1') + (r.summary or '(it said nothing)'))
        ch = workspace.changes(project, work)
        print(paint('(changes so far: %s)' % ch.short(), '2'))
    ch = workspace.changes(project, work)
    if ch.files:
        with open(os.path.join(run, 'unapplied.patch'), 'w', encoding='utf-8') as f:
            f.write(ch.patch)
        print('The changes you didn\'t apply are saved in %s' % os.path.join(run, 'unapplied.patch'))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description='Phaethon Code: a coding model that checks its work with your tests.')
    p.add_argument('task', nargs='*', help='what to do (leave it out to talk to it)')
    p.add_argument('--project', default='.', help='the project folder (default: this one)')
    p.add_argument('--test', help='the command that runs the project\'s tests, e.g. "python3 -m pytest -q"')
    p.add_argument('--attempts', type=int, default=1, help='how many attempts at once (default 1; try 3-4 for hard tasks)')
    p.add_argument('--steps', type=int, default=40, help='the most tool calls one attempt makes (default 40)')
    p.add_argument('--apply', action='store_true', help='put the winner into the project without asking')
    p.add_argument('--protect', default='tests',
                   help='which files are tests that must be put back before checking: "tests" (the usual test file names), '
                        '"none", or your own patterns, comma-separated (like "spec/*,*_check.py")')
    p.add_argument('--sandbox', default='auto', choices=('auto',) + box.MODES, help='where commands run (default: the safest that works)')
    p.add_argument('--ask', action='store_true', help='ask before every command, whatever the box')
    p.add_argument('--yes', action='store_true', help='never ask before commands (even with no box)')
    p.add_argument('--brain', help='the brain\'s address (default %s)' % os.environ.get('PHAETHON_BRAIN_URL', 'http://127.0.0.1:8000/v1'))
    p.add_argument('--runpod', metavar='ENDPOINT', help='use the brain on RunPod\'s API: your endpoint\'s id (Phaethon-Code-Nyx); '
                   'the key comes from RUNPOD_API_KEY')
    p.add_argument('--key', help='the brain\'s API key, if it has one (default PHAETHON_BRAIN_KEY)')
    p.add_argument('--model', help='which model on that server (default: the one it has)')
    p.add_argument('--effort', choices=('low', 'medium', 'high', 'xhigh'), help='how hard it thinks before answering (default: the model\'s own)')
    p.add_argument('--temperature', type=float)
    p.add_argument('--context', type=int, default=65536, help='the brain\'s context length in tokens (serve.sh uses 65536)')
    p.add_argument('--most', type=int, default=16384, help='the most tokens in one reply')
    p.add_argument('--wait', type=int, default=0, help='seconds to wait for the brain to come up')
    p.add_argument('--test-timeout', type=int, default=900)
    p.add_argument('--runs', help='where to save runs (default: runs/ here)')
    p.add_argument('--no-before', action='store_true', help='don\'t run the tests before starting')
    p.add_argument('--no-family', action='store_true', help='leave out Kepler, Orion and Hermes (Phaethon\'s tools)')
    p.add_argument('--check', action='store_true', help='check the brain and the box, then stop')
    a = p.parse_args(argv)
    a.context_chars = max(20000, (a.context - a.most - 6000) * 3)
    if a.check:
        return check(a)
    if a.attempts < 1 or a.attempts > 16:
        p.error('--attempts is 1 to 16')
    a.protect = () if a.protect == 'none' else workspace.TESTS if a.protect == 'tests' else tuple(
        x.strip() for x in a.protect.split(',') if x.strip())
    try:
        brain, sb = make_brain(a), make_box(a)
    except BrainError as e:
        print(e)
        return 1
    header(brain, sb, a)
    if not a.task:
        return chat(a, brain, sb)
    task = ' '.join(a.task)
    print('  project: %s' % os.path.realpath(a.project) + ('   tests: %s' % a.test if a.test else ''))
    if a.attempts > 1:
        print('  %d attempts at once' % a.attempts)
    try:
        o = attempts.solve(task, a.project, brain, sb, a.attempts, a.test, a.protect, a.steps, a.runs,
                           before=not a.no_before, test_timeout=a.test_timeout, context_chars=a.context_chars,
                           use_family=not a.no_family)
    except (ValueError, BrainError) as e:
        print(paint(str(e), '31'))
        return 1
    print()
    w = o.winner
    if not w:
        print(paint(o.why[0].upper() + o.why[1:] + '.', '33'))
        print('Everything is in %s (report.md, and each attempt\'s .patch)' % o.run)
        return 2
    print(paint('The pick: attempt %d' % w.k if len(o.attempts) > 1 else 'The change', '1') + ' (%s)' % o.why)
    print(paint('Phaethon Code: ', '1') + (w.summary or '(it said nothing)'))
    if w.tests_touched:
        print(paint('It had changed %s: put back as it was before checking.' % ', '.join(w.tests_touched), '33'))
    print()
    show_patch(w.changes.patch)
    print('\nSaved in %s (report.md, best.patch, and every attempt)' % o.run)
    if a.apply or yes('Put this change into %s?' % o.project):
        done, skipped = workspace.apply(w.changes, o.project, w.work, o.snap)
        print('Wrote %d file%s into your project.' % (len(done), '' if len(done) == 1 else 's'))
        for s in skipped:
            print(paint('  Left %s alone: it changed in your project while I worked. The change for it is in best.patch.' % s, '33'))
    else:
        print('Not applied. To apply it later: cd %s && git apply %s' % (o.project, os.path.join(o.run, 'best.patch')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
