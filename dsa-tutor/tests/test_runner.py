import sys
import time

import pytest

from dsa_tutor import lessons
from dsa_tutor.plan import Plan
from dsa_tutor.runner import run_cases, run_code
from fakes import OPTIMAL, SOLUTION, SPEC


def run(code, *args, **options):
    return run_code(code, "f", list(args), **options)


def test_returns_the_output():
    assert run("def f(a, b):\n    print('noise')\n    return a + b\n", 2, 3) == {"ok": True, "output": 5, "printed": "noise\n"}


def test_errors_are_reported():
    assert run("def f():\n    return 1 / 0\n") == {"ok": False, "error": "ZeroDivisionError: division by zero (line 2)"}
    assert "SystemExit" in run("def f():\n    raise SystemExit(3)\n")["error"]
    assert "crashed" in run("import os\ndef f():\n    os._exit(4)\n")["error"]
    assert "not a plain value" in run("def f():\n    return object()\n")["error"]


def test_endless_loop_is_stopped():
    started = time.monotonic()
    assert "Timed out" in run("def f():\n    while True: pass\n", timeout=1)["error"]
    assert time.monotonic() - started < 4


@pytest.mark.skipif(sys.platform != "linux", reason="memory limits are only reliable on Linux")
def test_memory_is_limited():
    assert "MemoryError" in run("def f():\n    return len([0] * 10**9)\n")["error"]


def test_runs_in_an_empty_temporary_folder_without_user_environment(monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "secret")
    result = run("import os\ndef f():\n    return [os.listdir(), os.environ.get('MY_TOKEN')]\n")
    assert sorted(result["output"][0]) == ["err", "out"] and result["output"][1] is None


def test_linked_lists_and_trees():
    reverse = ("def f(head):\n    previous = None\n    while head:\n"
               "        head.next, previous, head = previous, head, head.next\n    return previous\n")
    assert run(reverse, [1, 2, 3], param_kinds=["linked_list"], return_kind="linked_list")["output"] == [3, 2, 1]
    flip = ("def f(root):\n    if root:\n        root.left, root.right = f(root.right), f(root.left)\n    return root\n")
    assert run(flip, [1, 2, 3, None, 4], param_kinds=["tree"], return_kind="tree")["output"] == [1, 3, 2, None, None, 4]


def test_trace_shows_real_values():
    rows = run("def f(n):\n    total = 0\n    for i in range(n):\n        total += i\n    return total\n",
               3, trace=True)["rows"]
    assert [r["vars"]["total"] for r in rows if "i" in r["vars"]] == ["0", "0", "0", "1", "1", "3", "3", "3"]
    assert rows[-1]["returned"] == "3"


def test_long_trace_is_cut_but_the_code_still_finishes():
    result = run("def f():\n    n = 0\n    while n < 1000:\n        n += 1\n    return n\n", trace=True)
    assert result["truncated"] and len(result["rows"]) == 300 and result["output"] == 1000


def test_dry_run_table():
    plan = Plan(spec=SPEC, solution=SOLUTION)
    trace = run_code(OPTIMAL, "length_of_longest_substring", ["abcabcbb"], trace=True)
    table = lessons.dry_run(plan, trace)
    print(table)
    assert "| `s` |" not in table  # an input that never changes is listed once, above the table
    assert "**`{'a': 0}`**" in table
    assert "last_seen[" not in table and "def " not in table  # no code before step 7
    header, *rows = [line for line in table.splitlines() if line.startswith("|")]
    assert all(row.count("|") == header.count("|") for row in rows)


def test_dry_run_of_failing_code_says_so():
    plan = Plan(spec=SPEC, solution=SOLUTION)
    trace = run_code("def f(s):\n    x = 1\n    return x / 0\n", "f", ["a"], trace=True)
    assert "failed on this example" in lessons.dry_run(plan, trace)


def test_recursion_shows_the_call_depth():
    plan = Plan(spec=SPEC, solution=SOLUTION)
    trace = run_code("def f(n):\n    if n < 2:\n        return n\n    return f(n - 1) + f(n - 2)\n", "f", [3], trace=True)
    assert "f, depth 2" in lessons.dry_run(plan, trace)


def test_results_before_and_after_a_hang_or_crash_are_kept():
    code = "import os\ndef f(n):\n    while n == 1: pass\n    if n == 3: os._exit(1)\n    return n\n"
    results = run_cases(code, "f", [[0], [1], [2], [3], [4]], timeout=1)
    assert [r.get("output") for r in results] == [0, None, 2, None, 4]
    assert results[1]["timeout"] and "crashed" in results[3]["error"]


def test_cases_share_global_state_as_on_leetcode():
    code = "seen = []\ndef f(n):\n    seen.append(n)\n    return len(seen)\n"
    assert [r["output"] for r in run_cases(code, "f", [[1], [2]])] == [1, 2]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows uses a job object instead")
def test_memory_watcher_used_on_macos():
    code = "def f(n):\n    x = []\n    while n: x.append(bytearray(10**6))\n    return n\n"
    results = run_cases(code, "f", [[0], [1], [0]], watch_memory=True, memory_mb=300)
    assert [r.get("output") for r in results] == [0, None, 0] and "MemoryError" in results[1]["error"]


def test_sets_are_shown_in_a_fixed_order():
    rows = run("def f():\n    s = {'c', 'a', 'b'}\n    return 1\n", trace=True)["rows"]
    assert rows[-1]["vars"]["s"] == "{'a', 'b', 'c'}"
