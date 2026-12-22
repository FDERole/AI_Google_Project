"""Results, retry dates and weak patterns. Plain functions, so the rules are easy to test."""
import re
from datetime import date, timedelta

INTERVALS = (1, 3, 7, 21)  # days until each retry

# Models name the same pattern in many ways. The first match wins, so specific names come first.
PATTERNS = [
    ("Sliding window", r"sliding.?window"),
    ("Fast and slow pointers", r"fast.{0,5}slow|slow.{0,5}fast|tortoise|cycle detection"),
    ("Two pointers", r"(two|three|2|multiple).?pointers?"),
    ("Monotonic stack or queue", r"monoton"),
    ("Binary search", r"binary.search(?!.tree)"),
    ("Backtracking", r"backtrack"),
    ("Topological sort", r"topolog"),
    ("Union find", r"union.?find|disjoint"),
    ("Shortest path", r"dijkstra|bellman|shortest.path"),
    ("Trie", r"\btries?\b|prefix.tree"),
    ("Dynamic programming", r"dynamic.program|\bdp\b|memoi[sz]|knapsack|kadane"),
    ("Tree traversal", r"\btrees?\b|\bbst\b"),
    ("Graph search", r"\b[bd]fs\b|breadth.first|depth.first|flood.fill|graph"),
    ("Heap", r"\bheaps?\b|priority.queue|top.k"),
    ("Intervals", r"interval"),
    ("Prefix sum", r"prefix"),
    ("Greedy", r"greedy"),
    ("Bit manipulation", r"\bbit|\bxor\b"),
    ("Divide and conquer", r"divide.and.conquer"),
    ("Stack", r"\bstack"),
    ("Linked list", r"linked.list"),
    ("Hash map", r"hash|dictionary|frequency.count"),
    ("Sorting", r"\bsort"),
]


def pattern_group(name):
    for group, regex in PATTERNS:
        if re.search(regex, name, re.I):
            return group
    name = re.sub(r"\(.*?\)", "", name).strip() or name
    return name[:1].upper() + name[1:].lower()


def visible_pattern(problem):
    """The pattern, or None while the lesson has not revealed it yet."""
    if problem["pattern"] and (problem["max_stage"] >= 4 or problem["code_unlocked"]):
        return pattern_group(problem["pattern"])
    return None


def saw_code(problem, today):
    """First time the full code is shown: it counts as viewed, and a retry is planned for tomorrow."""
    if problem["outcome"]:
        return {}
    return {"outcome": "viewed", "review_level": 0, "due_on": str(today + timedelta(days=INTERVALS[0]))}


def solved(problem, helped, today):
    """The user's code passed. Works out the result and the next retry date."""
    level, due = problem["review_level"] or 0, problem["due_on"]
    if helped:
        level, due = 0, str(today + timedelta(days=INTERVALS[0]))
    elif due and due <= str(today):  # passing early is good practice, but does not skip a retry
        level += 1
        due = str(today + timedelta(days=INTERVALS[level])) if level < len(INTERVALS) else None
    return {"outcome": "hints" if helped else "myself", "review_level": level, "due_on": due}


def summary(problems, today):
    due = [{"id": p["id"], "title": p["title"], "days_late": (today - date.fromisoformat(p["due_on"])).days}
           for p in problems if p["due_on"] and p["due_on"] <= str(today)]
    groups = {}
    for p in problems:
        name = visible_pattern(p)
        if name and p["outcome"]:
            group = groups.setdefault(name, {"pattern": name, "total": 0, "myself": 0, "hints": 0, "viewed": 0})
            group["total"] += 1
            group[p["outcome"]] += 1
    weak = [g for g in groups.values() if g["myself"] < g["total"]]
    weak.sort(key=lambda g: (g["myself"] / g["total"], -g["viewed"], -g["total"], g["pattern"]))
    return {"due": sorted(due, key=lambda d: -d["days_late"]), "weakest": weak,
            "patterns": sorted({v for p in problems if (v := visible_pattern(p))})}
