# Phaethon Code: the exact specification

## The brain

| | |
|---|---|
| Model | Qwen3.8-27B (Alibaba Qwen, Apache-2.0): dense, 27 billion weights, text and images (only text is used here), 262,144-token context natively |
| Version run | A100 (compute 8.x): `Qwen/Qwen3.8-27B`, bf16, ~54 GB of weights. H100 and newer (compute 9+): `Qwen/Qwen3.8-27B-FP8`, ~28 GB |
| Server | vLLM ≥ 0.17, in its own environment (`/workspace/vllm-env`, made with uv) |
| Server settings | `--max-model-len 65536`, `--gpu-memory-utilization 0.92`, `--enable-prefix-caching`, `--enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3`, on `127.0.0.1:8000` only |
| Downloads | to `HF_HOME=/workspace/hf` (58 GB bf16 / 32 GB FP8) |
| Sampling | the model's own (its generation_config: temperature 1.0, top_p 0.95, top_k 20) unless `--temperature` is given |
| One reply | at most 16,384 tokens (`--most`) |
| Thinking | kept in the conversation as `reasoning_content` (left out automatically if a server refuses it); `--effort` is sent as `reasoning_effort` |
| Other servers | any OpenAI-compatible chat API (`--brain URL`, key in `PHAETHON_BRAIN_KEY`). Tool calls written in the text are read too: `<tool_call>{json}</tool_call>` and `<tool_call><function=…><parameter=…>…</parameter></function></tool_call>`, with each parameter read as its declared type |

## The tools

| Tool | Limits |
|---|---|
| `list_files(path, depth)` | depth 3 (1-8); at most 600 lines; leaves out `.git`, `.hg`, `.svn`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `node_modules`, `.venv`, `venv`, `.gradle`, `.next`, `.cache`, `*.egg-info`, `*.pyc` |
| `read_file(path, start, lines)` | 400 lines at a time (at most 2,000); lines cut at 2,000 characters; files read up to 4 MB; binary files are named, not shown |
| `search(pattern, path, files)` | Python regular expressions; text files under 2 MB; at most 100 matches, each cut to 200 characters |
| `write_file(path, content)` | makes folders as needed; adds a final newline if missing |
| `edit_file(path, old, new)` | `old` must appear exactly once (a Windows-line-ending file is matched too); if it isn't found, says the nearest line |
| `run(command, timeout)` | 120 s by default, at most 900 s |
| `run_tests()` | the `--test` command, 900 s (`--test-timeout`); shows the last 8,000 characters |
| Kepler, Orion, Hermes | `look`, `calc`, `plan_deliveries`, `home_decision`: Phaethon's own tools, when the Phaethon repo is in the next folder (and Orion and Hermes next to it, for theirs) |

Every path must resolve (after links) inside the copy; nothing inside `.git` can be read or written. A tool's
answer is cut to 16,000 characters (the first fifth and the end).

## The loop

- The system prompt: work in the copy, look before changing, smallest proper change, `edit_file` for
  changes, run things to check, run the tests before finishing, don't change tests to pass, use Python or
  `calc` for arithmetic, no background servers, then finish with a plain summary.
- One attempt: at most 40 tool-calling replies (`--steps`). A reply with no tool calls ends it. Running out
  of steps asks for a summary with no tools.
- Context: about 3 characters per token are allowed for (`(context − most − 6000) × 3` = 129,456 characters
  at the defaults). Over that, old tool answers (all but the last 8 messages, then 4, then 2) are cut to their
  first 500 characters, and old thinking is dropped. If the server still says it's too long, the allowance
  halves, up to 3 times.

## Attempts and the checker

1. The project is copied (all but `.git`) once per attempt, plus once for the before-check. Over 2 GB (not
   counting `.git`) is refused.
2. The test command runs once on the untouched copy ("before any change").
3. All attempts run at the same time, one thread each; the server batches them.
4. In each finished attempt, the project's own test files are put back: files matching `tests/*`, `test/*`,
   `*/tests/*`, `*/test/*`, `test_*.py`, `*_test.py`, `*_test.go`, `*.test.*`, `*.spec.*`, `spec/*`,
   `__tests__/*`, `conftest.py` (and the same in any folder). New test files stay. Then the test command runs.
5. The pick:
   - with tests: of the attempts that changed something and pass (exit code 0), the fewest changed lines
     (added + removed), then the lowest number. If none pass, nothing is picked.
   - without tests: one attempt that changed something is the pick. With several, the brain reads all of
     their diffs (12,000 characters each) and summaries and names one. If it can't, the smallest wins.
6. Saved in `runs/<date-time>/`: `report.md`, `best.patch`, `attempt-N.patch`, `attempt-N.jsonl` (the whole
   conversation). Applying copies each changed file in, unless the file in the project has changed since the
   run began (its SHA-256 differs), and those files are named.

## The boxes

| | bwrap | user | plain |
|---|---|---|---|
| Chosen when | `bwrap --unshare-all` works | running as root on Linux, with `useradd` | otherwise |
| Runs as | you, in new namespaces | `phaethon-run` (a system user, no password, no login shell) | you |
| Can change | the copy and its home folder | the copy, its home, `/tmp` | anything you can |
| Can read | everything but your home folder and `/workspace` (both hidden) | what other users may read (not `/root`) | anything you can |
| Internet | no | yes | yes |
| Asks first | no | no | yes |

All boxes: a new session (the whole process group is killed at the time limit, exit code 124); files written
at most 1 GB each (`ulimit -f`); in `user`, at most 512 processes (`ulimit -u`). The environment has only
`PATH`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TERM` and `TZ` from yours, plus `HOME` (the attempt's own),
`TMPDIR=/tmp`, `CI=1`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `PIP_NO_INPUT=1`,
`GIT_TERMINAL_PROMPT=0` and `NO_COLOR=1`. Output: 20,000 characters kept (the first fifth and the end). If the
box's user can't get into `runs/` (a folder above it is closed to others), the copies go in `/tmp/phaethon-code/`.
