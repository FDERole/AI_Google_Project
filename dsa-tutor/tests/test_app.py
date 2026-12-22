import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dsa_tutor.db import ADDED, Database
from dsa_tutor.main import create_app
from dsa_tutor.ollama import Ollama
from fakes import OPTIMAL, STATEMENT, FakeOllama, solution

STATIC = Path(__file__).resolve().parent.parent / "static"


@pytest.fixture
def fake():
    return FakeOllama()


@pytest.fixture
def client(tmp_path, fake):
    db = Database(tmp_path / "t.db")
    db.set_setting("model", "qwen3.5:9b")
    with TestClient(create_app(db, Ollama(fake.transport)), base_url="http://127.0.0.1:8765") as client:
        yield client


def wait(client, problem_id):
    for _ in range(200):
        problem = client.get(f"/api/problems/{problem_id}").json()
        if problem["status"] != "planning":
            return problem
        time.sleep(0.05)
    raise AssertionError("planning did not finish")


def start(client):
    created = client.post("/api/problems", json={"statement": STATEMENT})
    assert created.status_code == 201, created.text
    return wait(client, created.json()["id"])


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def text_of(response):
    received = events(response)
    assert received[-1] == {"done": True}, received[-1]
    return "".join(e.get("text", "") for e in received)


def teach(client, pid, stage):
    return client.post(f"/api/problems/{pid}/stages/{stage}/teach")


def test_full_lesson_one_step_at_a_time(client):
    problem = start(client)
    pid = problem["id"]
    assert problem["status"] == "ready"
    texts = {}
    for stage in range(1, 9):
        if stage < 8:
            assert teach(client, pid, stage + 1).status_code == 403
        texts[stage] = text_of(teach(client, pid, stage))
        client.post(f"/api/problems/{pid}/next", json={"stage": stage})
    assert "O(n^3)" in texts[3]
    assert "1. Remember where" in texts[5] and "```" not in texts[5]
    assert "**Result:** `3`, which is the expected answer." in texts[6]
    assert texts[7].count("### Piece") == 5
    assert "Step 3: If the character is already inside" in texts[7]
    assert OPTIMAL.strip() in texts[8] and "O(n)" in texts[8]
    # everything was saved
    assert client.get(f"/api/problems/{pid}/stages/8").json()["content"] == texts[8]


def test_plan_is_never_sent_to_the_browser(client):
    problem = start(client)
    text = json.dumps(problem) + client.get("/api/problems").text
    for secret in ("Sliding window", "last_seen", "O(n)", '"plan"', '"trace"'):
        assert secret not in text


def test_prompts_hold_only_what_the_step_may_reveal(client, fake):
    pid = start(client)["id"]
    seen = {}
    for stage in range(1, 8):
        text_of(teach(client, pid, stage))
        text_of(client.post(f"/api/problems/{pid}/stages/{stage}/ask", json={"text": "why?"}))
        seen[stage] = fake.last_prompt()
        client.post(f"/api/problems/{pid}/next", json={"stage": stage})
    for secret, first in {"Check every substring": 3, "Sliding window": 4, "Update the best length": 5,
                          "last_seen": 7}.items():
        for stage, prompt in seen.items():
            if secret == "last_seen" and stage == 6:
                continue  # variable names are part of the dry-run table
            assert (secret in prompt) == (stage >= first), (secret, stage)
    assert "last_seen = {}" not in seen[6]


def test_pattern_name_is_hidden_if_the_model_leaks_it(client, fake):
    pid = start(client)["id"]
    fake.text = "Try a sliding-window here. The Sliding Window is great."
    text = text_of(teach(client, pid, 1))
    assert not re.search("sliding.window", text, re.I)
    assert text == "Try a (see step 4) here. The (see step 4) is great."


def test_idea_review_and_simplify_are_saved(client, fake):
    pid = start(client)["id"]
    client.post(f"/api/problems/{pid}/next", json={"stage": 1})
    text_of(teach(client, pid, 2))
    text_of(client.post(f"/api/problems/{pid}/idea", json={"text": "Use two loops"}))
    assert "Use two loops" in fake.last_prompt() and "honestly" in fake.last_prompt()
    text_of(client.post(f"/api/problems/{pid}/stages/2/simplify"))
    messages = client.get(f"/api/problems/{pid}/stages/2").json()["messages"]
    assert [m["kind"] for m in messages] == ["idea", "simplify"]


def test_show_full_code_unlocks_only_step_8(client, fake):
    pid = start(client)["id"]
    fake.running = False  # step 8 needs no model
    after = client.post(f"/api/problems/{pid}/show-code").json()
    assert (after["current_stage"], after["max_stage"], after["code_unlocked"]) == (8, 1, True)
    assert "def length_of_longest_substring" in text_of(teach(client, pid, 8))
    assert teach(client, pid, 4).status_code == 403


def test_tests_passed_is_shown_after_real_tests(client):
    check = start(client)["verification"]
    assert check["status"] == "passed" and check["examples"] == 1 and check["compared"] >= 20
    assert check["case"] is None and check["tries"] == 1


def app_with(tmp_path, fake):
    db = Database(tmp_path / "t.db")
    db.set_setting("model", "qwen3.5:9b")
    return TestClient(create_app(db, Ollama(fake.transport)), base_url="http://127.0.0.1:1"), db


def test_wrong_code_is_reported_with_the_failing_case(tmp_path):
    fake = FakeOllama(solutions=[solution(code=OPTIMAL.replace("return best", "return best + 1"))])
    client, _ = app_with(tmp_path, fake)
    with client:
        problem = start(client)
        check = problem["verification"]
        assert check["status"] == "unverified" and check["tries"] == 4
        assert check["case"]["input"] == {"s": "abcabcbb"}
        assert (check["case"]["expected"], check["case"]["optimal"], check["case"]["brute_force"]) == ("3", "4", "3")
        # the tutor is told as well, once the code is visible
        client.post(f"/api/problems/{problem['id']}/show-code")
        text_of(client.post(f"/api/problems/{problem['id']}/stages/8/ask", json={"text": "Is it right?"}))
        assert "did not pass its tests" in fake.last_prompt()
        # and the lesson can be prepared again
        fake.solutions[:] = [solution()]
        assert client.post(f"/api/problems/{problem['id']}/retry").status_code == 200
        assert wait(client, problem["id"])["verification"]["status"] == "passed"
        assert client.post(f"/api/problems/{problem['id']}/retry").status_code == 409


def test_lessons_from_phase_one_are_kept_but_unverified(tmp_path, fake):
    import sqlite3
    client, db = app_with(tmp_path, fake)
    with client:
        pid = start(client)["id"]
    with sqlite3.connect(db.path) as con:
        con.execute("UPDATE problems SET max_stage = 8")
        for column in ADDED:
            con.execute(f"ALTER TABLE problems DROP COLUMN {column}")
    Database(db.path)
    client, _ = app_with(tmp_path, fake)
    with client:
        problem = client.get(f"/api/problems/{pid}").json()
        assert problem["outcome"] == "viewed" and problem["due_on"] and problem["notes"] == ""
        assert client.get("/api/problems").json()[0]["pattern"] == "Sliding window"
        ran = client.post(f"/api/problems/{pid}/recall/run", json={"code": OPTIMAL}).json()
        assert ran["result"]["status"] == "passed" and ran["result"]["total"] >= 4  # tests are made on demand
        check = problem["verification"]
    assert check["status"] == "unverified" and "before the app could run tests" in check["reason"]


def test_malformed_plan_fails_clearly_and_can_be_retried(client, fake):
    good = fake.specs[0]
    fake.specs[:] = ["sorry, no JSON"]
    problem = start(client)
    assert problem["status"] == "failed" and "after 4 tries" in problem["error"]
    assert len(fake.requests) == 4
    assert "no JSON object" in fake.last_prompt()
    fake.specs[:] = [good]
    assert client.post(f"/api/problems/{problem['id']}/retry").status_code == 200
    assert wait(client, problem["id"])["status"] == "ready"


def test_ollama_not_running(client, fake):
    fake.running = False
    status = client.get("/api/status").json()
    assert not status["ok"] and "not running" in status["error"] and "ollama serve" in status["fix"]
    response = client.post("/api/problems", json={"statement": STATEMENT})
    assert response.status_code == 503 and "ollama serve" in response.json()["fix"]
    assert client.get("/api/problems").json() == []


def test_missing_model_and_model_choice(client, fake):
    fake.models = [{"name": "other:7b", "size": 1}, {"name": "big:cloud", "size": 0},
                   {"name": "x:120b-cloud", "size": 0}, {"name": "alias:1b", "remote_host": "https://ollama.com"}]
    status = client.get("/api/status").json()
    assert "ollama pull qwen3.5:9b" in status["fix"]
    assert [m["name"] for m in status["models"]] == ["other:7b"]  # cloud models are never offered
    assert client.put("/api/settings", json={"model": "big:cloud"}).status_code == 503
    assert client.put("/api/settings", json={"model": "other:7b"}).json()["ok"]


def test_error_during_a_step_is_shown_and_not_saved(client, fake):
    pid = start(client)["id"]
    fake.chat_error = (500, "model requires more system memory")
    last = events(teach(client, pid, 1))[-1]
    assert "more system memory" in last["error"] and "smaller model" in last["fix"]
    assert client.get(f"/api/problems/{pid}/stages/1").json()["content"] is None


def test_progress_survives_a_restart(tmp_path, fake):
    db = Database(tmp_path / "t.db")
    db.set_setting("model", "qwen3.5:9b")
    with TestClient(create_app(db, Ollama(fake.transport)), base_url="http://127.0.0.1:1") as client:
        pid = start(client)["id"]
        text_of(teach(client, pid, 1))
        client.post(f"/api/problems/{pid}/next", json={"stage": 1})
    interrupted = db.add_problem("x", STATEMENT, "m")
    again = Database(tmp_path / "t.db")
    with TestClient(create_app(again, Ollama(fake.transport)), base_url="http://127.0.0.1:1") as client:
        assert client.get(f"/api/problems/{pid}").json()["current_stage"] == 2
        assert client.get(f"/api/problems/{pid}/stages/1").json()["content"]
        assert "was closed" in client.get(f"/api/problems/{interrupted}").json()["error"]


def test_delete(client):
    pid = start(client)["id"]
    assert client.delete(f"/api/problems/{pid}").status_code == 204
    assert client.get(f"/api/problems/{pid}").status_code == 404


@pytest.mark.parametrize("headers", [{"host": "evil.example"}, {"origin": "https://evil.example"},
                                     {"origin": "http://127.0.0.1:9999"}, {"origin": "null"}])
def test_other_websites_cannot_call_the_app(client, headers):
    assert client.post("/api/problems", json={"statement": STATEMENT}, headers=headers).status_code == 403


def test_page_loads_nothing_from_the_internet(client):
    page = client.get("/")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    for path in re.findall(r'(?:src|href)="([^"#]+)"', page.text):
        assert path.startswith("/static/"), path
        assert client.get(path).status_code == 200
    for file in STATIC.iterdir():
        urls = re.findall(r"https?://[^\s\"'<)]+", file.read_text())
        assert set(urls) <= {"http://www.w3.org/2000/svg"}, file.name
    assert client.get("/docs").status_code == 404
