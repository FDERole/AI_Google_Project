# DSA Tutor

A local web app that teaches you to solve data-structure and algorithm problems in Python. You paste a problem, and it
takes you from brute force to the best solution, one step at a time. It uses a model running in
[Ollama](https://ollama.com) on your own computer. After setup it needs no internet, account or API key. If you like, it can
use Google Gemini while you are online, and go back to Ollama when you are not.

## Set up (once, needs internet)

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer.
2. Install [Ollama](https://ollama.com/download) and open it.
3. Run setup in this folder.

   macOS or Linux:

   ```bash
   ./setup.sh
   ```

   Windows:

   ```bat
   setup.bat
   ```

Setup shows your hardware, installs the Python packages into `.venv`, and suggests a model. It checks that the model
exists and asks before it downloads anything.

| Memory (RAM or GPU) | Model | Download |
|---|---|---|
| 8 GB | `qwen3.5:4b` | about 3.3 GB |
| 16 GB | `qwen3.5:9b` | about 6.6 GB |
| 24 GB or more | `qwen3.8:27b` | about 18 GB |

A model runs much faster when it fits in the memory of a dedicated graphics card. Built-in graphics, such as Intel UHD,
share the computer's RAM and do not help much. Without a dedicated card, start with `qwen3.5:4b`, even with 16 GB.

## Start

macOS or Linux:

```bash
./start.sh
```

Windows:

```bat
start.bat
```

Your browser opens http://127.0.0.1:8765. Press Ctrl+C in the terminal to stop. Add `--port 9000` to use another port,
or `--no-browser` to stop the browser from opening.

## Use it

Paste the whole problem, with its examples and constraints. The app first prepares and tests a plan, which can take
several minutes without a dedicated graphics card. Then you get nine steps:

| Step | What happens |
|---|---|
| 1. Understand | The problem in simple words |
| 2. My idea | You explain your idea and get an honest review. Optional |
| 3. Brute force | The simple solution, and the work it wastes |
| 4. Pattern | The pattern, and the clues that point to it |
| 5. Optimal logic | The best solution in plain steps, without code |
| 6. Dry run | Every variable at every step, recorded while the real code runs |
| 7. Code pieces | Each block, why it exists, and its step from 5 |
| 8. Full code | The complete solution to copy |
| 9. Recall | You write it from memory and test it. Optional |

A step stays locked until you reach it. **Show full code now** jumps to step 8. **Explain more simply** and the
question box work in steps 1 to 8.

### What "Tests passed" means

The app runs a brute-force and an optimal solution before the lesson starts:

1. Both must give the right answer on every example found in your problem text. A brute force that is only too slow
   for an example is allowed.
2. Both must agree on small test inputs, and at least 3 inputs must be compared.

If a test fails, the model gets the failing case and up to 3 more tries. If it still fails, you see **Unverified** with
the reason. Press **Prepare again** to start over.

Passing is strong evidence, not proof. The same model writes both solutions, so both can misread the problem in the
same way. The tests check the answers, not whether the "best" solution really is the fastest. The explanations are
written by the model and are not tested.

### Results and retries

- **Solved myself:** your code passed in step 9 without help.
- **Needed hints:** it passed after a hint, feedback on failing code, or opening steps 3 to 8 during recall.
- **Only viewed the code:** you saw the full code and have not passed step 9 yet.

The first retry is due the day after you see the code. Each due retry that you solve without help moves the next one
to 3, then 7, then 21 days. Needing help starts again at 1 day. The home page lists what is due, and **History** shows
your weakest patterns.

## Change the model

Press the model name at the top right to choose any model installed in Ollama. To add one, go online and run, for
example:

```bash
ollama pull qwen3.5:4b
```

"Let the model think before it plans" can give better solutions, but takes much longer. Ollama's cloud models are not
listed, because they need the internet.

## Use Gemini when you are online (optional)

Gemini is off until you turn it on. It is much faster than a local model on a computer without a dedicated graphics card.

1. Copy your key from [Google AI Studio](https://aistudio.google.com/apikey).
2. Press the model name at the top right and tick **Use Gemini when there is internet**.
3. Paste the key and press **Save**. The app checks it before saving.

| Situation | What answers |
|---|---|
| Online | Gemini |
| No internet | Ollama. The model name shows "(offline)" |
| Internet lost while a lesson is being prepared | Ollama starts that lesson again |
| Key refused, or request limit reached | Nothing. You see the problem and the fix, and can turn Gemini off |

Your problem text, ideas, questions and code are sent to Google. On the free tier, Google may use them to improve its
products, so do not paste confidential code. Your key's limits are shown in Google AI Studio. If billing is on for your
key, requests can cost money.

The key is saved as plain text in `data/gemini-key.txt`. Do not share the `data` folder. **Remove saved key** deletes it.

## Check that it works offline

1. Do the setup and start the app once.
2. Turn off Wi-Fi and unplug any network cable.
3. Stop the app and Ollama, then start both again.
4. Reload the page. It should look the same, with your model's name at the top right.
5. Paste a problem you have not used before, and wait for step 1 and the test result.
6. Go to step 9, write a solution and press **Run tests**.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Ollama is not running" | Open the Ollama app, or run `ollama serve` in a terminal |
| "The model ... is not installed" | Go online and run the `ollama pull` command shown, or choose another model |
| "Port 8765 is already in use" | The app is probably already running. Open http://127.0.0.1:8765, or start with `--port 8766` |
| "Google did not accept the API key" | Copy the whole key again from Google AI Studio and paste it in Settings |
| "You have reached the request limit" | Wait a minute, choose another Gemini model, or turn Gemini off |
| Not enough memory | Close other apps or choose a smaller model |
| Very slow | Look at Memory in Task Manager: above about 90%, close other apps. Choose a smaller model and turn off thinking. `ollama ps` shows whether the GPU is used |
| Often "Unverified" | Paste the full problem with examples, press **Prepare again**, turn on thinking, or use a larger model |
| `Permission denied` on `./setup.sh` | Run `chmod +x setup.sh start.sh` |
| Setup fails with an `ensurepip` or `venv` error on Ubuntu or Debian | Run `sudo apt install python3-venv`, delete `.venv`, then run setup again |

## Safety and privacy

The app runs code written by the model, and your own code from step 9. Each run uses a separate process with a time
limit, a memory limit and a temporary folder. **This is not a full security sandbox:** the code can reach your files
and network with your permissions. The memory limit is strict on Linux. macOS and Windows use other methods, which have
not been tested on those systems yet.

The server listens on 127.0.0.1 only and refuses requests from other websites. The app sends nothing to the internet
unless you turn on Gemini.

Ollama is a separate program. When it starts, it tries to contact ollama.com for its cloud features and model
suggestions. It works without them. To turn this off, set the environment variable `OLLAMA_NO_CLOUD=1` before Ollama
starts.

Lessons, notes and results are in `data/tutor.db`. Copy that file while the app is stopped to back it up. To remove
everything, delete this folder, and run `ollama rm` with the model's name.

## Tests

The tests use a fake Ollama and a fake Gemini, so they need no model or key.

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

On Windows, use `.venv\Scripts\` in place of `.venv/bin/`.

| File | Contents |
|---|---|
| `dsa_tutor/plan.py` | Prompts for the plan, validation and retries |
| `dsa_tutor/verify.py` | Tests of the solutions, and of your own code |
| `dsa_tutor/runner.py`, `harness.py` | Running and tracing code in a separate process |
| `dsa_tutor/lessons.py` | The text and prompts of each step |
| `dsa_tutor/progress.py` | Results, retry dates and pattern names |
| `dsa_tutor/main.py`, `ollama.py`, `gemini.py`, `db.py` | The server, the model clients and the database |
