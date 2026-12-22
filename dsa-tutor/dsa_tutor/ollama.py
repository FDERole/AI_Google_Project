"""Small client for the local Ollama server."""
import json
import platform

import httpx

BASE_URL = "http://localhost:11434"


class OllamaError(Exception):
    def __init__(self, message, fix="", retry=""):
        """retry: what to tell the model, if asking again could help."""
        super().__init__(message)
        self.message, self.fix, self.retry = message, fix, retry


def start_fix():
    app = {"Darwin": "Open the Ollama app from Applications",
           "Windows": "Open Ollama from the Start menu"}.get(platform.system())
    command = "run this in a terminal and leave it open:\n\nollama serve"
    return f"{app}, or {command}" if app else command[0].upper() + command[1:]


def not_running():
    return OllamaError(f"Ollama is not running at {BASE_URL}.", start_fix())


def model_missing(model):
    return OllamaError(f"The model {model} is not installed.",
                       f"While online, run this in a terminal:\n\nollama pull {model}\n\n"
                       "Or choose an installed model in Settings.")


def is_local(model):
    """Ollama can list cloud models. They need the internet, so this app never uses them."""
    tag = model.get("name", "").rpartition(":")[2]
    return not (model.get("remote_host") or model.get("remote_model")
                or tag == "cloud" or tag.endswith("-cloud"))


class Ollama:
    def __init__(self, transport=None):
        # trust_env=False: never send local traffic through a system proxy.
        self._client = httpx.AsyncClient(
            base_url=BASE_URL, transport=transport, trust_env=False,
            # Loading a big model or reading a long prompt on a CPU can take minutes.
            timeout=httpx.Timeout(900, connect=5))

    async def close(self):
        await self._client.aclose()

    async def models(self):
        try:
            response = await self._client.get("/api/tags", timeout=10)
            response.raise_for_status()
            found = response.json().get("models") or []
        except httpx.TransportError:
            raise not_running() from None
        except (httpx.HTTPStatusError, ValueError, AttributeError) as exc:
            raise OllamaError(f"Ollama gave an unexpected reply: {exc}",
                              "Update Ollama, then restart it.") from None
        return [{"name": m["name"], "size": m.get("size", 0)} for m in found if is_local(m)]

    async def chat(self, model, messages, *, schema=None, think=False, num_ctx=8192,
                   num_predict=2048, temperature=0.3):
        """Yield the reply's text as it is generated."""
        body = {"model": model, "messages": messages, "stream": True, "think": think, "keep_alive": "30m",
                "options": {"num_ctx": num_ctx, "num_predict": num_predict, "temperature": temperature}}
        if schema:
            body["format"] = schema
        while True:
            try:
                async with self._client.stream("POST", "/api/chat", json=body) as response:
                    if response.status_code != 200:
                        detail = self._detail(await response.aread())
                        if response.status_code == 400 and "think" in detail.lower() and "think" in body:
                            del body["think"]  # this model has no thinking mode
                            continue
                        if response.status_code == 404:
                            raise model_missing(model)
                        raise OllamaError(f"Ollama error: {detail}", self._fix(detail))
                    finished = False
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except ValueError:
                            raise OllamaError("Ollama sent a reply that could not be read.", "Try again.") from None
                        if chunk.get("error"):
                            raise OllamaError(f"Ollama error: {chunk['error']}", self._fix(chunk["error"]))
                        text = (chunk.get("message") or {}).get("content", "")
                        if text:
                            yield text
                        if chunk.get("done"):
                            finished = True
                            if chunk.get("done_reason") == "length":
                                raise OllamaError("The model's reply was too long and was cut off.", "Try again.",
                                                  retry="the reply was too long and was cut off, so be shorter")
                    if not finished:
                        raise OllamaError("Ollama stopped before finishing its reply.", "Try again.")
                    return
            except httpx.ConnectError:
                raise not_running() from None
            except httpx.TimeoutException:
                raise OllamaError("The model took too long to reply.",
                                  "Try again, or choose a smaller model in Settings.") from None
            except httpx.TransportError:
                raise OllamaError("The connection to Ollama was lost.",
                                  "Check that Ollama is still running, then try again.") from None

    @staticmethod
    def _detail(raw):
        try:
            return str(json.loads(raw)["error"])
        except (ValueError, KeyError, TypeError):
            return raw.decode(errors="replace")[:300] or "unknown error"

    @staticmethod
    def _fix(detail):
        if "memory" in detail.lower():
            return "Close other apps, or choose a smaller model in Settings."
        return "Try again. If it keeps failing, restart Ollama."
