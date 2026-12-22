# DSA Tutor

A local web app that teaches you to solve data-structure and algorithm problems, one step at a time. It uses a model
running in [Ollama](https://ollama.com) on your computer. After setup it needs no internet.

**Status: Phase 3.** All nine steps, history and retries work. UI polish and the full README come in Phase 4.

## Set up (once, needs internet)

1. Install Python 3.10 or newer, and [Ollama](https://ollama.com/download). Open Ollama.
2. In this folder, run `./setup.sh` on macOS or Linux, or `setup.bat` on Windows.

Setup checks your hardware, installs the Python packages into `.venv`, and suggests a model. It asks before it
downloads one.

## Start

Run `./start.sh`, or `start.bat` on Windows. Then open http://127.0.0.1:8765. Lessons are saved in `data/tutor.db`.

## What "Tests passed" means

Before a lesson starts, the app runs a brute-force and an optimal solution:

1. Both must give the right answer on every example found in your problem text.
2. Both must agree on small random inputs, and at least 3 inputs must be compared.

If a test fails, the model gets the failing case and up to 3 more tries. If it still fails, you see "Unverified" with
the failing case. Passing is strong evidence, not proof: the same model writes both solutions, so paste the examples
with the problem.

## Results and retries

The app decides each result from what you did:

- **Solved myself:** your code passed in step 9 without help.
- **Needed hints:** it passed after a hint, feedback on failing code, or opening steps 3 to 8 during recall.
- **Only viewed the code:** you saw the full code and have not passed step 9 yet.

The first retry is due the day after you see the code. Each due retry that you solve without help moves the next one to
3, then 7, then 21 days. Needing help starts again at 1 day.

## Generated code runs on your computer

The app runs code written by the model, in a separate process with a time limit, a memory limit and a temporary folder.
**This is not a security sandbox:** the code has the same access to your files and network as you do. The memory limit
is strict on Linux. On macOS and Windows it uses other methods that have not been tested on those systems yet.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

The tests use a fake Ollama, so they need no model.
