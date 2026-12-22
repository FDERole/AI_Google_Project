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


def run_code(code, function, args, **options):
    """Run once. Return {"ok": True, "output": ...} or {"ok": False, "error": ...}, plus "rows" when tracing."""
    return run_cases(code, function, [args], **options)[0]


def run_cases(code, function, cases, *, param_kinds=None, return_kind="json", trace=False, timeout=5.0,
              memory_mb=512, watch_memory=sys.platform == "darwin", max_stops=3):
    """Run the function on each list of arguments and return one result per case.

    A case that hangs or crashes gets an error, and the rest continue in a new process.
    After `max_stops` such cases the remaining ones are not run.
    """
    results, stops = [], 0
    while len(results) < len(cases):
        if stops == max_stops:
            error = "Not run, because earlier inputs hung or crashed"
            results += [{"ok": False, "error": error, "timeout": True}] * (len(cases) - len(results))
            break
        rest = cases[len(results):]
        done, stopped = _run_process(rest, timeout, {
            "code": code, "function": function, "trace": trace, "return_kind": return_kind, "memory_mb": memory_mb,
            "param_kinds": param_kinds or ["json"] * len(rest[0]), "cpu_seconds": int(timeout) + 1,
            "watch_memory": watch_memory})
        results += done
        if len(done) < len(rest):
            # The memory watcher reports its own result before it stops the process.
            if not (done and done[-1].get("error", "").startswith("MemoryError: used more")):
                results.append(stopped)
            stops += 1
    return results


def _run_process(cases, timeout, options):
    """Return the finished results, and an error for the case that was running when the process stopped."""
    job = json.dumps({**options, "cases": cases})
    # Only what Python needs to start: no tokens or keys from the user's shell.
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "LANG")}
    with tempfile.TemporaryDirectory(prefix="dsa-tutor-", ignore_cleanup_errors=True) as folder:
        # Output goes to files, not pipes, so the file-size limit also stops endless output.
        with open(Path(folder, "out"), "w+b") as out, open(Path(folder, "err"), "w+b") as err:
            process = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(HARNESS)], cwd=folder, env=env,
                                       stdin=subprocess.PIPE, stdout=out, stderr=err,
                                       start_new_session=os.name == "posix")
            stopped = None
            try:
                process.communicate(job.encode(), timeout=timeout)
            except subprocess.TimeoutExpired:
                stopped = {"ok": False, "error": f"Timed out after {timeout:g} seconds", "timeout": True}
            finally:
                _kill(process)
            out.seek(0)
            err.seek(0)
            results = []
            for line in out.read().splitlines()[:len(cases)]:
                try:
                    results.append(json.loads(line))
                except ValueError:
                    break  # the process stopped in the middle of a line
            if stopped is None:
                last = err.read()[-300:].decode(errors="replace").strip()
                stopped = {"ok": False, "error": f"The code crashed (exit code {process.returncode}). {last}".strip()}
            return results, stopped
