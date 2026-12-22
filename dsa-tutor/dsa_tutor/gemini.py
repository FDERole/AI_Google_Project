"""Client for Google Gemini, used while there is internet if the user turned it on in Settings."""
import asyncio
import json
import os
import re
import time
from pathlib import Path

import httpx

from .ollama import OllamaError

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT = "gemini-flash-latest"  # Google keeps this name pointed at a recent Flash model
KEYS_PAGE = "https://aistudio.google.com/apikey"
TURN_OFF = "Or turn Gemini off in Settings to use Ollama."
OTHER_KINDS = re.compile(r"image|tts|live|audio|embedding|robotics|computer")  # models that do not chat in text
WAITS = (5, 20)  # seconds before trying again when Gemini is busy


class GeminiUnavailable(OllamaError):
    """There is no connection to Gemini, so Ollama should be used instead."""


class Busy(OllamaError):
    """Worth waiting a few seconds for."""


def is_gemini(model):
    return bool(re.fullmatch(r"gemini-[\w.-]+", model or ""))  # Ollama's names always contain a colon


def no_connection():
    return GeminiUnavailable("The connection to Gemini was lost.", "Try again. Without internet, Ollama is used.")


def explain(status, raw):
    """Turn an error reply into a message with an exact fix."""
    try:
        error = json.loads(raw)
        error = (error[0] if isinstance(error, list) else error)["error"]
        message = str(error.get("message", ""))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        error, message = {}, ""
    if "API_KEY_INVALID" in json.dumps(error) or status == 401:
        return OllamaError("Google did not accept the API key.",
                           f"Copy your key from {KEYS_PAGE} and paste it in Settings. {TURN_OFF}")
    if status == 403:
        return OllamaError(f"Your API key may not use Gemini. {message[:300]}".strip(),
                           f"Check the key at {KEYS_PAGE}. {TURN_OFF}")
    if status == 404:
        return OllamaError("This Gemini model is not available.", f"Choose another Gemini model in Settings. {TURN_OFF}")
    if status == 429:
        return Busy("You have reached the request limit of your Gemini key.",
                    "Wait a minute, then try again. If it still fails, today's limit may be used up: choose another "
                    f"Gemini model in Settings. {TURN_OFF}")
    if status >= 500:
        return Busy("Gemini is busy or has a problem right now.", f"Try again in a minute. {TURN_OFF}")
    return OllamaError(f"Gemini refused the request: {message[:300] or status}", f"Try again. {TURN_OFF}")


def all_required(schema):
    """Without this, the model may leave fields out."""
    out = dict(schema)
    if "properties" in out:
        out["properties"] = {name: all_required(child) for name, child in out["properties"].items()}
        out["required"] = list(out["properties"])
    if "items" in out:
        out["items"] = all_required(out["items"])
    return out


def finished(reason):
    """Raise an error if the reply did not end normally."""
    if reason == "STOP":
        return
    if reason is None:
        raise OllamaError("Gemini stopped before finishing its reply.", "Try again.")
    if reason == "MAX_TOKENS":
        raise OllamaError("Gemini's reply was too long and was cut off.", "Try again.",
                          retry="the reply was too long and was cut off, so be shorter")
    if reason == "RECITATION":
        raise OllamaError("Gemini stopped because its reply was too close to an existing text.", "Try again.",
                          retry="the reply was too close to an existing text, so use your own words and variable names")
    if reason == "MALFORMED_RESPONSE":
        raise OllamaError("Gemini's reply could not be read.", "Try again.", retry="the reply was malformed")
    raise OllamaError(f"Gemini declined to answer this ({reason}).", f"Change the text and try again. {TURN_OFF}")


class Gemini:
    def __init__(self, key_file, transport=None, waits=WAITS):
        self._key_file, self._waits = Path(key_file), waits
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(300, connect=5))
        self._until, self._result = 0, None  # the last check

    async def close(self):
        await self._client.aclose()

    # The key is never sent to the browser. It goes to Google in a header, so it cannot end up in a logged address.

    def key(self):
        try:
            return self._key_file.read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            return None

    async def save_key(self, key):
        """Save a key that works. If Gemini cannot be asked now, save it unchecked."""
        try:
            await self._list(key)
        except (GeminiUnavailable, Busy):
            pass
        self._key_file.touch(mode=0o600)
        if os.name == "posix":
            self._key_file.chmod(0o600)
        self._key_file.write_text(key, encoding="utf-8")
        self._until = 0

    def remove_key(self):
        self._key_file.unlink(missing_ok=True)
        self._until = 0

    async def _list(self, key):
        try:
            reply = await self._client.get(f"{BASE_URL}/models", params={"pageSize": 1000}, timeout=8,
                                           headers={"x-goog-api-key": key})
            if reply.status_code >= 400:
                raise explain(reply.status_code, reply.content)
            names = [m["name"].removeprefix("models/") for m in reply.json()["models"]
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
        except (httpx.TransportError, ValueError, KeyError, TypeError):  # also a hotel Wi-Fi login page
            raise no_connection() from None
        return sorted((n for n in names if is_gemini(n) and not OTHER_KINDS.search(n)), reverse=True)

    async def models(self):
        """The models this key can use, or an error if Gemini cannot be used now. Kept for a short time."""
        key = self.key()
        if not key:
            raise OllamaError("Gemini needs an API key.",
                              f"Copy your key from {KEYS_PAGE} and paste it in Settings. {TURN_OFF}")
        if time.monotonic() >= self._until:
            try:
                self._result = await self._list(key)
            except OllamaError as exc:
                self._result = exc
            self._until = time.monotonic() + (10 if isinstance(self._result, OllamaError) else 60)
        if isinstance(self._result, OllamaError):
            raise type(self._result)(self._result.message, self._result.fix)
        return self._result

    async def chat(self, model, messages, *, schema=None):
        """Yield the reply's text as it is generated."""
        config = {"maxOutputTokens": 32_768}  # this includes the model's thinking
        if schema:
            config |= {"responseMimeType": "application/json", "responseJsonSchema": all_required(schema)}
        body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                             for m in messages if m["role"] != "system"],
                "generationConfig": config}
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        for wait in (*self._waits, None):
            started = False
            try:
                async for text in self._stream(model, body):
                    started = True
                    yield text
                return
            except Busy:
                if started or wait is None:
                    raise
            await asyncio.sleep(wait)

    async def _stream(self, model, body):
        reason = None
        try:
            async with self._client.stream("POST", f"{BASE_URL}/models/{model}:streamGenerateContent",
                                           params={"alt": "sse"}, json=body,
                                           headers={"x-goog-api-key": self.key() or ""}) as reply:
                if reply.status_code != 200:
                    raise explain(reply.status_code, await reply.aread())
                async for line in reply.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = json.loads(line[5:])
                    if "error" in chunk:
                        raise explain(chunk["error"].get("code", 500), line[5:])
                    if blocked := chunk.get("promptFeedback", {}).get("blockReason"):
                        finished(blocked)
                    for candidate in chunk.get("candidates", [])[:1]:
                        for part in candidate.get("content", {}).get("parts", []):
                            if part.get("text") and not part.get("thought"):
                                yield part["text"]
                        reason = candidate.get("finishReason") or reason
        except httpx.TransportError:
            self._until = 0
            raise no_connection() from None
        except ValueError:
            raise OllamaError("Gemini sent a reply that could not be read.", "Try again.") from None
        finished(reason)
