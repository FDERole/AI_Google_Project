"""FastAPI app. Serves the page and a small JSON API on this computer only."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import hardware, lessons
from .db import Database
from .ollama import Ollama, OllamaError, model_missing
from .plan import Plan, PlanError, make_plan
from .runner import run_code

STATIC = Path(__file__).resolve().parent.parent / "static"
PORT = 8765
log = logging.getLogger("dsa_tutor")


class NewProblem(BaseModel):
    statement: str = Field(min_length=20, max_length=8_000)


class Move(BaseModel):
    stage: int = Field(ge=1, le=lessons.LAST_STAGE)


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)


class Settings(BaseModel):
    model: str | None = Field(default=None, min_length=1, max_length=200)
    thinking: bool | None = None


def short_title(statement):
    return next((line.strip() for line in statement.splitlines() if line.strip()), "Untitled")[:80]


def create_app(database=None, ollama=None):
    db = database or Database()
    llm = ollama or Ollama()
    tasks, progress = {}, {}

    @asynccontextmanager
    async def lifespan(_app):
        db.fail_interrupted()
        yield
        running = list(tasks.values())
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        await llm.close()

    # The interactive API docs load files from a CDN, so they are off.
    app = FastAPI(title="DSA Tutor", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        """This app runs code, so other websites open in the browser must not be able to call it."""
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if host.rpartition(":")[0] not in ("127.0.0.1", "localhost") or \
                (origin is not None and origin != f"http://{host}"):
            return JSONResponse({"detail": "Only this computer may use DSA Tutor."}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(OllamaError)
    async def ollama_failed(_request, exc):
        return JSONResponse({"detail": exc.message, "fix": exc.fix}, status_code=503)

    # helpers

    def chosen_model():
        return db.get_setting("model") or hardware.suggest(hardware.ram_gb(), hardware.vram_gb())

    async def ready_model():
        """The chosen model, or an error that says exactly how to fix it."""
        model = chosen_model()
        if model not in {m["name"] for m in await llm.models()}:
            raise model_missing(model)
        return model

    def make_chat(model, thinking, **options):
        # One context size for everything, because changing it makes Ollama load the model again.
        num_ctx = 16_384 if thinking else 8_192
        return lambda messages, **extra: llm.chat(model, messages, num_ctx=num_ctx, **options, **extra)

    async def teaching_chat():
        return make_chat(await ready_model(), db.get_setting("thinking", False))

    def load(problem_id):
        problem = db.get_problem(problem_id)
        if problem is None:
            raise HTTPException(404, "That problem does not exist.")
        return problem

    def can_see(problem, stage):
        return stage <= problem["max_stage"] or (stage == 8 and problem["code_unlocked"])

    def open_stage(problem_id, stage):
        problem = load(problem_id)
        if problem["status"] != "ready":
            raise HTTPException(409, "This lesson is not ready yet.")
        if not 1 <= stage <= lessons.LAST_STAGE or not can_see(problem, stage):
            raise HTTPException(403, "Finish the earlier steps first.")
        return problem, Plan.model_validate(problem["plan"])

    def last_idea(problem_id):
        ideas = [m["question"] for m in db.get_messages(problem_id, 2) if m["kind"] == "idea"]
        return ideas[-1] if ideas else None

    def public(problem):
        """What the browser may know. The plan stays on the server, so later steps cannot leak."""
        result = {key: problem[key] for key in
                  ("id", "title", "statement", "status", "error", "current_stage", "max_stage", "model")}
        result["code_unlocked"] = bool(problem["code_unlocked"])
        result["progress"] = progress.get(problem["id"])
        if problem["status"] == "ready":
            result["verification"] = lessons.verification(problem["report"])
        return result

    def stream(texts, save):
        """Send text as it is generated, one JSON event per line. Save it only if it completed."""
        async def events():
            parts = []
            try:
                async for text in texts:
                    parts.append(text)
                    yield json.dumps({"text": text}) + "\n"
                if not "".join(parts).strip():
                    raise OllamaError("The model sent an empty reply.", "Try again.")
                save("".join(parts))
                yield json.dumps({"done": True}) + "\n"
            except OllamaError as exc:
                yield json.dumps({"error": exc.message, "fix": exc.fix}) + "\n"
            except Exception:
                log.exception("Could not finish a reply")
                yield json.dumps({"error": "Something went wrong in the app.",
                                  "fix": "Try again. The terminal shows the details."}) + "\n"
        return StreamingResponse(events(), media_type="application/x-ndjson")

    async def prepare(problem_id, statement, model):
        def report(label, attempt, characters):
            progress[problem_id] = {"label": label, "attempt": attempt + 1, "characters": characters}
        thinking = db.get_setting("thinking", False)
        chat = make_chat(model, thinking, think=thinking, temperature=0.1,
                         num_predict=10_000 if thinking else 4_096)
        try:
            plan, tests = await make_plan(statement, lambda messages, schema: chat(messages, schema=schema), report)
            report("Running the code on the example", 0, 0)
            spec = plan.spec
            trace = await asyncio.to_thread(
                run_code, plan.solution.optimal.code, spec.function_name, spec.examples[0].args,
                param_kinds=[p.kind for p in spec.params], return_kind=spec.return_kind, trace=True)
            db.update_problem(problem_id, status="ready", title=spec.title[:120], plan=plan.model_dump(), trace=trace,
                              report=tests)
        except OllamaError as exc:
            db.update_problem(problem_id, status="failed", error=f"{exc.message}\n\n{exc.fix}")
        except PlanError as exc:
            db.update_problem(problem_id, status="failed", error=str(exc))
        except Exception:
            log.exception("Planning failed")
            db.update_problem(problem_id, status="failed",
                              error="Something went wrong in the app. The terminal shows the details.")
        finally:
            progress.pop(problem_id, None)
            tasks.pop(problem_id, None)

    def start_planning(problem_id, statement, model):
        progress[problem_id] = {"label": "Starting the model", "attempt": 1, "characters": 0}
        tasks[problem_id] = asyncio.create_task(prepare(problem_id, statement, model))

    # status and settings

    @app.get("/api/status")
    async def status():
        model = chosen_model()
        result = {"model": model, "thinking": db.get_setting("thinking", False), "models": [],
                  "ok": False, "error": None, "fix": None}
        try:
            result["models"] = await llm.models()
            if model not in {m["name"] for m in result["models"]}:
                raise model_missing(model)
            result["ok"] = True
        except OllamaError as exc:
            result["error"], result["fix"] = exc.message, exc.fix
        return result

    @app.put("/api/settings")
    async def save_settings(settings: Settings):
        if settings.model is not None:
            if settings.model not in {m["name"] for m in await llm.models()}:
                raise model_missing(settings.model)
            db.set_setting("model", settings.model)
        if settings.thinking is not None:
            db.set_setting("thinking", settings.thinking)
        return await status()

    # problems

    @app.get("/api/problems")
    async def list_problems():
        return db.list_problems()

    @app.post("/api/problems", status_code=201)
    async def add_problem(new: NewProblem):
        statement = new.statement.strip()
        model = await ready_model()
        problem_id = db.add_problem(short_title(statement), statement, model)
        start_planning(problem_id, statement, model)
        return public(load(problem_id))

    @app.get("/api/problems/{problem_id}")
    async def get_problem(problem_id: int):
        return public(load(problem_id))

    @app.delete("/api/problems/{problem_id}", status_code=204)
    async def delete_problem(problem_id: int):
        load(problem_id)
        if task := tasks.get(problem_id):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        db.delete_problem(problem_id)

    @app.post("/api/problems/{problem_id}/retry")
    async def retry(problem_id: int):
        problem = load(problem_id)
        verified = problem["report"] and problem["report"]["status"] == "passed"
        if problem["status"] == "planning" or (problem["status"] == "ready" and verified):
            raise HTTPException(409, "Only a failed or unverified lesson can be prepared again.")
        model = await ready_model()
        db.reset_lesson(problem_id)
        db.update_problem(problem_id, model=model)
        start_planning(problem_id, problem["statement"], model)
        return public(load(problem_id))

    @app.post("/api/problems/{problem_id}/next")
    async def next_stage(problem_id: int, move: Move):
        """Unlock the step after `stage`. Repeating the same request is harmless."""
        problem, _ = open_stage(problem_id, move.stage)
        target = min(move.stage + 1, lessons.LAST_STAGE)
        if move.stage <= problem["max_stage"]:
            db.update_problem(problem_id, current_stage=target, max_stage=max(problem["max_stage"], target))
        return public(load(problem_id))

    @app.post("/api/problems/{problem_id}/goto")
    async def go_to(problem_id: int, move: Move):
        open_stage(problem_id, move.stage)
        db.update_problem(problem_id, current_stage=move.stage)
        return public(load(problem_id))

    @app.post("/api/problems/{problem_id}/show-code")
    async def show_code(problem_id: int):
        open_stage(problem_id, 1)
        db.update_problem(problem_id, code_unlocked=1, current_stage=8)
        return public(load(problem_id))

    # lesson steps

    @app.get("/api/problems/{problem_id}/stages/{stage}")
    async def stage_saved(problem_id: int, stage: int):
        open_stage(problem_id, stage)
        return {"content": db.get_stage(problem_id, stage), "messages": db.get_messages(problem_id, stage)}

    @app.post("/api/problems/{problem_id}/stages/{stage}/teach")
    async def teach(problem_id: int, stage: int):
        problem, plan = open_stage(problem_id, stage)
        # Steps 2, 5, 6 and 8 come straight from the plan and need no model.
        chat = await teaching_chat() if stage in (1, 3, 4, 7) else None
        return stream(lessons.stage_text(problem, plan, stage, chat, last_idea(problem_id)),
                      lambda text: db.save_stage(problem_id, stage, text))

    async def reply(problem_id, stage, kind, shown, request):
        problem, plan = open_stage(problem_id, stage)
        chat = await teaching_chat()
        idea = last_idea(problem_id)
        history = db.get_messages(problem_id, stage)[-4:]
        messages = lessons.prompt(problem, plan, stage, request, db.get_stage(problem_id, stage) or "", history, idea)
        known = "\n".join([problem["statement"], idea or "", shown])
        texts = lessons.redacted(chat(messages), plan, stage, known)
        return stream(texts, lambda text: db.add_message(problem_id, stage, kind, shown, text))

    @app.post("/api/problems/{problem_id}/stages/{stage}/simplify")
    async def simplify(problem_id: int, stage: int):
        return await reply(problem_id, stage, "simplify", "Explain more simply", lessons.SIMPLIFY)

    @app.post("/api/problems/{problem_id}/stages/{stage}/ask")
    async def ask(problem_id: int, stage: int, question: Question):
        return await reply(problem_id, stage, "question", question.text, question.text)

    @app.post("/api/problems/{problem_id}/idea")
    async def idea(problem_id: int, question: Question):
        return await reply(problem_id, 2, "idea", question.text, lessons.CRITIQUE.format(idea=question.text))

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
