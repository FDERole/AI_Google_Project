# DSA Tutor

A local web app that teaches you to solve data-structure and algorithm problems, one step at a time. It uses a model
running in [Ollama](https://ollama.com) on your computer. After setup it needs no internet.

**Status: Phase 1.** Steps 1 to 8 work. Every solution is marked "Unverified", because full testing arrives in Phase 2.

## Set up (once, needs internet)

1. Install Python 3.10 or newer, and [Ollama](https://ollama.com/download). Open Ollama.
2. In this folder, run `./setup.sh` on macOS or Linux, or `setup.bat` on Windows.

Setup checks your hardware, installs the Python packages into `.venv`, and suggests a model. It asks before it
downloads one.

## Start

Run `./start.sh`, or `start.bat` on Windows. Then open http://127.0.0.1:8765. Lessons are saved in `data/tutor.db`.

## Generated code runs on your computer

The app runs code written by the model, in a separate process with a time limit and a temporary folder. Memory is
limited on Linux only for now. **This is not a security sandbox:** the code has the same access to your files and
network as you do.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

The tests use a fake Ollama, so they need no model.
