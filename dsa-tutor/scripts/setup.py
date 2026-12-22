"""One-time setup. After it, DSA Tutor needs the internet only if you turn on Gemini."""
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsa_tutor import hardware  # noqa: E402
from dsa_tutor.db import Database  # noqa: E402

VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
LOCAL = "http://localhost:11434/api/tags"


def confirm(question):
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def tag_size(model):
    """Download size in bytes. None means the tag does not exist. Raises OSError if it cannot check."""
    name, _, tag = model.partition(":")
    request = urllib.request.Request(
        f"https://registry.ollama.ai/v2/library/{name}/manifests/{tag}",
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return sum(layer["size"] for layer in json.load(response)["layers"])
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    except (ValueError, KeyError) as exc:
        raise OSError(f"unexpected reply from the model library: {exc}") from exc


def installed_models():
    """Names of installed models, or None if Ollama is not running."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(LOCAL, timeout=5) as response:
            return [m["name"] for m in json.load(response).get("models") or []]
    except (OSError, ValueError):
        return None


def choose_model(suggested):
    tags = [tag for _, tag in reversed(hardware.MODELS)]
    print("\nModels:")
    for number, (minimum, tag) in enumerate(reversed(hardware.MODELS), 1):
        print(f"  {number}. {tag} (needs about {minimum} GB){'  <- suggested' if tag == suggested else ''}")
    try:
        answer = input("Choose 1-3, or press Enter for the suggested one: ").strip()
    except EOFError:
        answer = ""
    return tags[int(answer) - 1] if answer in ("1", "2", "3") else suggested


def main():
    if sys.version_info < (3, 10):
        sys.exit("DSA Tutor needs Python 3.10 or newer. Install it from https://www.python.org/downloads/")

    print("1. Your computer")
    info = hardware.detect()
    print(f"   OS: {info['os']} ({info['arch']})\n   Python: {info['python']}\n   RAM: {info['ram_gb']} GB")
    if info["apple_silicon"]:
        print("   GPU: Apple Silicon (shares the RAM)")
    else:
        print(f"   GPU memory: {info['vram_gb']} GB" if info["vram_gb"] else "   GPU: no dedicated graphics card detected (built-in graphics do not help much), so replies will be slower")

    print("\n2. Python packages (into .venv, nothing is installed system-wide)")
    if not PYTHON.exists():
        venv.create(VENV, with_pip=True)
    if subprocess.run([PYTHON, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                       "-r", ROOT / "requirements.txt"]).returncode:
        sys.exit("The packages could not be installed. Check your internet connection and run setup again.")
    print("   Done")

    print("\n3. Ollama")
    installed = installed_models()
    if installed is None:
        if shutil.which("ollama"):
            sys.exit("   Ollama is installed but not running. Run this in another terminal, then run setup again:\n\n"
                     "   ollama serve")
        sys.exit("   Ollama is not installed. Get it from https://ollama.com/download, open it, then run setup again.")
    print("   Running")

    print("\n4. Model")
    model = choose_model(info["suggested_model"])
    minimum = next(size for size, tag in hardware.MODELS if tag == model)
    if not info["apple_silicon"] and info["vram_gb"] < minimum * hardware.SLACK:
        print(f"   {model} will not fit fully in GPU memory. It should still run, but slowly. "
              "A smaller model is faster.")
    if model not in installed:
        print(f"   Checking that {model} exists...")
        try:
            size = tag_size(model)
        except OSError as exc:
            sys.exit(f"   Could not check the model library: {exc}\n   Nothing was downloaded. "
                     "Check your internet connection and run setup again.")
        if size is None:
            sys.exit(f"   {model} does not exist in the Ollama library, so nothing was downloaded.\n"
                     "   Install another model with 'ollama pull <name>' and choose it in Settings.")
        if not confirm(f"   Download {model}? It is {size / 1e9:.1f} GB."):
            sys.exit(f"   Nothing was downloaded. To get it later, run:\n\n   ollama pull {model}")
        if not shutil.which("ollama"):
            sys.exit(f"   The ollama command was not found. Run this in a terminal that has it:\n\n   ollama pull {model}")
        if subprocess.run(["ollama", "pull", model]).returncode:
            sys.exit("   The download failed. Run setup again to continue it.")
    Database().set_setting("model", model)
    print(f"   {model} is ready")
    start = "start.bat" if os.name == "nt" else "./start.sh"
    print(f"\nSetup is complete. You no longer need the internet. Start the app with:\n\n   {start}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nSetup was stopped. You can run it again.")
