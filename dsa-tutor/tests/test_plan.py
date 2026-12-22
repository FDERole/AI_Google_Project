import asyncio
import json
import re

import pytest

from dsa_tutor import hardware, lessons, plan
from dsa_tutor.harness import steps_in
from dsa_tutor.ollama import Ollama, OllamaError
from dsa_tutor.plan import Example, Optimal, Plan, Solution, Spec, align_steps, extract_json, make_plan, ollama_schema, parse_value
from fakes import OPTIMAL, SOLUTION, SPEC, STATEMENT, FakeOllama, solution, spec


NO_STEPS = re.sub(r"Step \d: ", "", OPTIMAL)


def plan_and_report(fake):
    async def go():
        client = Ollama(fake.transport)
        try:
            return await make_plan(STATEMENT, lambda m, s: client.chat("m", m, schema=s))
        finally:
            await client.close()
    return asyncio.run(go())


def plan_with(fake):
    return plan_and_report(fake)[0]


def test_schema_has_no_references():
    text = json.dumps([ollama_schema(Spec), ollama_schema(Solution)])
    assert "$ref" not in text and "$defs" not in text


def test_json_is_found_inside_noise():
    assert extract_json('<think>{"a": 0}</think>Here:\n```json\n{"a": 1}\n```') == {"a": 1}


def test_python_literals_are_accepted():
    assert parse_value("[(1, 2), None, True]") == [[1, 2], None, True]
    with pytest.raises(ValueError):
        parse_value("[1, 2")


@pytest.mark.parametrize("bad, message", [
    (spec(examples=[]), "examples"),
    (spec(examples=[{"args_json": '["a", 1]', "expected_json": "1", "from_statement": True}]), "2 arguments"),
    (spec(examples=[{"args_json": '["a', "expected_json": "1", "from_statement": True}]), "not valid JSON"),
    (spec(test_inputs_json=["5"]), "test_inputs_json item 1"),
    (spec(function_name="a b"), "function name"),
    ('{"title": "x"', "JSON"),
])
def test_bad_spec_is_sent_back_and_fixed(bad, message):
    fake = FakeOllama(specs=[bad, SPEC])
    assert plan_with(fake).spec.title == SPEC["title"]
    retry = fake.requests[1]["messages"]
    assert message in retry[-1]["content"]


@pytest.mark.parametrize("code, message", [
    ("def length_of_longest_substring(s:\n", "not valid Python"),
    ("def other(s):\n    return 0\n", "must define"),
    ("def length_of_longest_substring(s, k):\n    return 0\n", "must take 1"),
    (NO_STEPS, "no comments such as"),
])
def test_bad_code_is_sent_back_and_fixed(code, message):
    fake = FakeOllama(solutions=[solution(code=code), SOLUTION])
    assert plan_with(fake).solution.optimal.code == OPTIMAL
    assert message in fake.requests[3]["messages"][-1]["content"]


def test_missing_step_comment_does_not_fail_the_lesson():
    code = NO_STEPS
    fake = FakeOllama(solutions=[solution(code=code)])
    assert plan_with(fake).solution.optimal.code == code
    assert len(fake.requests) == 4  # problem, tools, and only two tries, because the tests passed


def test_flawed_but_usable_reply_beats_a_later_broken_one():
    code = NO_STEPS
    assert plan_with(FakeOllama(solutions=[solution(code=code), "broken"])).solution.optimal.code == code


def test_failing_tests_are_sent_back_and_fixed():
    wrong = solution(code=OPTIMAL.replace(">= left", ">= 0"))  # forgets that the window has moved
    fake = FakeOllama(solutions=[wrong, SOLUTION])
    plan, report = plan_and_report(fake)
    sent = fake.requests[3]["messages"][-1]["content"]
    assert "different answers on a test input" in sent and "Your optimal code gave" in sent
    assert report["status"] == "passed" and report["tries"] == 2 and plan.solution.optimal.code == OPTIMAL


def test_a_passing_reply_beats_a_later_failing_one():
    flawed = solution(code=NO_STEPS)
    wrong = solution(code=OPTIMAL.replace("return best", "return 0"))
    plan, report = plan_and_report(FakeOllama(solutions=[flawed, wrong]))
    assert report["status"] == "passed"


def test_bad_test_tools_do_not_stop_the_lesson():
    plan, report = plan_and_report(FakeOllama(tools=["nonsense"]))
    assert report["status"] == "passed" and any("Random inputs" in n for n in report["notes"])


def test_code_fences_and_numbering_are_removed():
    plan = plan_with(FakeOllama(solutions=[solution(
        code=f"```python\n{OPTIMAL}```", steps=["1. First", "Step 2: Second", "3) Third", "Fourth"])]))
    assert plan.solution.optimal.code == OPTIMAL
    assert plan.solution.optimal.steps == ["First", "Second", "Third", "Fourth"]


def test_think_option_is_dropped_if_the_model_does_not_support_it():
    fake = FakeOllama()
    original = fake.handle

    def handle(request):
        import httpx
        if b'"think"' in request.content:
            return httpx.Response(400, json={"error": '"m" does not support thinking'})
        return original(request)
    fake.handle = handle
    assert plan_with(fake).spec.title


def test_stream_that_stops_early_is_an_error():
    import httpx

    async def go():
        client = Ollama(httpx.MockTransport(lambda r: httpx.Response(200, text='{"message":{"content":"hi"}}\n')))
        async for _ in client.chat("m", []):
            pass
    with pytest.raises(OllamaError, match="before finishing"):
        asyncio.run(go())


def test_code_blocks_join_back_to_the_same_code():
    blocks = lessons.code_blocks(OPTIMAL)
    assert "\n".join(text for _, text in blocks) == OPTIMAL.rstrip("\n")
    assert [step for step, _ in blocks] == [[], [1], [2], [3], [4]]


def test_node_classes_are_part_of_the_copied_code():
    plan = Plan(spec=spec(params=[{"name": "s", "kind": "linked_list"}]), solution=SOLUTION)
    assert lessons.full_code(plan).startswith("class ListNode")


def test_any_order_comparison():
    assert lessons.matches([2, 1], [1, 2], "any_order")
    assert not lessons.matches([2, 1], [1, 2], "exact")


@pytest.mark.parametrize("ram, vram, tag", [
    (7.7, 0, "qwen3.5:4b"), (15.4, 0, "qwen3.5:9b"), (15.4, 8, "qwen3.5:9b"), (23.4, 0, "qwen3.8:27b"),
    (15.4, 24, "qwen3.8:27b"), (3, 0, "qwen3.5:4b")])
def test_model_suggestion(ram, vram, tag):
    assert hardware.suggest(ram, vram) == tag


def test_common_small_mistakes_are_cleaned_up():
    reply = solution()
    reply["optimal"]["complexity"]["time"] = "O(n log(n)) because we sort first."
    reply["brute_force"]["code"] = reply["brute_force"]["code"].replace("    best = 0", "    # Step 1: start\n    best = 0")

    async def go():
        client = Ollama(FakeOllama(solutions=[reply]).transport)
        return await make_plan(STATEMENT + " Return them in any order.", lambda m, s: client.chat("m", m, schema=s))
    plan, _ = asyncio.run(go())
    assert plan.solution.optimal.complexity.time == "O(n log(n))"
    assert "# start" in plan.solution.brute_force.code and "Step 1" not in plan.solution.brute_force.code
    assert plan.spec.comparison == "any_order"


@pytest.mark.parametrize("line, steps", [
    ("    # Step 3: go", [3]), ("# Step 2 & 3: go", [2, 3]), ("# Steps 4-6", [4, 5, 6]), ("# step 1, 2 and 3", [1, 2, 3]),
    ("# Step 2 and Step 3", [2, 3]), ("# Step 2 - 3 is the limit", [2, 3]), ("x = 1  # Step 2", []), ("# Next step", [])])
def test_step_comments(line, steps):
    assert steps_in(line) == steps


def test_one_missing_step_number_does_not_cost_a_retry():
    plan, report = plan_and_report(FakeOllama(solutions=[solution(code=OPTIMAL.replace("# Step 3: ", "# "))]))
    assert report["tries"] == 1


def test_steps_and_code_numbers_that_differ_are_aligned():
    """From a real qwen3.5:9b reply: six steps, but the code's numbers mean something else."""
    code = ("def f(s):\n    # Step 1: set up\n    left = 0\n    # Step 2 & 3: iterate\n    for c in s:\n"
            "        # Step 5: shrink the window\n        left += 1\n    return left\n")
    optimal = Optimal(steps=["a", "b", "c", "d", "e", "f"], code=code, complexity=SOLUTION["optimal"]["complexity"])
    align_steps(optimal)
    assert optimal.steps == ["Set up", "Iterate", "Shrink the window"]
    assert [s for s, _ in lessons.code_blocks(optimal.code)] == [[], [1], [2], [3]]
    before = optimal.code
    align_steps(optimal)
    assert optimal.code == before


def test_combined_steps_are_all_shown():
    blocks = lessons.code_blocks(OPTIMAL.replace("# Step 2:", "# Step 2 & 3:"))
    assert blocks[2][0] == [2, 3]


COINS = """Coin Change. Return the fewest coins that make up amount, or -1.
Example 1: Input: coins = [1,2,5], amount = 11 Output: 3
Example 2: Input: coins = [2], amount = 3 Output: -1"""


def coin_spec(second):
    return spec(params=[{"name": "coins", "kind": "json"}, {"name": "amount", "kind": "json"}], test_inputs_json=["[[5], 3]"], examples=[
        {"args_json": "[[1,2,5], 11]", "expected_json": "3", "from_statement": True},
        {"args_json": second, "expected_json": "-1", "from_statement": True}])


def test_an_example_copied_without_its_brackets_is_asked_for_again():
    validate = plan.spec_validator(COINS)
    bad, good = validate(coin_spec("[2, 3]")), validate(coin_spec("[[2], 3]"))
    assert "1 of the examples" in bad.flaw and bad.error is None
    assert [e.args for e in bad.result.examples] == [[[1, 2, 5], 11]]
    assert good.flaw is None and good.rank > bad.rank


def test_a_repeated_mistake_gets_a_stronger_message():
    prompts = []

    async def chat(messages, _schema):
        prompts.append(messages[-1]["content"])
        yield "{}"

    def validate(_raw):
        return plan.Checked("x", error="wrong answer")

    asyncio.run(plan.ask(chat, "p", {}, validate, lambda *_: None, "Label"))
    assert ["in a different way" in p for p in prompts] == [False, False, True, True]


@pytest.mark.parametrize("name, leak, fine", [
    ("Sliding Window (variable size)", "Imagine sliding a window over it.", "Close the window."),
    ("Sliding window", "Slide the window. Windows that slide help.", "The window. Slide it."),
    ("Hash Map Lookup", "Use a hashmap here, or hash maps.", "Map each word."),
    ("Two pointers", "Move two moving pointers.", "Pick two numbers."),
    ("Frequency count", "A hash-map works.", "Count the letters."),
])
def test_other_forms_of_the_pattern_name_are_hidden(name, leak, fine):
    plan_ = Plan(spec=spec(), solution={**SOLUTION, "pattern": {**SOLUTION["pattern"], "name": name}})

    def shown(text, size):
        hider = lessons.Redactor(plan_, 1, "")
        return "".join(hider.feed(text[i:i + size]) for i in range(0, len(text), size)) + hider.finish()

    padding = " Some more text to fill the buffer." * 5
    for size in (1, 7, 500):
        assert not re.search(r"window|hash|pointers", shown(leak + padding, size), re.I), shown(leak, size)
        assert shown(fine + padding, size) == fine + padding


WRONG_BRUTE = {**SOLUTION["brute_force"], "code": "def length_of_longest_substring(s):\n    return 0\n"}


def test_only_a_wrong_brute_force_is_written_again():
    fake = FakeOllama(solutions=[{**SOLUTION, "brute_force": WRONG_BRUTE}])
    made, report = plan_and_report(fake)
    assert (report["status"], report["tries"]) == ("passed", 2)
    assert "return 0" not in made.solution.brute_force.code
    request = fake.requests[-1]["messages"]
    assert len(fake.requests) == 4 and "abcabcbb" in request[-1]["content"] and "return 0" not in str(request)


def test_a_brute_force_that_stays_wrong_is_unverified_after_three_retries():
    fake = FakeOllama(solutions=[{**SOLUTION, "brute_force": WRONG_BRUTE}], brutes=[WRONG_BRUTE])
    _, report = plan_and_report(fake)
    assert (report["status"], report["tries"], len(fake.requests)) == ("unverified", 4, 6)


def test_a_step_comment_on_two_lines_is_read_whole():
    code = ("def f(s):\n    # Step 1: set up.\n    # We start at the left.\n    left = 0\n"
            "    # Step 3: update the best by comparing\n    # the old value with the new one.\n    return left\n")
    optimal = Plan(spec=spec(), solution=solution(code=code, steps=["a", "b"])).solution.optimal
    align_steps(optimal)
    assert optimal.steps == ["Set up.", "Update the best by comparing the old value with the new one."]
    assert optimal.code == code.replace("Step 3", "Step 2")
