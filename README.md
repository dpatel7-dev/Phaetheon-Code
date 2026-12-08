# Phaethon Code

Phaethon Code is Hyperion's coding model. Give it a project and a task ("the total is wrong when a discount
code is used: fix it", "add a dark mode toggle"), and it works the way a careful programmer does: it reads the
code, makes a change, runs it, reads the errors, and fixes them. Then **your own tests decide** whether the
change is any good, and you see exactly what it changed before anything touches your project.

What a run looks like (shortened):

```
$ python3 coder.py --project examples/shop --test "python3 -m unittest -q" --attempts 3 "make the tests pass"
Phaethon Code · brain: Qwen/Qwen3.8-27B (http://127.0.0.1:8000/v1)
  commands run in a separate user (phaethon-run): only the work folder and /tmp can change, your logins can't be read
  project: /workspace/Phaetheon-Code/examples/shop   tests: python3 -m unittest -q
  3 attempts at once
Running the tests once before any change...
  before any change, the tests fail (exit code 1, 0 s)
[1] read_file cart.py
[2] list_files
[3] read_file test_cart.py
...
Checking each attempt with the tests (with your test files put back as they were)...
  attempt 1: passed · 1 file, +9 -6
  attempt 2: passed · 1 file, +14 -9
  attempt 3: did not pass (exit code 1) · 1 file, +4 -2
The pick: attempt 1 (it passes the tests and changes the fewest lines of the 2 that pass)
```

## What it is (honestly)

- **The brain is Qwen3.8-27B**, the strongest open coding model that fits on one rented GPU. It's free to
  use and build on (Apache-2.0 licence). On coding tests, people compare it with last year's Claude Opus.
  It isn't today's Claude or Gemini, and it isn't as good at general knowledge and hard reasoning as it is
  at code.
- **What makes it better than the brain on its own** is the rest of Phaethon Code:
  - **Hands:** it can read, search and edit files, and run commands, instead of guessing.
  - **A box:** its commands run somewhere they can't hurt your computer or read your logins.
  - **A checker:** it makes several attempts at once and keeps one that passes your tests. A change that
    "passes" by editing your tests doesn't count, because your test files are put back before checking.
- **It runs on a GPU, not on the Arty.** A 27-billion-weight model needs a GPU with 80 GB of memory. On
  Hyperion's board it would take hours per word. Phaethon (the small one) is still the version that runs on
  Hyperion.
- **It works with the rest of Hyperion.** If the Phaethon repo is in the folder next to this one, it can
  use Kepler's exact calculator, Orion's delivery planner and Hermes's heating pilot as tools.

## What you need

- A RunPod pod with an **A100 80 GB** or an **H100 80 GB**, and a **Volume Disk of 100 GB**. The model is
  about 58 GB, and the program that runs it is about 12 GB.
- Money for the time it's on: the A100 SXM is about $2.19 an hour, and it charges until you stop it. Use a
  separate pod from your training pod, so the two don't fight over the GPU or the disk.

## Step by step

1. **Make the pod.** On runpod.io: **Pods**, then **Deploy**. Pick **A100 SXM** (or H100) and the
   **PyTorch** template. Click **Edit Template** and set **Volume Disk** to **100 GB**, then **Deploy**.
   When it's running, click **Connect**, then **Start Web Terminal** (or open **Jupyter** and choose
   **Terminal**).

2. **Get Phaethon Code** (and Phaethon, for Hyperion's other models as tools):
   ```
   cd /workspace
   git clone https://github.com/dpatel7-dev/Phaetheon-Code
   git clone https://github.com/dpatel7-dev/Phaethon
   cd Phaetheon-Code
   ```

3. **Start the brain:**
   ```
   bash serve.sh
   ```
   The first time, it installs vLLM (5-10 minutes) and downloads the model (10-20 minutes). It shows the
   latest thing it's doing, and says **The brain is ready** when it is. It keeps running in the background,
   even if you close the terminal. Next time on the same pod it starts in a few minutes.

4. **Check it:**
   ```
   python3 coder.py --check
   ```
   You should see the brain say "ready", and which box commands run in. On a pod, that's a separate user
   that can't read your logins.

5. **Try it on the example** (a little shop with three bugs that its tests find):
   ```
   python3 coder.py --project examples/shop --test "python3 -m unittest -q" --attempts 3 "make the tests pass"
   ```
   It shows the change it picked and asks whether to put it into the project. To put the example back as it
   was afterwards: `git checkout examples`.

6. **Use it on your own project.** Get the project onto the pod, then give it a task:
   ```
   git clone https://github.com/dpatel7-dev/YOUR-PROJECT /workspace/YOUR-PROJECT
   python3 coder.py --project /workspace/YOUR-PROJECT --test "THE COMMAND THAT RUNS ITS TESTS" "WHAT YOU WANT DONE"
   ```
   - The test command is whatever runs the project's tests, like `python3 -m pytest -q` or `npm test`.
   - With no tests, leave `--test` out. With several attempts, the brain then reads them all and picks one.
   - For a hard task, use `--attempts 4`. They run at the same time, so it isn't 4 times slower.

7. **Or talk to it.** Leave the task out and it keeps working on one copy, as long as you like:
   ```
   python3 coder.py --project /workspace/YOUR-PROJECT --test "python3 -m pytest -q"
   ```
   Type what you want. Use `/diff` to see its changes so far, `/test` to run the tests, `/apply` to put the
   changes into your project, `/new` to start over and `/quit` to finish.

8. **Send the changes to GitHub,** on a new branch, so you can look at them in a pull request first:
   ```
   cd /workspace/YOUR-PROJECT
   git checkout -b phaethon-change
   git add -A
   git commit -m "What the change does"
   git push -u origin phaethon-change
   ```
   If git asks for a password, it means a token. Make one on GitHub: **Settings**, **Developer settings**,
   **Personal access tokens**, **Fine-grained tokens**. Give it only this one repository, with
   **Contents: Read and write**.

9. **Stop paying when you're done:**
   ```
   bash serve.sh stop
   ```
   Then on RunPod, **Stop** the pod (it then only charges for the disk) or **Terminate** it (everything on
   it is deleted, and next time it downloads the model again).

**Phaethon-Code-Nyx, without a pod.** Nyx's Phaethon Code learned from its own fixes that passed their tests.
Once it's on RunPod's API (hyperion-model-training's `serve/README.md`, part 3), use it from your own computer,
paying only for the seconds it works:
```
export RUNPOD_API_KEY=your-api-key
python3 coder.py --runpod CODE_ENDPOINT_ID --project examples/shop --test "python3 -m unittest -q" "make the tests pass"
```

## How it keeps your things safe

- **It works on copies.** Every attempt gets its own copy of your project, in `runs/`. Your project only
  changes when you say yes (or pass `--apply`). Even then, it won't write over a file you changed yourself
  while it was working.
- **Its commands run in a box.** It picks the safest box the computer allows:

  | Box | Where | What commands can do |
  |---|---|---|
  | `bwrap` | Linux with bubblewrap working | Change only the work folder. No internet. Your home folder and `/workspace` are hidden. |
  | `user` | a RunPod pod (or anywhere it runs as root) | Run as a separate user with no password. They can change only the work folder and `/tmp`, and can't read root's files (where your Hugging Face and GitHub logins are). They can use the internet. |
  | `plain` | anywhere else | Run as you, so it **asks you before each command**. |

  Every command also gets a time limit, a limit on the size of files it writes, and an environment with no
  tokens or keys in it.
- **The brain is only reachable from the pod.** `serve.sh` listens on 127.0.0.1, so nobody else on the
  internet can use your GPU.
- **Your tests can't be gamed.** Before checking, your test files are put back as they were. Files like
  `tests/...`, `test_*.py`, `*.test.js` and `*.spec.ts` count as tests. New test files it writes stay,
  because they're its own. Use `--protect none` when the task is to change the tests.

## Options

| Option | What it does |
|---|---|
| `--project DIR` | the project (default: this folder) |
| `--test "CMD"` | the command that runs the project's tests (exit code 0 = they pass) |
| `--attempts N` | attempts at once, 1-16 (default 1) |
| `--steps N` | the most tool calls one attempt makes (default 40) |
| `--apply` | put the winner into the project without asking |
| `--effort low/medium/high/xhigh` | how long it thinks before each step (lower is faster) |
| `--protect PATTERNS` | which files count as tests (`tests`, `none`, or your own, like `spec/*,*_check.py`) |
| `--sandbox auto/bwrap/user/plain` | choose the box yourself |
| `--ask` / `--yes` | ask before every command / never ask |
| `--runpod ENDPOINT` | the brain on RunPod's API (a vLLM endpoint; the key from `RUNPOD_API_KEY`, or `--key`) |
| `--brain URL`, `--model NAME` | another brain: anything that speaks the OpenAI chat API (Ollama, llama.cpp, SGLang, a hosted API). Put an API key in `PHAETHON_BRAIN_KEY`. |
| `--context N` | the brain's context length in tokens (default 65536, the same as `serve.sh`) |
| `--no-before`, `--no-family` | skip the test run before starting / leave out Kepler, Orion and Hermes |

## The files

- `coder.py`: the command
- `serve.sh`: starts, stops and shows the brain (vLLM with Qwen3.8-27B)
- `phaethon_code/brain.py`: talking to the brain, and reading its tool calls
- `phaethon_code/tools.py`: its hands: list, read, search, write, edit, run, run the tests
- `phaethon_code/sandbox.py`: the boxes commands run in
- `phaethon_code/workspace.py`: copies, changes, patches, putting test files back, applying
- `phaethon_code/agent.py`: the loop of thinking and tool calls
- `phaethon_code/attempts.py`: several attempts at once, checking them, picking one, the report
- `examples/shop/`: a small project with bugs, to try it on
- `SPEC.md`: the exact numbers

Run the tests (they use a pretend brain, so no GPU needed): `python3 -m unittest discover -s tests -v`
