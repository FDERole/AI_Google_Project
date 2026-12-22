"""Test the brute-force and optimal solutions by really running them."""
import ast
import json
import math
import re

from .runner import run_cases

RANDOM_INPUTS = 60
MIN_COMPARED = 3        # fewer comparisons than this prove too little
MAX_INPUT_CHARS = 400


def matches(output, expected, comparison="exact"):
    if comparison in ("any_order", "any_order_nested") and isinstance(output, list) and isinstance(expected, list):
        if comparison == "any_order_nested":
            output, expected = ([sorted(x, key=repr) if isinstance(x, list) else x for x in side]
                                for side in (output, expected))
        output, expected = sorted(output, key=repr), sorted(expected, key=repr)
    return _equal(output, expected)


def _equal(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(
            a, b, rel_tol=1e-6, abs_tol=1e-6)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_equal, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return a == b


def _tokens(text):
    """Words, numbers and list brackets, so that '[1, 2.50]' and '{1,2.5}' become the same."""
    found = re.findall(r"-?\d+(?:\.\d+)?|[^\W\d]+|[\[\]]", text.lower().replace("{", "[").replace("}", "]"))
    return [str(float(t)) if t[-1].isdigit() else t for t in found]


def in_statement(example, statement):
    """True if the example's input, followed by its answer, really appears in the problem text.

    The model says which examples it copied, but it can be wrong, so this checks.
    """
    text, position = _tokens(statement), 0
    for value in [*example.args, example.expected]:
        if isinstance(value, str) and value not in statement:
            return False
        wanted = _tokens(json.dumps(value, ensure_ascii=False))
        for start in range(position, len(text) - len(wanted) + 1):
            if text[start:start + len(wanted)] == wanted:
                position = start + len(wanted)
                break
        else:
            return False
    return True


def _run(code, function, cases, spec):
    return run_cases(code, function, cases, param_kinds=[p.kind for p in spec.params],
                     return_kind=spec.return_kind, timeout=10)


def valid_flags(checker, cases):
    """True, False or None (the checker itself failed) for each input."""
    results = run_cases(checker, "is_valid_input", cases)
    return [r["output"] if r["ok"] and isinstance(r["output"], bool) else None for r in results]


def random_inputs(generator, count):
    """Small random inputs from the model's generator. Fixed seeds, so results can be repeated."""
    results = run_cases(generator, "generate_input", [[seed] for seed in range(RANDOM_INPUTS)], param_kinds=["rng"])
    good = [r["output"] for r in results if r["ok"] and isinstance(r["output"], list) and len(r["output"]) == count]
    unique = {json.dumps(args): args for args in good}
    return [args for key, args in unique.items() if len(key) <= MAX_INPUT_CHARS]


def check_tools(tools, spec):
    """Problems with the model's input generator and validity checker, tested against the real examples."""
    inputs = random_inputs(tools.generator_code, len(spec.params))
    if len(inputs) < 5:
        first = run_cases(tools.generator_code, "generate_input", [[0]], param_kinds=["rng"])[0]
        detail = first.get("error") or f"it returned {json.dumps(first.get('output'))[:200]}"
        return (f"generate_input must return a list with {len(spec.params)} arguments, and different inputs for "
                f"different random numbers. For the first try: {detail}")
    for example, ok in zip(spec.examples, valid_flags(tools.checker_code, [e.args for e in spec.examples])):
        if example.from_statement and ok is not True:
            return f"is_valid_input must return True for the problem's own example {example.args_json}"
    accepted = sum(ok is True for ok in valid_flags(tools.checker_code, inputs))
    if accepted < 5:
        return f"is_valid_input accepted only {accepted} of the {len(inputs)} inputs made by generate_input"
    return None


def same_code(a, b):
    return ast.dump(ast.parse(a)) == ast.dump(ast.parse(b))


KEEPS_STATE = (" The same input works when it is the only call, so the code keeps data between calls. "
               "Create every variable inside the function.")


def _state_note(code, spec, args, result):
    """Explain a failure that only happens after earlier calls, for example because of a global dictionary."""
    alone = _run(code, spec.function_name, [args], spec)[0]
    same = alone["ok"] == result["ok"] and alone.get("output") == result.get("output")
    return KEEPS_STATE if alone["ok"] and not same else ""


def _describe(result):
    return result["error"] if not result["ok"] else json.dumps(result["output"], ensure_ascii=False)


def verify(spec, solution, tools=None):
    """Run every test and return a report. `status` is "passed" only if the tests ran and all passed.

    Corrects the answer of a made-up example (one not in the problem) when both solutions agree on another.
    """
    comparison = spec.comparison
    inputs = list(spec.test_inputs)
    if tools:
        inputs += random_inputs(tools.generator_code, len(spec.params))
        flags = valid_flags(tools.checker_code, inputs)
        inputs = [args for args, ok in zip(inputs, flags) if ok is not False]
    known = {json.dumps(e.args) for e in spec.examples}
    unique = {json.dumps(args): args for args in inputs}
    inputs = [args for key, args in unique.items() if key not in known]

    cases = [e.args for e in spec.examples] + inputs
    brute = _run(solution.brute_force.code, spec.function_name, cases, spec)
    optimal = _run(solution.optimal.code, spec.function_name, cases, spec)

    failure, unclear, notes = None, None, []
    trusted = []  # inputs with a known answer, used later to test the user's own code
    examples_passed = compared = 0
    for index, (args, b, o) in enumerate(zip(cases, brute, optimal)):
        example = spec.examples[index] if index < len(spec.examples) else None
        real = example is not None and example.from_statement
        problem = None
        if real:
            for label, result in (("optimal", o), ("brute-force", b)):
                if label == "brute-force" and result.get("timeout"):
                    continue  # slow is not wrong
                if not result["ok"]:
                    problem = f"The {label} solution failed on an example from the problem."
                elif not matches(result["output"], example.expected, comparison):
                    problem = f"The {label} solution gave a wrong answer on an example from the problem."
                if problem:
                    break
            examples_passed += problem is None
            trusted.append({"args": args, "expected": example.expected})
        elif not o["ok"] and not b["ok"] and not o.get("timeout"):
            continue  # both reject it, so it is probably not a valid input
        elif not o["ok"]:
            problem = "The optimal solution failed on a test input."
        elif b.get("timeout"):
            continue  # nothing to compare with
        elif not b["ok"]:
            problem = "The brute-force solution failed on a test input."
        elif not matches(o["output"], b["output"], comparison):
            problem = "The two solutions gave different answers on a test input."
        else:
            compared += example is None
            trusted.append({"args": args, "expected": b["output"]})
            if example is not None and not matches(o["output"], example.expected, comparison):
                example.expected_json = json.dumps(o["output"], ensure_ascii=False)
                notes.append("The model made up an example with a wrong answer. "
                             "It was replaced with the answer both solutions gave.")
        if problem:
            case = {"problem": problem, "input": {p.name: a for p, a in zip(spec.params, args)},
                    "expected": json.dumps(example.expected, ensure_ascii=False) if real else None,
                    "optimal": _describe(o), "brute_force": _describe(b)}
            if comparison == "any_valid" and o["ok"] and b["ok"]:
                unclear = unclear or case
            elif not failure:
                failure = case
                for label, code, result in (("optimal", solution.optimal.code, o),
                                            ("brute-force", solution.brute_force.code, b)):
                    if not result.get("timeout") and (note := _state_note(code, spec, args, result)):
                        case["problem"] += note.replace("the code", f"the {label} code")

    if not any(e.from_statement for e in spec.examples):
        notes.append("No example from your problem text could be checked, so both solutions may share the same "
                     "misunderstanding of the problem.")
    if not tools:
        notes.append("Random inputs could not be generated. Only the inputs written by the model were used.")

    reason = None
    if failure:
        reason = failure["problem"]
    elif same_code(solution.brute_force.code, solution.optimal.code):
        reason = "Both solutions are the same code, so comparing them proves nothing."
    elif unclear:
        reason = "This problem accepts several answers, and the two solutions gave different ones. " \
                 "The app cannot tell whether both are right."
    elif compared < MIN_COMPARED:
        reason = f"Only {compared} test inputs could be compared, which is too few."
    return {"status": "unverified" if reason else "passed", "reason": reason, "case": failure or unclear,
            "failed": failure is not None,
            # The optimal solution handled this case, so only the brute force needs to be written again.
            "brute_only": bool(failure) and failure["problem"].startswith("The brute-force"), "examples": examples_passed, "compared": compared, "notes": notes, "cases": trusted}


def report_for_model(report):
    """The failing case, written so that the model can fix it. None if a retry would not help."""
    if report["status"] == "passed" or not (report["failed"] or "same code" in report["reason"]):
        return None
    if not report["failed"]:
        return "both solutions are the same code. The brute force must be a simpler, slower method"
    case = report["case"]
    lines = [case["problem"], f"Input: {json.dumps(case['input'], ensure_ascii=False)}"]
    if case["expected"] is not None:
        lines.append(f"Correct answer: {case['expected']}")
    lines += [f"Your optimal code gave: {case['optimal']}", f"Your brute-force code gave: {case['brute_force']}",
              "Find out which code is wrong by working through this input, then correct it."]
    return "\n".join(lines)


def grade(spec, cases, code):
    """Test the user's own code on inputs with a known answer."""
    results = _run(code, spec.function_name, [c["args"] for c in cases], spec)
    passed, first = 0, None
    for case, result in zip(cases, results):
        if result["ok"] and matches(result["output"], case["expected"], spec.comparison):
            passed += 1
            continue
        # With several right answers, a different answer is not a mistake. An error always is.
        wrong = not result["ok"] or spec.comparison != "any_valid"
        if first is None or (wrong and not first["wrong"]):
            first = {"wrong": wrong, "input": {p.name: a for p, a in zip(spec.params, case["args"])},
                     "expected": json.dumps(case["expected"], ensure_ascii=False), "got": _describe(result),
                     "printed": result.get("printed"),
                     "note": "" if result.get("timeout") else _state_note(code, spec, case["args"], result).strip()}
    if first is None:
        status = "passed" if cases else "unclear"
    else:
        status = "failed" if first["wrong"] else "unclear"
    return {"status": status, "passed": passed, "total": len(cases), "case": first}
