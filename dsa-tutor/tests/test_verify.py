import copy
import json

import pytest

from dsa_tutor.plan import Example, Solution, Spec, Tools
from dsa_tutor.verify import check_tools, grade, in_statement, matches, report_for_model, verify
from fakes import SOLUTION, SPEC

TWO_SUM = """Two Sum
Given an array of integers nums and an integer target, return indices of the two numbers that add up to target.
You may assume that each input would have exactly one solution. You can return the answer in any order.
Example 1: Input: nums = [2,7,11,15], target = 9 Output: [0,1]
Example 2: Input: nums = [3,2,4], target = 6 Output: [1,2]"""


def example(args, expected, real=True):
    return {"args_json": json.dumps(args), "expected_json": json.dumps(expected), "from_statement": real}


def make(params, examples, inputs, brute, optimal, comparison="exact"):
    spec = Spec(**{**SPEC, "function_name": "f", "params": [{"name": p, "kind": "json"} for p in params],
                   "examples": examples, "test_inputs_json": [json.dumps(i) for i in inputs], "comparison": comparison})
    raw = copy.deepcopy(SOLUTION)
    raw["brute_force"]["code"], raw["optimal"]["code"] = brute, optimal
    return spec, Solution(**raw)


SUM_BRUTE = """def f(nums, target):
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            if nums[i] + nums[j] == target:
                return [i, j]
"""
SUM_FAST = """def f(nums, target):
    seen = {}
    for i, n in enumerate(nums):
        if target - n in seen:
            return [i, seen[target - n]]
        seen[n] = i
"""
SUM_TOOLS = Tools(
    generator_code="def generate_input(rng):\n    n = [rng.randint(-4, 6) for _ in range(rng.randint(2, 6))]\n"
                   "    return [n, sum(rng.sample(n, 2))]\n",
    checker_code="def is_valid_input(nums, target):\n    pairs = [1 for i in range(len(nums)) for j in range(i) "
                 "if nums[i] + nums[j] == target]\n    return len(pairs) == 1\n")


def two_sum(fast=SUM_FAST, comparison="any_order"):
    return make(["nums", "target"], [example([[2, 7, 11, 15], 9], [0, 1]), example([[3, 2, 4], 6], [1, 2])],
                [[[3, 3], 6]], SUM_BRUTE, fast, comparison)


def test_two_sum():
    spec, solution = two_sum()
    assert check_tools(SUM_TOOLS, spec) is None
    report = verify(spec, solution, SUM_TOOLS)
    assert report["status"] == "passed" and report["examples"] == 2 and report["compared"] >= 10


def test_two_sum_that_uses_a_number_twice():
    spec, solution = two_sum(SUM_FAST.replace("        seen[n] = i\n", "").replace("        if", "        seen[n] = i\n        if"))
    report = verify(spec, solution, SUM_TOOLS)
    assert report["status"] == "unverified" and report["failed"]
    assert report["case"]["input"] == {"nums": [3, 2, 4], "target": 6} and report["case"]["expected"] == "[1, 2]"
    assert "Correct answer: [1, 2]" in report_for_model(report)


COIN_BRUTE = """def f(coins, amount):
    if amount == 0: return 0
    best = -1
    for c in coins:
        if c <= amount:
            r = f(coins, amount - c)
            if r >= 0 and (best < 0 or r + 1 < best): best = r + 1
    return best
"""
COIN_DP = """def f(coins, amount):
    dp = [0] + [amount + 1] * amount
    for a in range(1, amount + 1):
        for c in coins:
            if c <= a: dp[a] = min(dp[a], dp[a - c] + 1)
    return dp[amount] if dp[amount] <= amount else -1
"""
COIN_GREEDY = """def f(coins, amount):
    count = 0
    for c in sorted(coins, reverse=True):
        count += amount // c
        amount %= c
    return count if amount == 0 else -1
"""
COIN_TOOLS = Tools(
    generator_code="def generate_input(rng):\n    return [rng.sample(range(1, 8), rng.randint(1, 3)), rng.randint(0, 14)]\n",
    checker_code="def is_valid_input(coins, amount):\n    return len(coins) > 0 and min(coins) > 0 and amount >= 0\n")


@pytest.mark.parametrize("code, status", [(COIN_DP, "passed"), (COIN_GREEDY, "unverified")])
def test_coin_change_greedy_passes_the_example_but_not_the_random_inputs(code, status):
    spec, solution = make(["coins", "amount"], [example([[1, 2, 5], 11], 3), example([[2], 3], -1)],
                          [[[1], 0]], COIN_BRUTE, code)
    report = verify(spec, solution, COIN_TOOLS)
    assert report["status"] == status and report["examples"] == 2


def simple(brute="def f(n):\n    return n * 2\n", optimal="def f(n):\n    return n + n\n", examples=None,
           inputs=([1], [2], [3], [4]), **kw):
    return verify(*make(["n"], examples or [example([5], 10)], inputs, brute, optimal, **kw))


def test_slow_brute_force_on_an_example_is_not_a_failure(monkeypatch):
    import dsa_tutor.verify as v
    original = v.run_cases
    monkeypatch.setattr(v, "run_cases", lambda *a, **k: original(*a, **{**k, "timeout": 1}))
    report = simple(brute="def f(n):\n    while n == 5: pass\n    return n * 2\n")
    assert report["status"] == "passed"
    assert simple(optimal="def f(n):\n    while n == 5: pass\n    return n + n\n")["status"] == "unverified"


def test_made_up_example_is_never_trusted():
    spec, solution = make(["n"], [example([5], 11, real=False)], [[1], [2], [3]],
                          "def f(n):\n    return n * 2\n", "def f(n):\n    return n + n\n")
    report = verify(spec, solution)
    assert report["status"] == "passed" and report["examples"] == 0
    assert spec.examples[0].expected == 10
    assert any("same misunderstanding" in n for n in report["notes"])


def test_both_solutions_wrong_in_the_same_way_fail_on_the_real_example():
    assert simple(examples=[example([5], 11)])["failed"]


def test_inputs_that_both_solutions_reject_are_not_counted():
    bad = "def f(n):\n    if n < 4: raise ValueError\n    return n * 2\n"
    report = simple(brute=bad, optimal=bad.replace("n * 2", "n + n"))
    assert report["status"] == "unverified" and "Only 1 test inputs" in report["reason"]


def test_identical_solutions_prove_nothing():
    same = "def f(n):\n    return n * 2\n"
    report = simple(brute=same, optimal=same + "# a comment\n")
    assert report["status"] == "unverified" and "same code" in report_for_model(report)


def test_several_valid_answers_are_unverified_but_not_retried():
    report = simple(optimal="def f(n):\n    return n * 2 if n > 3 else 0\n", comparison="any_valid")
    assert report["status"] == "unverified" and report["case"] and report_for_model(report) is None


@pytest.mark.parametrize("args, expected, found", [
    ([[2, 7, 11, 15], 9], [0, 1], True), ([[3, 2, 4], 6], [1, 2], True),
    ([[2, 7, 11, 15], 9], [1, 0], False), ([[2, 7, 11], 9], [0, 1], False), ([[1, 2], 3], [0, 1], False)])
def test_examples_must_really_be_in_the_statement(args, expected, found):
    assert in_statement(Example(**example(args, expected)), TWO_SUM) is found


def test_examples_with_curly_brackets_and_empty_values():
    assert in_statement(Example(**example([[1, 2], ""], [])), "arr[] = {1, 2}, s = \"\" Output: []")


def test_examples_made_of_punctuation():
    text = 'Input: s = "([)]" Output: false'
    assert in_statement(Example(**example(["([)]"], False)), text)
    assert not in_statement(Example(**example(["(]"], False)), text)


def test_comparisons():
    assert matches([[2, 1], [3]], [[3], [1, 2]], "any_order_nested")
    assert not matches([[2, 1], [3]], [[3], [1, 2]], "any_order")
    assert matches(0.1 + 0.2, 0.3) and not matches(None, 0.0)


@pytest.mark.parametrize("changes, message", [
    ({"generator_code": "def generate_input(rng):\n    return [1]\n"}, "must return a list with 2"),
    ({"generator_code": "def generate_input(rng):\n    return oops\n"}, "NameError"),
    ({"checker_code": "def is_valid_input(nums, target):\n    return False\n"}, "own example"),
    ({"checker_code": "def is_valid_input(nums, target):\n    return len(nums) in (3, 4) and nums[0] in (2, 3) and target in (6, 9)\n"}, "accepted only")])
def test_bad_tools_are_explained(changes, message):
    assert message in check_tools(SUM_TOOLS.model_copy(update=changes), two_sum()[0])


def test_a_global_dictionary_is_caught():
    """qwen3.5:9b really wrote this. Every single call works, but the second one uses old data."""
    leaky = "seen = {}\n" + SUM_FAST.replace("    seen = {}\n", "")
    report = verify(*two_sum(leaky), SUM_TOOLS)
    assert report["status"] == "unverified" and "keeps data between calls" in report["case"]["problem"]
    spec, solution = two_sum()
    cases = verify(spec, solution, SUM_TOOLS)["cases"]
    result = grade(spec, cases, leaky)
    assert result["status"] == "failed" and "inside the function" in result["case"]["note"]
    assert "case" in grade(spec, cases, "def f(nums, target):\n    return []\n") \
        and grade(spec, cases, "def f(nums, target):\n    return []\n")["case"]["note"] == ""
