"""Turns a plan into lesson steps.

Each step's prompt contains only what the user may already see, so the model
cannot reveal a later step by accident.
"""
import re

from .harness import NODE_CLASSES, steps_in
from .progress import pattern_group
from .verify import matches

TITLES = {1: "Understand", 2: "My idea", 3: "Brute force", 4: "Pattern", 5: "Optimal logic",
          6: "Dry run", 7: "Code, piece by piece", 8: "Full code", 9: "Recall"}
LAST_STAGE = 9

SYSTEM = """You are a patient tutor. The student is an experienced data engineer who is fluent in Python \
but weak at data structures and algorithms. Never explain Python basics. Teach how to recognise a pattern and how \
to get from brute force to the best solution. Use simple, clear English, short sentences and Markdown. Write \
complexity as plain text such as O(n), never LaTeX.
The lesson facts below are correct as far as we know. Stay consistent with them.
The lesson has these steps: 1 Understand, 2 My idea, 3 Brute force, 4 Pattern, 5 Optimal logic, 6 Dry run, \
7 Code piece by piece, 8 Full code. The student is on step {stage}. Never give away anything from a later step. \
If the student asks for it, say which step covers it."""


def bullets(items):
    return "\n".join(f"- {item}" for item in items)


def complexity(c):
    return f"- **Time: {c.time}.** {c.time_why}\n- **Space: {c.space}.** {c.space_why}"


def fence(code):
    return f"```python\n{code.strip(chr(10))}\n```"


def example_text(spec):
    example = spec.examples[0]
    args = "\n".join(f"{p.name} = {value!r}" for p, value in zip(spec.params, example.args))
    return f"{args}\nexpected result = {example.expected!r}"


def full_code(plan):
    kinds = {p.kind for p in plan.spec.params} | {plan.spec.return_kind}
    helpers = [source for kind, source in NODE_CLASSES.items() if kind in kinds]
    return "\n\n".join([*helpers, plan.solution.optimal.code])


def code_blocks(code):
    """Split the optimal code at its "# Step N" comments. Joined, the blocks give the same code again."""
    blocks, steps, lines = [], [], []
    for line in code.splitlines():
        found = steps_in(line)
        if found and any(text.strip() for text in lines):
            blocks.append((steps, "\n".join(lines)))
            lines = []
        if found:
            steps = found
        lines.append(line)
    if any(text.strip() for text in lines):
        blocks.append((steps, "\n".join(lines)))
    return blocks


def cell(text, changed=False):
    text = f"`{text.replace('`', chr(39)).replace('|', chr(92) + '|')}`"
    return f"**{text}**" if changed else text


def dry_run(plan, trace):
    """A Markdown table built only from the recorded trace. The model is not involved."""
    spec = plan.spec
    rows = (trace or {}).get("rows") or []
    if not rows:
        reason = (trace or {}).get("error", "no trace was recorded")
        return f"The dry run could not be made, because the code did not run: {reason}"

    first, previous, kept = {}, {}, []
    constant = {p.name for p in spec.params}
    for row in rows:
        key = (row["function"], row["depth"])
        before = previous.get(key, {})
        changed = {k for k, v in row["vars"].items() if before.get(k) != v}
        for name, value in row["vars"].items():
            if first.setdefault(name, value) != value:
                constant.discard(name)
        previous[key] = {} if "returned" in row else row["vars"]
        # Drop a line that changed nothing and belongs to the same step as the line before it.
        if not changed and "returned" not in row and kept and kept[-1][0]["step"] == row["step"] \
                and kept[-1][0]["depth"] == row["depth"]:
            continue
        kept.append((row, changed))

    names = list(dict.fromkeys(name for row, _ in kept for name in row["vars"] if name not in constant))
    nested = any(row["depth"] for row, _ in kept)
    header = ["#", "Logic step"] + (["Call"] if nested else []) + [f"`{n}`" for n in names] + ["Returns"]
    lines = ["This table was recorded while the real code ran. **Bold** marks a value that just changed. "
             "The step numbers are the ones from step 5.", "",
             "**Input**", "", bullets(f"`{p.name}` = `{value!r}`" for p, value in
                                      zip(spec.params, spec.examples[0].args)), "",
             "| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    for number, (row, changed) in enumerate(kept, 1):
        cells = [str(number), str(row["step"] or "Setup")]
        if nested:
            cells.append(f"{row['function']}, depth {row['depth']}")
        cells += [cell(row["vars"][n], n in changed) if n in row["vars"] else "" for n in names]
        cells.append(cell(row["returned"]) if "returned" in row else "")
        lines.append("| " + " | ".join(cells) + " |")
    if trace.get("truncated"):
        lines += ["", f"The run was longer than this. Only the first {len(rows)} recorded lines are shown."]
    lines += ["", outcome(plan, trace)]
    return "\n".join(lines)


def outcome(plan, trace):
    expected = plan.spec.examples[0].expected
    if not trace or not trace.get("ok"):
        return f"**The code failed on this example:** {(trace or {}).get('error', 'it was not run')}"
    if matches(trace["output"], expected, plan.spec.comparison):
        return f"**Result:** `{trace['output']!r}`, which is the expected answer."
    return f"**Result:** `{trace['output']!r}`, but the expected answer is `{expected!r}`."


def verification(report):
    """What the page shows. "passed" only if a stored report says that the tests ran and passed."""
    if not report:
        return {"status": "unverified", "reason": "This lesson was made before the app could run tests.",
                "case": None, "notes": []}
    keys = ("status", "reason", "case", "notes", "examples", "compared", "tries")
    return {key: report[key] for key in keys}


# What the model may see at each step. Later steps include everything from earlier ones.

def facts(problem, plan, stage, idea=None):
    spec, brute = plan.spec, plan.solution.brute_force
    pattern, optimal = plan.solution.pattern, plan.solution.optimal
    parts = [f"Problem text:\n{problem['statement']}",
             f"Summary: {spec.restatement}\nInputs: {spec.inputs}\nOutputs: {spec.outputs}\n"
             f"Constraints:\n{bullets(spec.constraints) or '- none given'}\nEdge cases:\n{bullets(spec.edge_cases)}\n"
             f"Example:\n{example_text(spec)}"]
    if stage == 2:
        parts.append(f"Simplest solution: {brute.complexity.time} time. "
                     f"Best known solution: {optimal.complexity.time} time, {optimal.complexity.space} space.")
    if idea:
        parts.append(f"The student's own idea (step 2):\n{idea}")
    if stage >= 3:
        parts.append(f"Brute force: {brute.logic}\n{complexity(brute.complexity)}\n"
                     f"Wasted work: {brute.wasted_work}\n{fence(brute.code)}")
    if stage >= 4:
        parts.append(f"Pattern: {pattern.name}\nClues:\n{bullets(pattern.clues)}\nWhy it helps: {pattern.why_it_helps}")
    if stage >= 5:
        parts.append("Optimal steps:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(optimal.steps, 1)))
    if stage >= 7:
        parts.append(f"Optimal code:\n{fence(optimal.code)}")
        report = problem.get("report")
        if not report or report["status"] != "passed":
            reason = report["reason"] if report else "It was never tested."
            parts.append(f"Warning: this code did not pass its tests. {reason} Say so if the student asks whether "
                         "it is right, and do not call it correct.")
    if stage >= 8:
        parts.append(f"Optimal complexity:\n{complexity(optimal.complexity)}")
    return "\n\n".join(parts)


INSTRUCTIONS = {
    1: "Teach step 1. Restate the problem simply. Then use these headings: Input, Output, Constraints, Edge cases, "
       "Example. Walk through the example and say why its answer is right. Do not suggest any way to solve it.",
    3: "Teach step 3. Explain the logic of the brute force, then its time and space complexity, then exactly what "
       "work is wasted, using the example. Do not repeat the code. Do not say how to remove the waste. End with one "
       "question that makes the student think about it.",
    4: "Teach step 4. Name the pattern. List the clues in this problem that point to it, quoting the problem where "
       "you can. Explain why it removes the wasted work. Finish with a short rule for spotting this pattern in "
       "other problems. Do not write code and do not list the full algorithm.",
}


def prompt(problem, plan, stage, request, content="", history=(), idea=None):
    system = SYSTEM.format(stage=f"{stage} {TITLES[stage]}") + "\n\nLESSON FACTS\n\n" + facts(problem, plan, stage, idea)
    messages = [{"role": "system", "content": system}]
    if content:
        messages += [{"role": "user", "content": f"Teach step {stage}."}, {"role": "assistant", "content": content[:6000]}]
    for item in history:
        messages += [{"role": "user", "content": item["question"]}, {"role": "assistant", "content": item["answer"]}]
    return messages + [{"role": "user", "content": request}]


SIMPLIFY = ("Explain this step again, more simply. Use shorter sentences, a small concrete example and an everyday "
            "comparison if it helps. Compare the goal, not a way to reach it. Stay on this step and do not add anything from "
            "later steps.")

def starter(spec):
    kinds = {p.kind for p in spec.params} | {spec.return_kind}
    names = [name for kind, name in (("linked_list", "ListNode"), ("tree", "TreeNode")) if kind in kinds]
    note = f"# {' and '.join(names)} is already defined.\n" if names else ""
    return f"{note}def {spec.function_name}({', '.join(p.name for p in spec.params)}):\n    "


def feedback_prompt(problem, plan, code, result, idea=None):
    """Review the user's own code. Before it passes, the model does not get the solution's code."""
    outcome = f"{result['passed']} of {result['total']} tests passed."
    if case := result["case"]:
        outcome += (f"\nFirst problem: input {case['input']}, known answer {case['expected']}, "
                    f"my code gave {case['got']}")
    if result["status"] == "passed":
        request = ("Give me short, honest feedback. State the time and space complexity of my code and compare it with "
                   "the best known solution. If mine is slower, say so plainly. Name one thing done well and one "
                   "thing to improve, if there is one.")
    else:
        request = ("Help me find my mistake. Point to the part of my code that causes the problem and explain why, "
                   "using the input above. Do not write the corrected code and do not give the full solution.")
    messages = prompt(problem, plan, 8 if result["status"] == "passed" else 6, "", idea=idea)
    messages[-1]["content"] = (f"I rewrote the solution from memory:\n{fence(code)}\n"
                               f"Test results: {outcome}\n\n{request}")
    return messages


CRITIQUE = """My idea for solving the problem:
<idea>
{idea}
</idea>
Critique it honestly. Say whether it gives correct answers, test it on the example and on an edge case, and estimate \
its time and space complexity. Say what is good and what is missing. If it is wrong or slow, say so plainly. If it \
already reaches the best known complexity, say that. Do not name a pattern or describe a better solution that I did \
not mention."""

IDEA_TEXT = """Before I show you anything, how would **you** solve this?

Write your idea in plain words. It does not need to be fast or complete. These questions may help:

- What is the simplest way that would surely work?
- What would you have to check again and again?
- What would you want to remember as you go through the input?

You will get an honest review of your idea. You can also skip this and press **Next**."""


def name_regex(name):
    """Matches a pattern's name, and other forms of it such as "slide the window" or "windows that slide"."""
    words = re.findall(r"\w+", re.sub(r"\(.*?\)", "", name))
    if len(words) < 2:
        return rf"\b{re.escape(words[0])}\b" if words else None
    stems = [re.escape(re.sub(r"(ing|es|s|e)$", "", w, flags=re.I) if len(w) > 4 else w) + "[a-z]{0,4}" for w in words]
    space = r"[^\w.!?\n]{1,4}"
    gap = rf"(?:[\s_-]*|{space}(?:\w+{space}){{1,2}})"
    orders = [stems, stems[::-1]] if len(stems) == 2 else [stems]
    return "|".join(r"\b" + gap.join(order) + r"\b" for order in orders)


class Redactor:
    """Hides the pattern's name in streamed text before step 4, in case the model guesses it."""

    def __init__(self, plan, stage, known_text):
        name = plan.solution.pattern.name
        regexes = {name_regex(name), name_regex(pattern_group(name))} - {None} if stage < 4 else set()
        # The user or the problem may already have said it.
        regexes = sorted(r for r in regexes if not re.search(r, known_text, re.I))
        self.regex = re.compile("|".join(regexes), re.I) if regexes else None
        self.buffer, self.keep = "", len(name) + 60

    def feed(self, text):
        if not self.regex:
            return text
        self.buffer += text
        # A match at the very end may still grow, so it waits for more text.
        self.buffer = self.regex.sub(
            lambda m: m.group() if m.end() == len(m.string) else "(see step 4)", self.buffer)
        cut = max(len(self.buffer) - self.keep, 0)
        while cut > 0 and not self.buffer[cut - 1].isspace():
            cut -= 1  # never split a word
        ready, self.buffer = self.buffer[:cut], self.buffer[cut:]
        return ready

    def finish(self):
        ready, self.buffer = self.buffer, ""
        return self.regex.sub("(see step 4)", ready) if self.regex else ready


async def redacted(stream, plan, stage, known_text):
    redactor = Redactor(plan, stage, known_text)
    async for text in stream:
        if ready := redactor.feed(text):
            yield ready
    if ready := redactor.finish():
        yield ready


async def stage_text(problem, plan, stage, chat, idea=None):
    """Yield the Markdown for one step. Facts come from the plan; the model adds the teaching."""
    optimal = plan.solution.optimal
    known = problem["statement"] + "\n" + (idea or "")

    if stage in INSTRUCTIONS:
        messages = prompt(problem, plan, stage, INSTRUCTIONS[stage], idea=idea)
        async for text in redacted(chat(messages), plan, stage, known):
            yield text
        if stage == 3:
            yield (f"\n\n### Brute-force code\n\n{fence(plan.solution.brute_force.code)}\n\n"
                   f"{complexity(plan.solution.brute_force.complexity)}")
    elif stage == 2:
        yield IDEA_TEXT
    elif stage == 5:
        yield (f"This is the **{plan.solution.pattern.name}** pattern applied to this problem.\n\n"
               + "\n".join(f"{i}. {step}" for i, step in enumerate(optimal.steps, 1))
               + "\n\nTry to picture the code for each step before you go on.")
    elif stage == 6:
        yield dry_run(plan, problem["trace"])
    elif stage == 7:
        for number, (steps, block) in enumerate(code_blocks(optimal.code), 1):
            link = "\n".join(f"Step {n}: {optimal.steps[n - 1]}" for n in steps if 1 <= n <= len(optimal.steps)) or "Setup"
            shown = "\n".join(f"**{line}**" for line in link.splitlines())
            yield f"{'' if number == 1 else chr(10) * 2}### Piece {number}\n\n{shown}\n\n{fence(block)}\n\n"
            request = (f"Here is one piece of the optimal code:\n{fence(block)}\nIt belongs to: {link}\n"
                       "In 1 to 3 sentences, explain why this piece exists and what would go wrong without it. "
                       "Do not repeat the code. Do not explain Python syntax. Start directly with the explanation.")
            async for text in chat(prompt(problem, plan, stage, request, idea=idea)):
                yield text
    elif stage == 8:
        yield f"{fence(full_code(plan))}\n\n### Complexity\n\n{complexity(optimal.complexity)}"
