"""The structured plan that every lesson step is based on: ask for it, validate it, retry."""
import ast
import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .harness import NODE_CLASSES, steps_in
from .ollama import OllamaError
from .verify import check_tools, in_statement, report_for_model, verify

MAX_RETRIES = 3
log = logging.getLogger("dsa_tutor")
Kind = Literal["json", "linked_list", "tree"]
Text = Field(min_length=1)


def parse_value(text):
    """Accept JSON, and also Python literals, because small models mix them up."""
    try:
        return json.loads(text)
    except ValueError:
        try:
            value = ast.literal_eval(text.strip())
            return json.loads(json.dumps(value))
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            raise ValueError(f"not valid JSON: {text[:80]!r}") from None


class Param(BaseModel):
    name: str = Text
    kind: Kind


class Example(BaseModel):
    # JSON inside strings: Ollama's structured output cannot express "any JSON value".
    args_json: str
    expected_json: str
    from_statement: bool

    @property
    def args(self):
        return parse_value(self.args_json)

    @property
    def expected(self):
        return parse_value(self.expected_json)

    @model_validator(mode="after")
    def check_json(self):
        if not isinstance(self.args, list):
            raise ValueError("args_json must be a JSON array holding one value per parameter")
        self.expected
        return self


class Spec(BaseModel):
    """Part 1: what the problem asks."""
    title: str = Text
    restatement: str = Text
    inputs: str = Text
    outputs: str = Text
    constraints: list[str]
    edge_cases: list[str] = Field(min_length=1)
    function_name: str
    params: list[Param] = Field(min_length=1)
    return_kind: Kind
    comparison: Literal["exact", "any_order", "any_order_nested", "any_valid"]
    examples: list[Example] = Field(min_length=1)
    test_inputs_json: list[str]

    @property
    def test_inputs(self):
        return [parse_value(text) for text in self.test_inputs_json]

    @field_validator("function_name")
    @classmethod
    def check_name(cls, value):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value):
            raise ValueError("must be a plain Python function name")
        return value

    @model_validator(mode="after")
    def check_args(self):
        count = len(self.params)
        for number, example in enumerate(self.examples, 1):
            if len(example.args) != count:
                raise ValueError(f"example {number} has {len(example.args)} arguments, "
                                 f"but the function has {count} parameters")
        for number, text in enumerate(self.test_inputs_json, 1):
            args = parse_value(text)
            if not isinstance(args, list) or len(args) != count:
                raise ValueError(f"test_inputs_json item {number} must be a JSON array of {count} arguments")
        return self


class Complexity(BaseModel):
    time: str = Text
    time_why: str = Text
    space: str = Text
    space_why: str = Text

    @field_validator("time", "space")
    @classmethod
    def only_the_formula(cls, value):
        """Models often write "O(n) because ..." here, although the reason has its own field."""
        match = re.match(r"\s*(O\((?:[^()]|\([^()]*\))*\))", value)
        return match.group(1) if match else value


class BruteForce(BaseModel):
    logic: str = Text
    wasted_work: str = Text
    code: str = Text
    complexity: Complexity


class Pattern(BaseModel):
    name: str = Text
    clues: list[str] = Field(min_length=1)
    why_it_helps: str = Text


class Optimal(BaseModel):
    # The code comes first, because models follow the field order: the steps then describe code that exists.
    code: str = Text
    steps: list[str] = Field(min_length=2)
    complexity: Complexity


class Solution(BaseModel):
    """Part 2: how to solve it."""
    brute_force: BruteForce
    pattern: Pattern
    optimal: Optimal


class Tools(BaseModel):
    """Part 3: makes random test inputs. Written before the solutions, so it cannot favour them."""
    generator_code: str = Text
    checker_code: str = Text


class Plan(BaseModel):
    spec: Spec
    solution: Solution


def ollama_schema(model):
    """Pydantic's JSON schema with references inlined and only the keywords Ollama needs."""
    root = model.model_json_schema()
    definitions = root.get("$defs", {})

    def clean(node):
        if "$ref" in node:
            return clean(definitions[node["$ref"].rpartition("/")[2]])
        out = {key: node[key] for key in ("type", "enum", "required") if key in node}
        if "properties" in node:
            out["properties"] = {name: clean(child) for name, child in node["properties"].items()}
        if "items" in node:
            out["items"] = clean(node["items"])
        return out

    return clean(root)


def extract_json(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the reply contained no JSON object")
    return json.loads(text[start:end + 1], strict=False)


def clean_code(code):
    match = re.search(r"```(?:python)?\s*\n(.*?)```", code, re.S)
    return (match.group(1) if match else code).strip("\n").expandtabs(4).rstrip() + "\n"


def check_code(label, code, spec):
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError) as exc:
        return [f"{label} code is not valid Python: {exc}"]
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    if spec.function_name not in functions:
        return [f"{label} code must define a top-level function called {spec.function_name}"]
    arguments = functions[spec.function_name].args
    required = len(arguments.posonlyargs + arguments.args) - len(arguments.defaults)
    allowed = len(arguments.posonlyargs + arguments.args)
    if not (required <= len(spec.params) <= allowed or arguments.vararg):
        return [f"{label} function {spec.function_name} must take {len(spec.params)} parameters"]
    return []


def step_problem(optimal):
    """Without step comments, the code cannot be taught in pieces. A single missing number does not matter:
    another try takes minutes on a slow computer."""
    used = {n for line in optimal.code.splitlines() for n in steps_in(line)}
    if used & set(range(1, len(optimal.steps) + 1)):
        return None
    return "the optimal code has no comments such as '# Step 1' to link it to the steps"


def comment_text(lines, start):
    """The text of the step comment at `start`, with the next comment lines if the sentence goes on there."""
    text = "".join(re.split(r"\d\s*[:.)-]\s*", lines[start], maxsplit=1)[1:]).strip()
    for line in lines[start + 1:]:
        more = re.match(r"\s*#\s*([^A-Z\s].*)", line)
        if not text or text[-1] in ".!?" or not more or steps_in(line):
            break
        text += " " + more.group(1).strip()
    return text


def align_steps(optimal):
    """Make step N of the logic and "# Step N" in the code mean the same thing.

    If the numbers do not match, the comments in the code become the steps, so that every link is right.
    """
    lines = optimal.code.splitlines()
    marked = [(i, steps_in(line)) for i, line in enumerate(lines) if steps_in(line)]
    if sorted({n for _, found in marked for n in found}) == list(range(1, len(optimal.steps) + 1)):
        return
    texts = [comment_text(lines, i) for i, _ in marked]
    if len(marked) < 2 or not all(texts):
        return
    optimal.steps = [text[:1].upper() + text[1:] for text in texts]
    for number, (i, _) in enumerate(marked, 1):
        indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
        first = re.split(r"\d\s*[:.)-]\s*", lines[i], maxsplit=1)[1].strip()
        lines[i] = f"{indent}# Step {number}: {first}"
    optimal.code = "\n".join(lines) + "\n"


@dataclass
class Checked:
    result: object
    error: str | None = None   # worth sending back
    flaw: str | None = None    # small: worth one more try, but no more
    score: int = 0             # which reply to keep if none is perfect

    @property
    def rank(self):
        return self.score, not self.flaw


def drop_misshapen(spec):
    """Remove examples and inputs where a list lost its brackets: [2, 3] instead of [[2], 3]."""
    for i in range(len(spec.params)):
        values = [args[i] for args in [*(e.args for e in spec.examples), *spec.test_inputs] if args[i] is not None]
        is_list = 2 * sum(isinstance(v, list) for v in values) >= len(values)  # what most of them are

        def fits(args):
            return args[i] is None or isinstance(args[i], list) == is_list
        # An example is needed to teach with, so keep them if none would be left.
        spec.examples = [e for e in spec.examples if fits(e.args)] or spec.examples
        spec.test_inputs_json = [text for text in spec.test_inputs_json if fits(parse_value(text))]


def missing_examples(spec, statement):
    """How many examples of the problem text were not copied correctly. Each one has a line like "Output: 3"."""
    return max(0, len(re.findall(r"\boutput\s*:", statement, re.I)) - sum(e.from_statement for e in spec.examples))


def spec_validator(statement):
    def validate(raw):
        spec = Spec.model_validate(raw)
        drop_misshapen(spec)
        for example in spec.examples:
            example.from_statement = example.from_statement and in_statement(example, statement)
        if spec.comparison == "exact" and re.search(r"\bany\s+order\b", statement, re.I):
            spec.comparison = "any_order"
        spec.examples.sort(key=lambda e: not e.from_statement)  # teach with a real example if there is one
        missing = missing_examples(spec, statement)
        flaw = (f"{missing} of the examples in the problem are missing or do not match its text. Copy every example. "
                "args_json must hold one value for each parameter, and a list keeps its own brackets: "
                "nums = [2], k = 3 is written [[2], 3]") if missing else None
        return Checked(spec, flaw=flaw, score=-missing)
    return validate


def tools_validator(spec):
    def validate(raw):
        tools = Tools.model_validate(raw)
        for name in ("generator_code", "checker_code"):
            setattr(tools, name, clean_code(getattr(tools, name)))
        if error := check_tools(tools, spec):
            raise ValueError(error)
        return Checked(tools)
    return validate


def solution_validator(spec, tools=None, testing=lambda: None, repair=False):
    """repair: accept a reply where only the brute force is wrong, because that part is then asked for on its own."""
    def validate(raw):
        solution = Solution.model_validate(raw)
        solution.brute_force.code = clean_code(solution.brute_force.code)
        # Step numbers belong to the optimal logic. In the brute force they would point to the wrong steps.
        solution.brute_force.code = re.sub(r"(#\s*)Step\s+\d+\s*[:.)-]?\s*", r"\1", solution.brute_force.code, flags=re.I)
        solution.optimal.code = clean_code(solution.optimal.code)
        solution.optimal.steps = [re.sub(r"^\s*(?:step\s*)?\d+\s*[.):]\s*", "", s, flags=re.I).strip()
                                  for s in solution.optimal.steps]
        align_steps(solution.optimal)
        errors = (check_code("brute-force", solution.brute_force.code, spec)
                  + check_code("optimal", solution.optimal.code, spec))
        if errors:
            raise ValueError("; ".join(errors))
        testing()
        report = verify(spec, solution, tools)
        score = 2 * (report["status"] == "passed") + (not report["failed"])
        error = None if repair and report["brute_only"] else report_for_model(report)
        return Checked((solution, report), error, step_problem(solution.optimal), score)
    return validate


def explain_error(exc):
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'reply'}: {e['msg']}" for e in exc.errors()[:6])
    if isinstance(exc, json.JSONDecodeError):
        return f"the reply was not valid JSON ({exc})"
    return str(exc)


class PlanError(Exception):
    pass


SYSTEM = ("You are an expert in algorithms and Python. You prepare accurate, structured lesson plans. "
          "Reply with one JSON object and nothing else. Use simple, clear English. Do not use LaTeX.")

SPEC_PROMPT = """Read this coding problem and describe it.

<problem>
{statement}
</problem>

Fill in these fields:
- title: a short name for the problem.
- restatement: what is asked, in 2 or 3 simple sentences. Do not hint at how to solve it.
- inputs, outputs: one sentence each.
- constraints: the limits from the problem. Use an empty list if none are given.
- edge_cases: 2 to 5 tricky inputs and what should happen.
- function_name: a Python function name. Use the one in the problem if there is one.
- params: the function's parameters in order. kind is "json" for normal values, "linked_list" for the head of \
a linked list, "tree" for the root of a binary tree. Write lists and trees as arrays (trees in level order with null).
- return_kind: the kind of the returned value. If the problem changes its input in place, return the changed input.
- comparison: "exact" if there is one right answer, "any_order" if the items of the returned list can be in any \
order, "any_order_nested" if the items inside its inner lists can be in any order too, "any_valid" if several different answers are right.
- examples: every example in the problem, with from_statement true. If there are none, write one small example and \
set from_statement to false. args_json is a string holding a JSON array with one value per parameter, such as \
"[[2, 7, 11, 15], 9]". expected_json is a string holding the answer as JSON, such as "[0, 1]".
- test_inputs_json: 6 to 10 small valid inputs, including edge cases, each written like args_json. No answers.

If the problem asks for a class with several methods, use a function with two parameters, operations and arguments, \
which returns the list of results."""

TOOLS_PROMPT = """Write two small Python functions that help to test solutions to this coding problem. Do not solve it.

<problem>
{statement}
</problem>

The solution will be called as {signature}. Its arguments for the first example are: {example}

Fill in these fields:
- generator_code: def generate_input(rng): returns a list with one value per argument, in order. rng is a \
random.Random object. Use only rng for randomness. Keep inputs small: at most 7 items, with small numbers or few \
different letters, so that repeats and edge cases happen often.
- checker_code: def is_valid_input({params}): returns True only if the arguments obey every rule in the problem, \
such as sizes, sorted order and value ranges. If the problem promises something about the answer, such as "exactly \
one solution exists", count the answers by brute force and return False unless the promise holds.

Use plain Python values only. Linked lists and trees are given as lists. Include every import."""

SOLUTION_PROMPT = """Solve this coding problem in Python, first by brute force and then in the best known way.

<problem>
{statement}
</problem>

The function must be: {signature}
{node_note}
Fill in these fields:
- brute_force.logic: how the simplest correct solution works, in 2 to 4 sentences.
- brute_force.wasted_work: exactly which work it repeats or does for nothing.
- brute_force.code: the full simple solution. It must be correct, even if it is slow.
- pattern.name: the common name of the pattern behind the best solution, such as "Sliding window".
- pattern.clues: 2 to 4 clues in this problem's text that point to the pattern.
- pattern.why_it_helps: how the pattern removes the wasted work.
- optimal.code: the full best solution with short useful comments. Divide it into 3 to 7 steps. Above the lines of \
each step, put a comment such as "# Step 1: remember what we have seen". Number the steps 1, 2, 3 in order.
- optimal.steps: the same steps explained in plain English, one item for each "# Step" comment in your code, in the \
same order. No code and no numbering.
- complexity (for both): time and space such as "O(n)", with a one-sentence reason for each.

Both solutions must define {name} at the top level with exactly these parameters. Do not use a Solution class. \
Create every variable inside the function, because it is called many times. \
Include every import. Do not print or read input."""


# The wrong code is not shown: in tests, a small model explained its mistake correctly and then copied it again.
BRUTE_PROMPT = """Write the simplest correct brute-force solution to this coding problem in Python.

<problem>
{statement}
</problem>

The function must be: {signature}
{node_note}
For this input, an earlier solution was wrong: {case}
Before you write the code, decide what an impossible or empty case returns, and what the code that receives this value \
must do with it.

Fill in these fields:
- logic: how the solution works, in 2 to 4 sentences.
- wasted_work: exactly which work it repeats or does for nothing.
- code: the full solution. Try every possibility in the most direct way. It must be correct, even if it is slow. Do not \
store earlier results to make it faster.
- complexity: time and space such as "O(n)", with a one-sentence reason for each.

Define {name} at the top level with exactly these parameters. Include every import. Do not print or read input."""


def tools_prompt(statement, spec):
    params = ", ".join(p.name for p in spec.params)
    return TOOLS_PROMPT.format(statement=statement, signature=f"{spec.function_name}({params})", params=params,
                               example=spec.examples[0].args_json)


def solution_prompt(statement, spec, template=SOLUTION_PROMPT, **extra):
    signature = f"def {spec.function_name}({', '.join(p.name for p in spec.params)})"
    used = {p.kind for p in spec.params} | {spec.return_kind}
    classes = "\n".join(source for kind, source in NODE_CLASSES.items() if kind in used)
    note = f"These classes already exist. Do not define them again:\n{classes}" if classes else ""
    return template.format(statement=statement, signature=signature, node_note=note, name=spec.function_name, **extra)


async def ask(chat, prompt, schema, validate, progress, label, retries=MAX_RETRIES):
    """Ask for structured output and check it. On a problem, send the error back and try again.

    Returns the best usable reply and the number of tries, or raises PlanError if none was usable.
    """
    base = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    messages, best, previous = base, None, None
    for attempt in range(retries + 1):
        progress(label, attempt, 0)
        reply = ""
        try:
            async for text in chat(messages, schema):
                reply += text
                progress(label, attempt, len(reply))
            # In a thread, because checking may run code for several seconds.
            checked = await asyncio.to_thread(lambda: validate(extract_json(reply)))
            if best is None or checked.rank > best.rank:
                best = checked
            if not checked.error and (not checked.flaw or attempt > 0):
                break
            error = checked.error or checked.flaw
        except (ValueError, RecursionError) as exc:  # includes JSON and Pydantic errors
            error = explain_error(exc)
        except OllamaError as exc:
            if not exc.retry:
                raise
            error, reply = exc.retry, ""
        log.warning("%s, try %d: the reply was not accepted: %s", label, attempt + 1, error)
        again = ("\nThis is the same problem as last time, so your correction did not work. Write that part again "
                 "from the beginning, in a different way.") if error == previous else ""
        previous = error
        # Only the latest bad reply is sent back, so the prompt stays inside the context window.
        # After a repeated mistake it is left out too, because models tend to copy it.
        messages = base + ([{"role": "assistant", "content": reply}] if reply and not again else []) + [
            {"role": "user", "content": f"Your last reply had a problem: {error}{again}\n"
                                        "Fix it and send the complete JSON object again."}]
    if best is None:
        raise PlanError(f"The model could not produce a usable plan after {retries + 1} tries. "
                        f"Last problem: {error}")
    return best.result, attempt + 1


async def repair_brute_force(chat, statement, spec, solution, report, tools, testing, progress, retries):
    """Ask for the brute force alone. Returns the better solution, its report and the number of tries."""
    case = report["case"]
    text = json.dumps(case["input"], ensure_ascii=False)
    if case["expected"] is not None:
        text += f". The correct answer is {case['expected']}."

    def validate(raw):
        return solution_validator(spec, tools, testing)({**solution.model_dump(), "brute_force": raw})

    try:
        (fixed, new_report), tries = await ask(
            chat, solution_prompt(statement, spec, BRUTE_PROMPT, case=text), ollama_schema(BruteForce), validate,
            progress, "Correcting the simple solution", retries)
    except PlanError:
        return solution, report, retries + 1
    return (fixed, new_report, tries) if not new_report["failed"] else (solution, report, tries)


async def make_plan(statement, chat, progress=lambda *_: None):
    """Return the plan and the test report."""
    spec, _ = await ask(chat, SPEC_PROMPT.format(statement=statement), ollama_schema(Spec), spec_validator(statement),
                        progress, "Reading the problem")
    try:
        tools, _ = await ask(chat, tools_prompt(statement, spec), ollama_schema(Tools), tools_validator(spec),
                             progress, "Preparing test inputs")
    except PlanError:
        tools = None  # the report says that random inputs are missing

    def testing():
        progress("Testing the solutions", 0, 0)

    (solution, report), tries = await ask(
        chat, solution_prompt(statement, spec), ollama_schema(Solution),
        solution_validator(spec, tools, testing, repair=True), progress, "Working out the solution")
    if report["brute_only"] and tries <= MAX_RETRIES:
        solution, report, more = await repair_brute_force(
            chat, statement, spec, solution, report, tools, testing, progress, MAX_RETRIES - tries)
        tries += more
    report["tries"] = tries
    if missing := missing_examples(spec, statement):
        report["notes"].append(f"{missing} of the examples in the problem text could not be read, so they were not tested.")
    return Plan(spec=spec, solution=solution), report
