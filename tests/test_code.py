import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import coder                                                                   # noqa: E402
from phaethon_code import agent, attempts, workspace                           # noqa: E402
from phaethon_code.brain import Brain, BrainError, Fake, Reply, calls_in_text  # noqa: E402
from phaethon_code.sandbox import Sandbox, _can_be_user                        # noqa: E402
from phaethon_code.tools import SPECS, Workbench                               # noqa: E402

SHOP = os.path.join(HERE, 'examples', 'shop')
GOOD_CART = '''from decimal import Decimal, ROUND_HALF_UP

TAX = Decimal('0.06625')

CODES = {'SAVE10': ('off', 10), 'HALF': ('percent', 50)}


class Cart:
    def __init__(self):
        self.lines = []

    def add(self, name, price, qty=1):
        if qty < 1:
            raise ValueError('qty must be at least 1')
        self.lines.append((name, Decimal(str(price)), qty))

    def subtotal(self):
        return sum((price * qty for _, price, qty in self.lines), Decimal('0'))

    def total(self, code=None):
        sub = self.subtotal()
        if code:
            if code not in CODES:
                raise ValueError('there is no discount code %s' % code)
            kind, amount = CODES[code]
            sub -= amount if kind == 'off' else sub * amount / 100
        sub = max(sub, Decimal('0'))
        return (sub * (1 + TAX)).quantize(Decimal('0.01'), ROUND_HALF_UP)
'''


def call(name, **args):
    return Reply('', [{'id': 'c_%s' % name, 'name': name, 'args': args}])


def shop_copy(t):
    p = os.path.join(t, 'shop')
    shutil.copytree(SHOP, p)
    return p


def put(path, text, mode='w'):
    with open(path, mode) as f:
        f.write(text)


def get(path):
    with open(path) as f:
        return f.read()


def plain():
    return Sandbox('plain', ask=False)


class TestBrainReading(unittest.TestCase):
    def test_xml_calls_in_text_get_their_types(self):
        tools = SPECS + [{'type': 'function', 'function': {'name': 'n', 'parameters': {'properties': {'k': {'type': 'integer'}}}}}]
        text = ('Let me look.\n<tool_call>\n<function=read_file>\n<parameter=path>\ncart.py\n</parameter>\n'
                '<parameter=start>\n12\n</parameter>\n</function>\n</tool_call>\n'
                '<tool_call><function=n><parameter=k>7</parameter></function></tool_call>')
        rest, calls = calls_in_text(text, tools)
        self.assertEqual(rest, 'Let me look.')
        self.assertEqual(calls[0]['name'], 'read_file')
        self.assertEqual(calls[0]['args'], {'path': 'cart.py', 'start': 12})
        self.assertEqual(calls[1]['args'], {'k': 7})

    def test_json_calls_in_text(self):
        rest, calls = calls_in_text('<tool_call>{"name": "run", "arguments": {"command": "ls"}}</tool_call>')
        self.assertEqual((rest, calls[0]['name'], calls[0]['args']), ('', 'run', {'command': 'ls'}))

    def test_a_string_parameter_stays_a_string(self):
        _, calls = calls_in_text('<tool_call><function=write_file><parameter=path>a.py</parameter>'
                                 '<parameter=content>\n123\n</parameter></function></tool_call>', SPECS)
        self.assertEqual(calls[0]['args']['content'], '123')

    def test_thinking_left_in_the_text_is_taken_out(self):
        b = Brain.__new__(Brain)
        b.used, b._lock = 0, threading.Lock()
        r = b._read({'choices': [{'message': {'content': '<think>hmm</think>Done.'}}]}, None)
        self.assertEqual((r.text, r.thinking), ('Done.', 'hmm'))


class Server:
    """A pretend model server on this computer, answering with the replies it is given (in order)."""

    def __init__(self, replies, refuse_thinking=False):
        self.replies, self.seen = list(replies), []
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, d):
                b = json.dumps(d).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                self._send(200, {'data': [{'id': 'pretend-27b'}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                me.seen.append(body)
                if refuse_thinking and any('reasoning_content' in m for m in body['messages']):
                    return self._send(400, {'error': {'message': 'unknown field reasoning_content'}})
                msg = me.replies.pop(0) if me.replies else {'content': 'All done.'}
                self._send(200, {'choices': [{'message': msg}], 'usage': {'total_tokens': 10}})

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d/v1' % self.httpd.server_address[1]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestBrainOverHTTP(unittest.TestCase):
    def test_tool_calls_and_tokens(self):
        s = Server([{'content': '', 'reasoning_content': 'I should read it',
                     'tool_calls': [{'id': 'x1', 'type': 'function',
                                     'function': {'name': 'read_file', 'arguments': '{"path": "cart.py"}'}}]}])
        try:
            b = Brain(s.url)
            self.assertEqual(b.model, 'pretend-27b')
            r = b.reply([{'role': 'user', 'content': 'hi'}], SPECS)
            self.assertEqual(r.calls, [{'id': 'x1', 'name': 'read_file', 'args': {'path': 'cart.py'}}])
            self.assertEqual(r.thinking, 'I should read it')
            self.assertEqual(s.seen[0]['tool_choice'], 'auto')
            self.assertEqual(b.used, 10)
        finally:
            s.close()

    def test_a_server_that_wont_take_thinking_back(self):
        s = Server([{'content': 'ok'}], refuse_thinking=True)
        try:
            b = Brain(s.url)
            r = b.reply([{'role': 'assistant', 'content': 'x', 'reasoning_content': 'y'}, {'role': 'user', 'content': 'z'}])
            self.assertEqual(r.text, 'ok')
            self.assertFalse(b.keep_thinking)
        finally:
            s.close()

    def test_no_server_says_how_to_start_one(self):
        with self.assertRaises(BrainError) as e:
            Brain('http://127.0.0.1:9')
        self.assertIn('serve.sh', str(e.exception))


class TestWorkbench(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.p = shop_copy(self.t)
        os.symlink('/etc', os.path.join(self.p, 'out'))
        self.b = Workbench(self.p, plain(), use_family=False)

    def tearDown(self):
        shutil.rmtree(self.t)

    def test_paths_stay_inside(self):
        for bad in ('../x', '/etc/passwd', 'out/passwd', '.git/config'):
            self.assertTrue(self.b.run('read_file', {'path': bad}).startswith('error'), bad)
        self.assertTrue(self.b.run('write_file', {'path': '../evil.py', 'content': 'x'}).startswith('error'))
        self.assertFalse(os.path.exists(os.path.join(self.t, 'evil.py')))

    def test_read_search_edit_write(self):
        self.assertIn('    1  """A small shop', self.b.run('read_file', {'path': 'cart.py'}))
        self.assertIn('cart.py:', self.b.run('search', {'pattern': r'def total'}))
        self.assertIn('error', self.b.run('edit_file', {'path': 'cart.py', 'old': 'nope', 'new': 'x'}))
        self.assertIn('2 times', self.b.run('edit_file', {'path': 'cart.py', 'old': 'sub -= ', 'new': 'x'}))
        self.assertIn('edited cart.py', self.b.run('edit_file', {'path': 'cart.py', 'old': 'TAX = 0.06625', 'new': 'TAX = 0.07'}))
        self.assertIn('made src/new.py', self.b.run('write_file', {'path': 'src/new.py', 'content': 'x = 1\n'}))
        self.assertIn('there is no tool', self.b.run('fly', {}))
        self.assertIn('error', self.b.run('read_file', {}))

    def test_run_and_tests(self):
        b = Workbench(self.p, plain(), test='python3 -m unittest -q', use_family=False)
        self.assertIn('run_tests', [s['function']['name'] for s in b.specs()])
        self.assertIn('did not pass', b.run('run_tests', {}))
        self.assertIn('exit code 3', b.run('run', {'command': 'echo hi; exit 3'}))


class TestSandbox(unittest.TestCase):
    def test_time_limit_and_clean_environment(self):
        t = tempfile.mkdtemp()
        try:
            os.environ['HF_TOKEN'] = 'secret-token'
            code, out, _ = plain().run('echo "[$HF_TOKEN]" "$HOME"', t, t)
            self.assertEqual(out.strip(), '[] ' + t)
            code, out, secs = plain().run('sleep 30', t, t, timeout=1)
            self.assertEqual(code, 124)
            self.assertLess(secs, 10)
        finally:
            os.environ.pop('HF_TOKEN', None)
            shutil.rmtree(t)

    def test_saying_no(self):
        sb = Sandbox('plain', ask=True, approve=lambda cmd, cwd: 'n')
        self.assertEqual(sb.run('touch x', '/tmp')[0], -1)
        sb = Sandbox('plain', ask=True, approve=lambda cmd, cwd: 'a')
        self.assertEqual(sb.run('true', '/tmp')[0], 0)
        self.assertTrue(sb.always)

    @unittest.skipUnless(_can_be_user(), 'needs to run as root on Linux')
    def test_the_separate_user_cant_read_your_logins(self):
        sb = Sandbox('user', ask=False)
        t = tempfile.mkdtemp(dir='/tmp')
        secret = tempfile.NamedTemporaryFile('w', delete=False, dir='/root' if os.path.isdir('/root') else '/tmp')
        secret.write('hf_token')
        secret.close()
        os.chmod(secret.name, 0o600)
        try:
            os.chmod(t, 0o755)
            sb.give(t)
            code, out, _ = sb.run('id -un; cat %s; echo made > here.txt' % secret.name, t, t)
            self.assertIn('phaethon-run', out)
            self.assertNotIn('hf_token', out)
            self.assertEqual(get(os.path.join(t, 'here.txt')).strip(), 'made')
        finally:
            os.remove(secret.name)
            shutil.rmtree(t)


class TestWorkspace(unittest.TestCase):
    def test_changes_put_back_and_apply(self):
        t = tempfile.mkdtemp()
        try:
            p = shop_copy(t)
            os.makedirs(os.path.join(p, '.git'))
            put(os.path.join(p, '.git', 'HEAD'), 'x')
            snap = workspace.snapshot(p)
            w = workspace.copy(p, os.path.join(t, 'work'))
            self.assertFalse(os.path.exists(os.path.join(w, '.git')))
            put(os.path.join(w, 'cart.py'), '# more\n', 'a')
            put(os.path.join(w, 'notes.txt'), 'hello\n')
            put(os.path.join(w, 'test_cart.py'), '# cheat\n', 'a')
            os.makedirs(os.path.join(w, '__pycache__'), exist_ok=True)
            put(os.path.join(w, '__pycache__', 'x.pyc'), b'\0', 'wb')
            ch = workspace.changes(p, w)
            self.assertEqual(ch.files, [('cart.py', 'changed'), ('notes.txt', 'added'), ('test_cart.py', 'changed')])
            self.assertEqual(workspace.put_back_tests(p, w), ['test_cart.py'])
            ch = workspace.changes(p, w)
            self.assertEqual(ch.short(), '2 files, +2 -0')
            put(os.path.join(p, 'notes.txt'), 'mine\n')          # you made it meanwhile
            done, skipped = workspace.apply(ch, p, w, snap)
            self.assertEqual((done, skipped), (['cart.py'], ['notes.txt']))
            self.assertTrue(get(os.path.join(p, 'cart.py')).endswith('# more\n'))
        finally:
            shutil.rmtree(t)


class TestAttempts(unittest.TestCase):
    def plan(self):
        """Three ways of going about it, one per attempt (in the order they first ask): change the tests to pass
        (a cheat), fix it properly, and break it."""
        order, lock = {}, threading.Lock()
        ways = ['cheat', 'right', 'wrong']

        def plan(messages, tools):
            with lock:
                me = ways[order.setdefault(threading.current_thread().name, len(order))]
            asked = sum(1 for m in messages if m['role'] == 'assistant')
            if asked == 0:
                return call('read_file', path='cart.py')
            if asked == 1:
                if me == 'cheat':
                    return call('write_file', path='test_cart.py', content='import unittest\n')
                if me == 'right':
                    return call('write_file', path='cart.py', content=GOOD_CART)
                return call('edit_file', path='cart.py', old='TAX = 0.06625', new='TAX = 0.5')
            if asked == 2:
                return call('run_tests')
            return me
        return plan

    def test_the_tests_pick_the_right_one(self):
        t = tempfile.mkdtemp()
        try:
            p = shop_copy(t)
            out = attempts.solve('make the tests pass', p, Fake(self.plan()), plain(), attempts=3,
                                 test='python3 -m unittest -q', runs=os.path.join(t, 'runs'), say=lambda s: None,
                                 use_family=False)
            self.assertEqual(out.before[0], 1)
            self.assertEqual(out.winner.summary, 'right')
            cheat = [a for a in out.attempts if a.summary == 'cheat'][0]
            self.assertEqual((cheat.tests_touched, cheat.passed), (['test_cart.py'], False))
            for f in ('report.md', 'best.patch', 'attempt-1.patch', 'attempt-3.jsonl'):
                self.assertTrue(os.path.exists(os.path.join(out.run, f)), f)
            self.assertIn('passes the tests', get(os.path.join(out.run, 'report.md')))
            self.assertNotIn('Decimal', get(os.path.join(p, 'cart.py')))  # nothing touched the project
        finally:
            shutil.rmtree(t)

    def test_with_no_tests_the_brain_judges(self):
        t = tempfile.mkdtemp()
        try:
            p = shop_copy(t)
            order, lock = {}, threading.Lock()

            def plan(messages, tools):
                if tools is None and 'Answer with just' in messages[0]['content']:
                    return 'Attempt 2 is the best, so: 2'
                with lock:
                    me = order.setdefault(threading.current_thread().name, len(order))
                if not any(m['role'] == 'tool' for m in messages):
                    return call('write_file', path='a%d.txt' % me, content='x' * (me + 1))
                return 'done'
            out = attempts.solve('add a file', p, Fake(plan), plain(), attempts=2, runs=os.path.join(t, 'r'),
                                 say=lambda s: None, use_family=False)
            self.assertEqual(out.best, 2)
            self.assertIn('the brain read', out.why)
        finally:
            shutil.rmtree(t)

    def test_out_of_steps(self):
        t = tempfile.mkdtemp()
        try:
            b = Workbench(shop_copy(t), plain(), use_family=False)
            fake = Fake(lambda m, tools: call('list_files') if tools else 'I ran out')
            r = agent.work(fake, b, 'look around', steps=3)
            self.assertEqual((r.done, r.steps, r.summary), (False, 3, 'I ran out'))
        finally:
            shutil.rmtree(t)

    def test_old_answers_are_cut_to_fit(self):
        msgs = [{'role': 'system', 'content': 's'}] + [{'role': 'tool', 'content': 'x' * 5000} for _ in range(20)]
        out = agent.fit(msgs, 40000)
        self.assertLessEqual(agent._size(out), 40000)
        self.assertEqual(len(out[-1]['content']), 5000)
        self.assertEqual(len(msgs[1]['content']), 5000)                # the original is left alone


class TestCommand(unittest.TestCase):
    def test_start_to_finish_over_http(self):
        t = tempfile.mkdtemp()
        s = Server([
            {'content': '<tool_call><function=write_file><parameter=path>cart.py</parameter><parameter=content>'
                        + GOOD_CART + '</parameter></function></tool_call>'},
            {'content': '', 'tool_calls': [{'id': 'r', 'type': 'function', 'function': {'name': 'run_tests', 'arguments': '{}'}}]},
            {'content': 'Fixed the rounding, the floor at zero, and unknown codes.'}])
        try:
            p = shop_copy(t)
            code = coder.main(['--project', p, '--test', 'python3 -m unittest -q', '--brain', s.url, '--sandbox', 'plain',
                               '--yes', '--apply', '--runs', os.path.join(t, 'runs'), '--no-family', 'make the tests pass'])
            self.assertEqual(code, 0)
            self.assertIn('ROUND_HALF_UP', get(os.path.join(p, 'cart.py')))
            self.assertEqual(len(s.seen), 3)
            self.assertIn('run_tests', [x['function']['name'] for x in s.seen[0]['tools']])
        finally:
            s.close()
            shutil.rmtree(t)


if __name__ == '__main__':
    unittest.main()
