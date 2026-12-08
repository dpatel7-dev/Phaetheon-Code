"""Phaethon Code's brain: a big open coding model on a GPU, reached through the API almost every model server
speaks (the OpenAI chat API). serve.sh starts one on a pod (vLLM with Qwen3.8-27B); anything else that speaks
the same API works too (Ollama, llama.cpp's server, SGLang, a hosted API with a key).

    Brain(url, model)    a real server: .reply(messages, tools) -> Reply
    Fake(plan)           a pretend brain for the tests: plan(messages, tools) says what it replies

Tool calls normally come back already sorted out by the server. If they come back inside the text instead
(a server started without a tool parser), they're found there: both of Qwen's ways of writing them work,

    <tool_call>{"name": "read_file", "arguments": {"path": "cart.py"}}</tool_call>
    <tool_call><function=read_file><parameter=path>cart.py</parameter></function></tool_call>
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

URL = os.environ.get('PHAETHON_BRAIN_URL', 'http://127.0.0.1:8000/v1')
KEY = os.environ.get('PHAETHON_BRAIN_KEY', '')


class BrainError(Exception):
    pass


class Reply:
    def __init__(self, text='', calls=None, thinking='', used=0):
        self.text = text or ''
        self.calls = calls or []          # [{'id', 'name', 'args'}]
        self.thinking = thinking or ''
        self.used = used                  # tokens, read + written

    def message(self, keep_thinking=True):
        """This reply as a message to keep in the conversation."""
        m = {'role': 'assistant', 'content': self.text}
        if self.calls:
            m['tool_calls'] = [{'id': c['id'], 'type': 'function',
                                'function': {'name': c['name'], 'arguments': json.dumps(c['args'])}}
                               for c in self.calls]
        if keep_thinking and self.thinking:
            m['reasoning_content'] = self.thinking
        return m


# ── tool calls written in the text ───────────────────────────────────────────────────────────────────────
_JSON_CALL = re.compile(r'<tool_call>\s*(\{.*?\})\s*</tool_call>', re.S)
_XML_CALL = re.compile(r'<tool_call>\s*<function=([\w.\-]+)>(.*?)</function>\s*</tool_call>', re.S)
_PARAM = re.compile(r'<parameter=([\w.\-]+)>(.*?)</parameter>', re.S)
_THINK = re.compile(r'<think>(.*?)</think>', re.S)


def _kinds(tools):
    """{tool: {parameter: its JSON type}}, to read XML parameters (which are all text) as the right type."""
    out = {}
    for t in tools or []:
        f = t.get('function', {})
        out[f.get('name')] = {k: v.get('type', 'string') for k, v in f.get('parameters', {}).get('properties', {}).items()}
    return out


def _typed(text, kind):
    if text.startswith('\n'):
        text = text[1:]
    if text.endswith('\n'):
        text = text[:-1]
    if kind == 'string':
        return text
    try:
        return json.loads(text)
    except ValueError:
        return text


def calls_in_text(text, tools=None):
    """(the text without its tool calls, [calls])."""
    kinds, calls = _kinds(tools), []
    n = 0

    def take_xml(m):
        nonlocal n
        name = m.group(1)
        ks = kinds.get(name, {})
        args = {p.group(1): _typed(p.group(2), ks.get(p.group(1), 'string')) for p in _PARAM.finditer(m.group(2))}
        n += 1
        calls.append({'id': 'call_t%d' % n, 'name': name, 'args': args})
        return ''

    def take_json(m):
        nonlocal n
        try:
            d = json.loads(m.group(1))
        except ValueError:
            return m.group(0)
        args = d.get('arguments', d.get('parameters', {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        n += 1
        calls.append({'id': 'call_t%d' % n, 'name': d.get('name', ''), 'args': args if isinstance(args, dict) else {}})
        return ''

    text = _XML_CALL.sub(take_xml, text)
    text = _JSON_CALL.sub(take_json, text)
    return text.strip(), calls


def _args(raw):
    if isinstance(raw, dict):
        return raw
    try:
        d = json.loads(raw or '{}')
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {'_unreadable': raw}


class Brain:
    """A model server. Safe to use from several threads at once (the server works on them together)."""

    def __init__(self, url=None, model=None, key=None, temperature=None, effort=None, most=16384, wait=0):
        self.url = (url or URL).rstrip('/')
        if not self.url.endswith('/v1'):
            self.url += '/v1'
        self.key = KEY if key is None else key
        self.temperature, self.effort, self.most = temperature, effort, most
        self.keep_thinking = True
        self.used = 0
        self._lock = threading.Lock()
        self.model = model or self._first_model(wait)

    def _request(self, path, body=None, timeout=900):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
        if self.key:
            req.add_header('Authorization', 'Bearer ' + self.key)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            try:
                said = json.loads(e.read().decode('utf-8', 'replace'))
                said = said.get('error', said)
                said = said.get('message', said) if isinstance(said, dict) else said
            except Exception:
                said = e.reason
            raise BrainError('the brain said no (%s): %s' % (e.code, str(said)[:600]))
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            raise BrainError("I can't reach the brain at %s (%s). Is it running? Start it with: bash serve.sh "
                             '(the first start downloads the model, so it takes a while)' % (self.url, getattr(e, 'reason', e)))

    def _first_model(self, wait=0):
        end = time.time() + wait
        while True:
            try:
                d = self._request('/models', timeout=15)
                break
            except BrainError:
                if time.time() >= end:
                    raise
                time.sleep(5)
        ids = [m.get('id') for m in d.get('data', [])]
        if not ids:
            raise BrainError('the brain at %s has no model loaded' % self.url)
        # Phaethon-Code-Nyx's learning, when the server has it on top (serve.sh LORA=...), else the model itself
        return next((i for i in ids if str(i).startswith('phaethon-code')), ids[0])

    def reply(self, messages, tools=None):
        body = {'model': self.model, 'messages': messages, 'max_tokens': self.most}
        if tools:
            body['tools'] = tools
            body['tool_choice'] = 'auto'
        if self.temperature is not None:
            body['temperature'] = self.temperature
        if self.effort:
            body['reasoning_effort'] = self.effort
        try:
            d = self._request('/chat/completions', body)
        except BrainError as e:
            if 'reasoning' not in str(e) or not any('reasoning_content' in m for m in messages):
                raise
            self.keep_thinking = False             # this server won't take its own thinking back: leave it out
            body['messages'] = [{k: v for k, v in m.items() if k != 'reasoning_content'} for m in messages]
            d = self._request('/chat/completions', body)
        return self._read(d, tools)

    def _read(self, d, tools):
        try:
            msg = d['choices'][0]['message']
        except (KeyError, IndexError, TypeError):
            raise BrainError('the brain sent back something I can\'t read: %s' % str(d)[:300])
        text = msg.get('content') or ''
        thinking = msg.get('reasoning_content') or msg.get('reasoning') or ''
        m = _THINK.search(text)
        if m:                                      # a server without a thinking parser leaves it in the text
            thinking = (thinking + '\n' + m.group(1)).strip()
            text = _THINK.sub('', text)
        if '</think>' in text:
            before, text = text.split('</think>', 1)
            thinking = (thinking + '\n' + before).strip()
        calls = [{'id': c.get('id') or 'call_%d' % i, 'name': c.get('function', {}).get('name', ''),
                  'args': _args(c.get('function', {}).get('arguments'))}
                 for i, c in enumerate(msg.get('tool_calls') or [])]
        if not calls and '<tool_call>' in text:
            text, calls = calls_in_text(text, tools)
        used = int((d.get('usage') or {}).get('total_tokens') or 0)
        with self._lock:
            self.used += used
        r = Reply(text.strip(), calls, thinking.strip(), used)
        return r


class Fake:
    """A pretend brain: plan(messages, tools) returns a Reply (or a str, for a reply with no tool calls)."""

    def __init__(self, plan, model='fake'):
        self.plan, self.model, self.used, self.url = plan, model, 0, 'fake'
        self.keep_thinking = True

    def reply(self, messages, tools=None):
        r = self.plan(messages, tools)
        return Reply(r) if isinstance(r, str) else r
