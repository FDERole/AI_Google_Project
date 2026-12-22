"""Run generated code in a separate process with a timeout, a temporary folder and memory limits.

This contains accidents (endless loops, runaway memory). It is not a security sandbox.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

HARNESS = Path(__file__).with_name("harness.py")


def _kill(process):
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)  # children too
        except OSError:
            pass  # already gone
    process.kill()
    process.wait()


def run_code(code, function, args, *, param_kinds=None, return_kind="json", trace=False,
             timeout=5.0, memory_mb=512):
    """Return {"ok": True, "output": ...} or {"ok": False, "error": ...}, plus "rows" when tracing."""
    job = json.dumps({"code": code, "function": function, "args": args, "trace": trace,
                      "param_kinds": param_kinds or ["json"] * len(args), "return_kind": return_kind,
                      "memory_mb": memory_mb, "cpu_seconds": int(timeout) + 1})
    # Only what Python needs to start: no tokens or keys from the user's shell.
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "LANG")}
    env["PYTHONIOENCODING"] = "utf-8"
    with tempfile.TemporaryDirectory(prefix="dsa-tutor-", ignore_cleanup_errors=True) as folder:
        # Output goes to files, not pipes, so the file-size limit also stops endless output.
        with open(Path(folder, "out"), "w+b") as out, open(Path(folder, "err"), "w+b") as err:
            process = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(HARNESS)], cwd=folder, env=env,
                                       stdin=subprocess.PIPE, stdout=out, stderr=err,
                                       start_new_session=os.name == "posix")
            try:
                process.communicate(job.encode(), timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"ok": False, "error": f"Timed out after {timeout:g} seconds"}
            finally:
                _kill(process)
            out.seek(0)
            err.seek(0)
            try:
                return json.loads(out.read())
            except ValueError:
                last = err.read()[-300:].decode(errors="replace").strip()
                return {"ok": False, "error": f"The code crashed (exit code {process.returncode}). {last}".strip()}
