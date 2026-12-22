"""Runs one solution inside a separate process. Started by runner.py, never imported by the app.

Reads a job as JSON on stdin and writes a result as JSON on stdout.
"""
import io
import json
import os
import random
import re
import sys
import threading
import time

MAX_ROWS = 300
MAX_VALUE = 80
FILENAME = "<solution>"

NODE_CLASSES = {
    "linked_list": '''class ListNode:
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next
''',
    "tree": '''class TreeNode:
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right
''',
}


def limit_windows_memory(memory_mb):
    """Put this process in a job object with a memory limit. Its child processes die with it."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job, info = kernel.CreateJobObjectW(None, None), Extended()
    info.basic.flags = 0x200 | 0x2000  # JOB_MEMORY | KILL_ON_JOB_CLOSE
    info.job_memory = memory_mb * 1024 * 1024
    kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())


def watch_memory(memory_mb, out):
    """macOS ignores RLIMIT_AS, so a thread stops the process when it has used too much memory."""
    import resource
    unit = 1 if sys.platform == "darwin" else 1024

    def watch():
        while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit < memory_mb * 1024 * 1024:
            time.sleep(0.05)
        out.write(json.dumps({"ok": False, "error": f"MemoryError: used more than {memory_mb} MB"}) + "\n")
        out.flush()
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def limit_resources(memory_mb, cpu_seconds, watch, out):
    if os.name == "nt":
        try:
            limit_windows_memory(memory_mb)
        except (OSError, AttributeError):
            pass
        return
    import resource
    limits = [("RLIMIT_CPU", cpu_seconds), ("RLIMIT_FSIZE", 20 * 1024 * 1024), ("RLIMIT_CORE", 0)]
    if watch:
        watch_memory(memory_mb, out)
    else:
        limits.append(("RLIMIT_AS", memory_mb * 1024 * 1024))
    for name, value in limits:
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (AttributeError, ValueError, OSError):
            pass  # not supported here


class Prints(io.StringIO):
    """Collects print() output, but only the first part of it."""
    def write(self, text):
        if self.tell() < 10_000:
            super().write(text[:10_000])
        return len(text)


def to_nodes(value, kind, ns):
    if kind == "rng":
        return random.Random(value)
    if kind == "linked_list":
        head = None
        for item in reversed(value or []):
            head = ns["ListNode"](item, head)
        return head
    if kind == "tree":
        if not value or value[0] is None:
            return None
        items = iter(value)
        root = ns["TreeNode"](next(items))
        queue = [root]
        for node in queue:
            for side in ("left", "right"):
                item = next(items, None)
                if item is not None:
                    child = ns["TreeNode"](item)
                    setattr(node, side, child)
                    queue.append(child)
        return root
    return value


def from_nodes(value, kind):
    if kind == "linked_list":
        out = []
        while value is not None:
            if len(out) > 10_000:
                raise ValueError("the returned linked list has a cycle")
            out.append(value.val)
            value = value.next
        return out
    if kind == "tree":
        out, queue = [], [value]
        for node in queue:
            out.append(None if node is None else node.val)
            if node is not None:
                queue += [node.left, node.right]
            if len(out) > 10_000:
                raise ValueError("the returned tree has a cycle")
        while out and out[-1] is None:
            out.pop()
        return out
    return value


def jsonable(value):
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((jsonable(v) for v in value), key=repr)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(f"the function returned a {type(value).__name__}, which is not a plain value")


def show(value):
    name = type(value).__name__
    try:
        if name == "ListNode":
            seen = []
            while value is not None and len(seen) < 12:
                seen.append(repr(value.val))
                value = value.next
            text = " -> ".join(seen + (["..."] if value is not None else []))
        elif name == "TreeNode":
            text = f"node {value.val!r}"
        elif name in ("set", "frozenset") and value:
            text = "{" + ", ".join(sorted(map(repr, value))) + "}"  # a fixed order is easier to follow
        elif type(value).__repr__ is object.__repr__:
            text = f"{name}({', '.join(f'{k}={v!r}' for k, v in vars(value).items())})"
        else:
            text = repr(value)
    except Exception:
        text = name
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE - 3] + "..."


def steps_in(line):
    """Step numbers in a comment such as "# Step 3", "# Step 2 & 3" or "# Steps 4-6"."""
    match = re.match(r"\s*#\s*Steps?\s+(\d+(?:\s*(?:,|&|\+|/|and|to|-|\u2013)\s*(?:Step\s+)?\d+)*)", line, re.I)
    if not match:
        return []
    numbers = [int(n) for n in re.findall(r"\d+", match.group(1))]
    if len(numbers) == 2 and re.search(r"to|-|\u2013", match.group(1), re.I):
        return list(range(numbers[0], min(numbers[1], numbers[0] + 20) + 1))
    return numbers


class Tracer:
    """Records local variables after each line of the solution has really run."""

    def __init__(self, code):
        self.rows, self.truncated = [], False
        self.pending = {}  # frame -> line that is running now
        self.depth = {}
        self.steps, step = {}, None
        for number, line in enumerate(code.splitlines(), 1):
            if re.match(r"(def|class)\b", line):
                step = None  # a new top-level block starts outside any step
            if found := steps_in(line):
                step = ", ".join(map(str, found))
            self.steps[number] = step

    def record(self, frame, returned=None):
        line = self.pending.get(frame)
        if line is None:
            return
        if len(self.rows) >= MAX_ROWS:
            self.truncated = True
            return
        values = {name: show(value) for name, value in frame.f_locals.items()
                  if not name.startswith(("__", ".")) and not callable(value)}
        row = {"step": self.steps.get(line), "function": frame.f_code.co_name,
               "depth": self.depth.get(frame, 0), "vars": values}
        if returned is not None:
            row["returned"] = returned
        self.rows.append(row)

    def __call__(self, frame, event, arg):
        if frame.f_code.co_filename != FILENAME or frame.f_code.co_name.startswith("<"):
            return None
        if event == "call":
            self.depth[frame] = self.depth.get(frame.f_back, -1) + 1
            return self
        if event == "line":
            self.record(frame)
            self.pending[frame] = frame.f_lineno
        elif event == "return":
            self.record(frame, show(arg))
            self.pending.pop(frame, None)
            self.depth.pop(frame, None)
        return self


def explain(exc):
    """The error, with the line of the solution where it happened."""
    line, trace = None, exc.__traceback__
    while trace:
        if trace.tb_frame.f_code.co_filename == FILENAME:
            line = trace.tb_lineno
        trace = trace.tb_next
    return f"{type(exc).__name__}: {exc}"[:500] + (f" (line {line})" if line else "")


def load(job):
    """Define the solution once. All cases share it, as on LeetCode, so data kept between calls shows up."""
    ns = {"__name__": "solution"}
    kinds = [*job["param_kinds"], job["return_kind"]]
    for kind in dict.fromkeys(kinds):
        if kind in NODE_CLASSES:
            exec(NODE_CLASSES[kind], ns)
    exec(compile(job["code"], FILENAME, "exec"), ns)
    return ns


def run(job, ns, args):
    function = ns[job["function"]]
    args = [to_nodes(a, k, ns) for a, k in zip(args, job["param_kinds"])]
    tracer = Tracer(job["code"]) if job["trace"] else None
    result = {}
    try:
        sys.settrace(tracer)
        try:
            value = function(*args)
        finally:
            sys.settrace(None)
        result = {"ok": True, "output": jsonable(from_nodes(value, job["return_kind"]))}
    except Exception as exc:
        result = {"ok": False, "error": explain(exc)}
    if tracer:
        result["rows"], result["truncated"] = tracer.rows, tracer.truncated
    return result


def main():
    """Write one line per case as soon as it is done, so a later crash cannot lose earlier results."""
    job = json.loads(sys.stdin.read())
    out, sys.stdin = sys.stdout, io.StringIO()
    limit_resources(job["memory_mb"], job["cpu_seconds"], job["watch_memory"], out)
    ns = None
    for args in job["cases"]:
        sys.stdout = Prints()
        try:
            ns = ns or load(job)
            result = run(job, ns, args)
        except BaseException as exc:  # also SystemExit from the solution
            result = {"ok": False, "error": explain(exc)}
        if printed := sys.stdout.getvalue():
            result["printed"] = printed[:2000]
        out.write(json.dumps(result) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
