from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from dsa_tutor import progress
from dsa_tutor.db import Database
from dsa_tutor.main import create_app
from dsa_tutor.ollama import Ollama
from fakes import BRUTE, OPTIMAL, STATEMENT, FakeOllama, solution, spec
from test_app import start, text_of

WRONG = OPTIMAL.replace(">= left", ">= 0")


class Clock:
    day = date(2026, 1, 1)

    def __call__(self):
        return self.day


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def fake():
    return FakeOllama()


@pytest.fixture
def client(tmp_path, fake, clock):
    db = Database(tmp_path / "t.db")
    db.set_setting("model", "qwen3.5:9b")
    with TestClient(create_app(db, Ollama(fake.transport), clock), base_url="http://127.0.0.1:1") as client:
        yield client


def post(client, pid, path, **body):
    response = client.post(f"/api/problems/{pid}/{path}", json=body or None)
    assert response.status_code == 200, response.text
    return response.json()


def at_recall(client):
    pid = start(client)["id"]
    for stage in range(1, 9):
        post(client, pid, "next", stage=stage)
    return pid


@pytest.mark.parametrize("name, group", [
    ("Sliding Window (variable size)", "Sliding window"), ("Hash map + sliding window", "Sliding window"),
    ("1-D DP", "Dynamic programming"), ("Binary search tree traversal", "Tree traversal"),
    ("Binary Search on the answer", "Binary search"), ("Hashing", "Hash map"), ("Trie", "Trie"),
    ("BFS", "Graph search"), ("Two-pointer technique", "Two pointers"), ("Odd new idea", "Odd new idea")])
def test_pattern_names_are_grouped(name, group):
    assert progress.pattern_group(name) == group


def test_solving_without_help(client, clock):
    pid = at_recall(client)
    before = client.get(f"/api/problems/{pid}/recall").json()
    assert before["code"] == "def length_of_longest_substring(s):\n    " and before["active"]
    assert client.get(f"/api/problems/{pid}").json()["outcome"] == "viewed"
    failed = post(client, pid, "recall/run", code=WRONG)
    assert failed["result"]["status"] == "failed" and failed["active"]
    assert failed["result"]["case"]["expected"] != failed["result"]["case"]["got"]
    done = post(client, pid, "recall/run", code=BRUTE)
    assert done["result"]["status"] == "passed" and done["result"]["total"] > 20
    assert (done["outcome"], done["active"], done["due_on"]) == ("myself", False, "2026-01-02")


def test_retry_dates_follow_1_3_7_21(client, clock):
    pid = at_recall(client)
    post(client, pid, "recall/run", code=OPTIMAL)
    gaps, previous = [], date(2026, 1, 1)
    while due := client.get(f"/api/problems/{pid}").json()["due_on"]:
        clock.day = date.fromisoformat(due)
        gaps.append((clock.day - previous).days)
        previous = clock.day
        assert [d["id"] for d in client.get("/api/progress").json()["due"]] == [pid]
        post(client, pid, "recall/start")
        post(client, pid, "recall/run", code=OPTIMAL)
    assert gaps == [1, 3, 7, 21]
    assert client.get("/api/progress").json()["due"] == []


def test_practising_early_does_not_skip_a_retry(client):
    pid = at_recall(client)
    for _ in range(3):
        post(client, pid, "recall/start")
        assert post(client, pid, "recall/run", code=OPTIMAL)["due_on"] == "2026-01-02"


@pytest.mark.parametrize("help_kind", ["hint", "peek", "feedback", "show-code"])
def test_help_counts_as_hints_and_restarts_the_retries(client, clock, help_kind):
    pid = at_recall(client)
    post(client, pid, "recall/run", code=OPTIMAL)
    clock.day += timedelta(days=1)
    post(client, pid, "recall/start")
    if help_kind == "hint":
        assert post(client, pid, "recall/hint")["hints"] == ["Remember where each character was last seen."]
    elif help_kind == "peek":
        post(client, pid, "goto", stage=5)
    elif help_kind == "show-code":
        post(client, pid, "show-code")
    else:
        post(client, pid, "recall/run", code=WRONG)
        text_of(client.post(f"/api/problems/{pid}/recall/feedback"))
    done = post(client, pid, "recall/run", code=OPTIMAL)
    assert done["outcome"] == "hints" and done["due_on"] == "2026-01-03"


def test_reading_the_problem_again_is_not_help(client):
    pid = at_recall(client)
    post(client, pid, "goto", stage=1)
    assert post(client, pid, "recall/run", code=OPTIMAL)["outcome"] == "myself"


def test_feedback_on_failing_code_does_not_contain_the_solution(client, fake):
    pid = at_recall(client)
    assert client.post(f"/api/problems/{pid}/recall/feedback").status_code == 409
    post(client, pid, "recall/run", code="def length_of_longest_substring(s):\n    return 0\n")
    text_of(client.post(f"/api/problems/{pid}/recall/feedback"))
    prompt = fake.last_prompt()
    assert "last_seen" not in prompt and "return 0" in prompt and "known answer 3" in prompt
    post(client, pid, "recall/run", code=OPTIMAL)
    text_of(client.post(f"/api/problems/{pid}/recall/feedback"))
    assert "time and space complexity of my code" in fake.last_prompt()
    assert len(client.get(f"/api/problems/{pid}/recall").json()["messages"]) == 2


def test_syntax_error_and_wrong_name(client):
    pid = at_recall(client)
    assert "line 1" in post(client, pid, "recall/run", code="def f(:\n")["result"]["error"]
    assert "length_of_longest_substring" in post(client, pid, "recall/run", code="x = 1")["result"]["error"]


def test_draft_is_saved_and_start_clears_it(client):
    pid = at_recall(client)
    assert client.put(f"/api/problems/{pid}/recall/draft", json={"code": "half"}).status_code == 204
    assert client.get(f"/api/problems/{pid}/recall").json()["code"] == "half"
    assert post(client, pid, "recall/start")["code"].startswith("def ")


def test_recall_is_closed_until_the_code_was_shown(client):
    pid = start(client)["id"]
    assert client.get(f"/api/problems/{pid}/recall").status_code == 403
    post(client, pid, "show-code")
    assert client.get(f"/api/problems/{pid}/recall").status_code == 200
    after = post(client, pid, "next", stage=8)
    assert (after["current_stage"], after["max_stage"]) == (9, 1)


def test_several_right_answers_can_be_accepted_by_the_user(client, fake):
    fake.specs[:] = [spec(comparison="any_valid")]
    pid = at_recall(client)
    state = post(client, pid, "recall/run", code=WRONG)
    assert state["result"]["status"] == "unclear" and state["active"]
    assert post(client, pid, "recall/accept")["outcome"] == "myself"


def test_accept_is_refused_for_wrong_code(client):
    pid = at_recall(client)
    post(client, pid, "recall/run", code=WRONG)
    assert client.post(f"/api/problems/{pid}/recall/accept").status_code == 409


def test_history_search_filter_and_notes(client):
    pid = start(client)["id"]
    client.put(f"/api/problems/{pid}/notes", json={"notes": "watch the 100% left_edge"})

    def ids(**params):
        return [p["id"] for p in client.get("/api/problems", params=params).json()]
    assert ids(search="left_edge") == ids(search="100%") == ids(search="substring longest") == [pid]
    assert ids(search="leftxedge") == ids(search="nothing") == []
    # The pattern stays hidden until step 4.
    assert ids(pattern="Sliding window") == [] and client.get("/api/progress").json()["patterns"] == []
    for stage in (1, 2, 3):
        post(client, pid, "next", stage=stage)
    assert ids(pattern="Sliding window") == [pid]


def test_weakest_patterns():
    def problem(pattern, outcome):
        return {"id": 1, "title": "t", "pattern": pattern, "outcome": outcome, "max_stage": 9, "code_unlocked": 0,
                "due_on": None}
    result = progress.summary([problem("DP", "viewed"), problem("Dynamic programming", "myself"),
                               problem("Greedy", "hints"), problem("Heap", "myself")], date(2026, 1, 1))
    assert [(w["pattern"], w["myself"], w["total"]) for w in result["weakest"]] == [
        ("Greedy", 0, 1), ("Dynamic programming", 1, 2)]


def test_preparing_again_keeps_notes(client, fake):
    fake.solutions[:] = [solution(code=WRONG)]
    pid = at_recall(client)
    client.put(f"/api/problems/{pid}/notes", json={"notes": "keep me"})
    post(client, pid, "retry")
    assert client.get(f"/api/problems/{pid}").json()["notes"] == "keep me"
