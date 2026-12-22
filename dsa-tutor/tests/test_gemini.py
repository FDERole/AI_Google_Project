"""Gemini online, Ollama offline. Both are fakes behind httpx's mock transport."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from dsa_tutor.db import Database
from dsa_tutor.gemini import Gemini
from dsa_tutor.main import create_app
from dsa_tutor.ollama import Ollama
from fakes import SOLUTION, SPEC, STATEMENT, TOOLS, FakeOllama
from test_app import events, start, teach, text_of

KEY = "AIzaFake_key-1234567890"


def api_error(code, message, reason="X"):
    return httpx.Response(code, json={"error": {"code": code, "message": message, "details": [{"reason": reason}]}})


class FakeGemini:
    def __init__(self):
        self.online, self.requests, self.failures = True, [], []
        self.finish, self.text, self.drop_after = "STOP", "Gemini explains.", None

    def handle(self, request):
        if not self.online:
            raise httpx.ConnectError("no internet")
        assert "key" not in request.url.params  # keys in addresses end up in logs
        if request.headers["x-goog-api-key"] != KEY:
            return api_error(400, "API key not valid.", "API_KEY_INVALID")
        if request.method == "GET":
            return httpx.Response(200, json={"models": [
                {"name": f"models/{n}", "supportedGenerationMethods": [method]} for n, method in [
                    ("gemini-flash-latest", "generateContent"), ("gemini-9-pro", "generateContent"),
                    ("gemini-9-flash-image", "generateContent"), ("gemma-4", "generateContent"),
                    ("gemini-embedding-1", "embedContent")]]})
        body = json.loads(request.content)
        self.requests.append((request.url.path, body))
        if self.failures:
            return self.failures.pop(0)
        fields = body["generationConfig"].get("responseJsonSchema", {}).get("properties", {})
        reply = next((json.dumps(r) for name, r in [("restatement", SPEC), ("generator_code", TOOLS),
                                                    ("brute_force", SOLUTION)] if name in fields), self.text)
        if self.drop_after == len(self.requests):
            self.online = False
            raise httpx.ReadError("lost")
        parts = [{"text": "secret thinking", "thought": True}, {"text": reply[:9]}, {"text": reply[9:]}]
        chunks = [{"candidates": [{"content": {"parts": [p]}}]} for p in parts]
        chunks.append({"candidates": [{"finishReason": self.finish}] if self.finish else []})
        return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\r\n\r\n" for c in chunks))


@pytest.fixture
def google():
    return FakeGemini()


@pytest.fixture
def local():
    return FakeOllama(text="Ollama explains.")


@pytest.fixture
def client(tmp_path, google, local):
    db = Database(tmp_path / "t.db")
    db.set_setting("model", "qwen3.5:9b")
    gemini = Gemini(tmp_path / "gemini-key.txt", httpx.MockTransport(google.handle), waits=(0, 0))
    with TestClient(create_app(db, Ollama(local.transport), gemini=gemini), base_url="http://127.0.0.1:8765") as client:
        client.gemini = gemini
        yield client


def turn_on(client, key=KEY):
    return client.put("/api/settings", json={"gemini": True, "gemini_key": key})


def lose_internet(client, google):
    google.online, client.gemini._until = False, 0


def test_gemini_is_off_until_turned_on(client, google):
    assert start(client)["model"] == "qwen3.5:9b"
    assert not google.requests


def test_online_lesson_uses_gemini_and_works_without_ollama(client, google, local):
    local.running = False
    status = turn_on(client).json()
    assert status["ok"] and status["active"] == "gemini-flash-latest" and "not running" in status["backup_error"]
    assert status["gemini"]["models"] == ["gemini-flash-latest", "gemini-9-pro"]
    problem = start(client)
    assert (problem["status"], problem["model"]) == ("ready", "gemini-flash-latest"), problem["error"]
    assert problem["verification"]["status"] == "passed"
    text = text_of(teach(client, problem["id"], 1))
    assert "Gemini explains." in text and "secret" not in text
    path, body = google.requests[-1]
    assert path.endswith("/models/gemini-flash-latest:streamGenerateContent")
    assert body["systemInstruction"] and body["contents"][-1]["role"] == "user"
    assert "temperature" not in body["generationConfig"]


def test_offline_uses_ollama(client, google, local):
    turn_on(client)
    lose_internet(client, google)
    status = client.get("/api/status").json()
    assert status["ok"] and status["active"] == "qwen3.5:9b" and status["gemini"]["reachable"] is False
    assert start(client)["model"] == "qwen3.5:9b"


def test_offline_without_ollama_explains_both(client, google, local):
    turn_on(client)
    lose_internet(client, google)
    local.running = False
    reply = client.post("/api/problems", json={"statement": STATEMENT})
    assert reply.status_code == 503
    assert "Gemini cannot be reached" in reply.json()["detail"] and "Ollama is not running" in reply.json()["detail"]


def test_internet_lost_while_preparing(client, google):
    turn_on(client)
    google.drop_after = 2
    problem = start(client)
    assert (problem["status"], problem["model"]) == ("ready", "qwen3.5:9b"), problem["error"]


def test_internet_lost_before_a_reply(client, google):
    turn_on(client)
    pid = start(client)["id"]
    google.drop_after = len(google.requests) + 1
    assert "Ollama explains." in text_of(teach(client, pid, 1))


def test_key_is_checked_kept_private_and_removed(client, tmp_path):
    file = tmp_path / "gemini-key.txt"
    assert client.put("/api/settings", json={"gemini_key": "short"}).status_code == 400
    wrong = turn_on(client, "AIzaWrong_key-1234567890")
    assert wrong.status_code == 503 and "did not accept" in wrong.json()["detail"] and not file.exists()
    saved = turn_on(client)
    assert file.read_text() == KEY and saved.json()["gemini"]["key_saved"] and KEY not in saved.text
    assert not client.put("/api/settings", json={"gemini_key": ""}).json()["gemini"]["key_saved"]
    assert not file.exists()
    assert "needs an API key" in client.get("/api/status").json()["error"]


def test_a_busy_reply_is_tried_again(client, google):
    turn_on(client)
    google.failures = [api_error(503, "overloaded"), api_error(429, "slow down")]
    assert start(client)["status"] == "ready"


def test_the_request_limit_is_shown_and_never_switches_silently(client, google, local):
    turn_on(client)
    google.failures = [api_error(429, "quota")] * 3
    problem = start(client)
    assert problem["status"] == "failed" and "request limit" in problem["error"]
    assert not local.requests


@pytest.mark.parametrize("finish, message", [("SAFETY", "declined"), ("MAX_TOKENS", "cut off"),
                                             (None, "before finishing"), ("RECITATION", "existing text")])
def test_a_reply_that_ends_badly_is_an_error(client, google, finish, message):
    turn_on(client)
    pid = start(client)["id"]
    google.finish = finish
    assert message in events(teach(client, pid, 1))[-1]["error"]


def test_a_cut_off_plan_is_asked_again_shorter(client, google):
    turn_on(client)
    google.finish = "MAX_TOKENS"
    problem = start(client)
    assert problem["status"] == "failed" and "be shorter" in problem["error"]
    assert "be shorter" in google.requests[1][1]["contents"][-1]["parts"][0]["text"]
