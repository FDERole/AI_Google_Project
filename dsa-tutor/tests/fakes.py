"""A fake Ollama. It replies over the real streaming protocol, through httpx's mock transport."""
import copy
import json

import httpx

STATEMENT = """Longest Substring Without Repeating Characters
Given a string s, find the length of the longest substring without repeating characters.
Example 1: Input: s = "abcabcbb" Output: 3
Constraints: 0 <= s.length <= 50000"""

SPEC = {
    "title": "Longest Substring Without Repeating Characters",
    "restatement": "Find how long the longest run of different characters is.",
    "inputs": "A string s.", "outputs": "One integer.",
    "constraints": ["0 <= s.length <= 50000"], "edge_cases": ["An empty string gives 0."],
    "function_name": "length_of_longest_substring",
    "params": [{"name": "s", "kind": "json"}], "return_kind": "json", "comparison": "exact",
    "examples": [{"args_json": '["abcabcbb"]', "expected_json": "3", "from_statement": True}],
    "test_inputs_json": ['[""]', '["bbbb"]', '["pwwkew"]'],
}
BRUTE = """def length_of_longest_substring(s):
    best = 0
    for i in range(len(s)):
        for j in range(i, len(s)):
            if len(set(s[i:j + 1])) == j - i + 1:
                best = max(best, j - i + 1)
    return best
"""
OPTIMAL = """def length_of_longest_substring(s):
    # Step 1: remember where each character was last seen
    last_seen = {}
    left = best = 0
    # Step 2: extend the window to the right
    for right, ch in enumerate(s):
        # Step 3: jump past the earlier copy
        if last_seen.get(ch, -1) >= left:
            left = last_seen[ch] + 1
        last_seen[ch] = right
        # Step 4: keep the best length
        best = max(best, right - left + 1)
    return best
"""
TOOLS = {
    "generator_code": "def generate_input(rng):\n    return [''.join(rng.choice('abc') for _ in range(rng.randint(0, 6)))]\n",
    "checker_code": "def is_valid_input(s):\n    return isinstance(s, str)\n",
}
SOLUTION = {
    "brute_force": {"logic": "Check every substring.", "wasted_work": "It reads the same characters many times.",
                    "code": BRUTE, "complexity": {"time": "O(n^3)", "time_why": "Every pair, then a scan.",
                                                  "space": "O(n)", "space_why": "The set."}},
    "pattern": {"name": "Sliding window", "clues": ["'substring' means neighbours", "'longest'"],
                "why_it_helps": "Each end only moves forward."},
    "optimal": {"steps": ["Remember where each character was last seen.", "Move the right end one place.",
                          "If the character is already inside, move the left end past it.",
                          "Update the best length."],
                "code": OPTIMAL, "complexity": {"time": "O(n)", "time_why": "One pass.",
                                                "space": "O(k)", "space_why": "One entry per character."}},
}


def spec(**changes):
    return {**copy.deepcopy(SPEC), **changes}


def solution(**optimal):
    result = copy.deepcopy(SOLUTION)
    result["optimal"].update(optimal)
    return result


class FakeOllama:
    def __init__(self, specs=None, solutions=None, tools=None, brutes=None, text="A clear explanation."):
        self.models = [{"name": "qwen3.5:9b", "size": 7_600_000_000}]
        self.specs = list(specs or [SPEC])          # one reply per attempt; the last one repeats
        self.solutions = list(solutions or [SOLUTION])
        self.tools = list(tools or [TOOLS])
        self.brutes = list(brutes or [SOLUTION["brute_force"]])
        self.text = text
        self.requests = []
        self.running = True
        self.chat_error = None

    @staticmethod
    def _next(replies):
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        return reply if isinstance(reply, str) else json.dumps(reply)

    def reply_to(self, body):
        fields = (body.get("format") or {}).get("properties", {})
        if "restatement" in fields:
            return self._next(self.specs)
        if "generator_code" in fields:
            return self._next(self.tools)
        if "brute_force" in fields:
            return self._next(self.solutions)
        if "wasted_work" in fields:
            return self._next(self.brutes)
        return self.text

    def handle(self, request):
        if not self.running:
            raise httpx.ConnectError("refused")
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": self.models})
        body = json.loads(request.content)
        self.requests.append(body)
        if self.chat_error:
            status, message = self.chat_error
            return httpx.Response(status, json={"error": message})
        text = self.reply_to(body)
        chunks = [{"message": {"content": text[i:i + 7]}, "done": False} for i in range(0, len(text), 7)]
        chunks.append({"message": {"content": ""}, "done": True, "done_reason": "stop"})
        return httpx.Response(200, text="\n".join(map(json.dumps, chunks)))

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def last_prompt(self):
        return "\n".join(m["content"] for m in self.requests[-1]["messages"])
