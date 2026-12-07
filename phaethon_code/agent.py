"""Phaethon Code at work: the brain reads the task, uses its tools, reads what they said, and carries on, until
it answers without asking for a tool (it's done) or runs out of steps.

    work(brain, bench, task, ...)   -> Result

A long piece of work fills the brain's memory (its context), so old tool answers are cut down to their first
lines once the conversation gets long: the newest stay whole.
"""
import json
import time

SYSTEM = """You are Phaethon Code, the coding model of Hyperion, a home-made AI chip project. You work in a copy of \
the user's project; nothing you do touches their real files until they look at your changes and accept them.

How you work:
- Look before you change anything: list the files, read the code that matters, search for where things are used.
- Make the smallest change that does the job properly, in the project's own style. Don't reformat code you \
aren't changing.
- Use edit_file to change part of a file (copy the old text exactly) and write_file for new files.
- Check your work by running it. {tests}
- Don't change existing tests to make them pass: fix the code. (The user's test files are put back as they \
were before your work is checked.) Adding new tests is good.
- When something fails, read the error and fix the cause; don't guess.
- For arithmetic your answer depends on, run Python (or use calc, if you have it); don't work it out in your head.
- Commands run in a box and can't run in the background after they end: don't start servers you need to keep.
When you are done, reply without calling a tool: say in a few plain sentences what you changed and why, how \
you checked it, and anything the user should know (what you couldn't do, or should be checked by a person)."""

TESTS = 'The tests run with run_tests (the command `{cmd}`); run them before you finish, and again after any fix.'
NO_TESTS = 'If the project has tests, find out how they run and run them.'
OUT_OF_STEPS = ('You have used all your steps. Stop here: say what you changed, what works and what is left to do. '
                'Don\'t call any tools.')


def system(test=None):
    return SYSTEM.format(tests=TESTS.format(cmd=test) if test else NO_TESTS)


class Result:
    def __init__(self, messages, summary, done, steps, seconds, tokens):
        self.messages, self.summary, self.done = messages, summary, done
        self.steps, self.seconds, self.tokens = steps, seconds, tokens


def _size(messages):
    n = 0
    for m in messages:
        n += len(m.get('content') or '') + len(m.get('reasoning_content') or '')
        for c in m.get('tool_calls') or []:
            n += len(c['function']['arguments'])
    return n


def fit(messages, most_chars, keep=8):
    """Shorten old tool answers (all but the last `keep` messages, then fewer) until the conversation fits."""
    if _size(messages) <= most_chars:
        return messages
    out = [dict(m) for m in messages]
    for k in sorted({keep, 4, 2}, reverse=True):
        for m in out[1:-k]:
            if m.get('reasoning_content'):
                m.pop('reasoning_content')
            if m['role'] == 'tool' and len(m.get('content') or '') > 600:
                m['content'] = (m['content'][:500] + '\n... (an older answer, cut short to save room: run the tool '
                                'again to see it all)')
            if _size(out) <= most_chars:
                return out
    return out


def work(brain, bench, task, steps=40, history=None, log=None, say=None, context_chars=180000, stop=None):
    """Do the task. history: an earlier conversation to carry on (chat mode). log(dict) gets every step.
    say(text) gets a short line per tool call. stop() -> True ends it early."""
    t0, tokens = time.time(), getattr(brain, 'used', 0)
    messages = list(history) if history else [{'role': 'system', 'content': system(bench.test)}]
    messages.append({'role': 'user', 'content': task})
    if log:
        log({'role': 'user', 'content': task})
    specs = bench.specs()
    for step in range(1, steps + 1):
        if stop and stop():
            break
        r = _reply(brain, messages, specs, context_chars)
        m = r.message(getattr(brain, 'keep_thinking', True))
        messages.append(m)
        if log:
            log(dict(m, step=step))
        if not r.calls:
            return Result(messages, r.text, True, step, time.time() - t0, getattr(brain, 'used', 0) - tokens)
        for c in r.calls:
            if say:
                say(_short(c))
            out = bench.run(c['name'], c['args'])
            messages.append({'role': 'tool', 'tool_call_id': c['id'], 'name': c['name'], 'content': out})
            if log:
                log({'role': 'tool', 'name': c['name'], 'content': out})
    messages.append({'role': 'user', 'content': OUT_OF_STEPS})
    r = _reply(brain, messages, None, context_chars)
    messages.append(r.message(False))
    if log:
        log({'role': 'assistant', 'content': r.text, 'out_of_steps': True})
    return Result(messages, r.text, False, steps, time.time() - t0, getattr(brain, 'used', 0) - tokens)


def _reply(brain, messages, specs, most):
    """The brain's reply; if the conversation is too long for it after all, cut more and try again."""
    for _ in range(3):
        try:
            return brain.reply(fit(messages, most), specs)
        except Exception as e:
            if 'context' not in str(e).lower() and 'too long' not in str(e).lower():
                raise
            most = most // 2
    return brain.reply(fit(messages, most, keep=2), specs)


def _short(c):
    a = c['args'] if isinstance(c['args'], dict) else {}
    for key in ('path', 'command', 'pattern', 'program', 'table', 'stops'):
        if key in a:
            v = str(a[key]).replace('\n', ' ')
            return '%s %s' % (c['name'], v[:90] + ('...' if len(v) > 90 else ''))
    return c['name']


def jsonl(path):
    """A log(dict) that appends to a .jsonl file."""
    def log(d):
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(d, ensure_ascii=False) + '\n')
    return log
