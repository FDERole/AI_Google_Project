"""SQLite storage. Standard library only: setup imports this too."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "tutor.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planning',      -- planning | ready | failed
    error TEXT,                                   -- why planning failed
    plan TEXT,                                    -- validated Plan as JSON
    trace TEXT,                                   -- result of tracing the optimal code
    report TEXT,                                  -- test report from verify.py
    model TEXT,
    current_stage INTEGER NOT NULL DEFAULT 1,     -- where the user is
    max_stage INTEGER NOT NULL DEFAULT 1,         -- furthest step unlocked one by one
    code_unlocked INTEGER NOT NULL DEFAULT 0,     -- used "Show full code now"
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS stages (
    problem_id INTEGER NOT NULL REFERENCES problems(id) ON DELETE CASCADE,
    stage INTEGER NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (problem_id, stage)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id INTEGER NOT NULL REFERENCES problems(id) ON DELETE CASCADE,
    stage INTEGER NOT NULL,
    kind TEXT NOT NULL,                           -- idea | simplify | question
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Database:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(SCHEMA)
            if "report" not in {row["name"] for row in con.execute("PRAGMA table_info(problems)")}:
                con.execute("ALTER TABLE problems ADD COLUMN report TEXT")  # made by phase 1
        if os.name == "posix":
            self.path.chmod(0o600)

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    # settings
    def get_setting(self, key, default=None):
        with self._connect() as con:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key, value):
        with self._connect() as con:
            con.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, json.dumps(value)))

    # problems
    def add_problem(self, title, statement, model):
        with self._connect() as con:
            return con.execute("INSERT INTO problems (title, statement, model) VALUES (?, ?, ?)",
                               (title, statement, model)).lastrowid

    def get_problem(self, problem_id):
        with self._connect() as con:
            row = con.execute("SELECT * FROM problems WHERE id = ?", (problem_id,)).fetchone()
        if row is None:
            return None
        problem = dict(row)
        for key in ("plan", "trace", "report"):
            problem[key] = json.loads(problem[key]) if problem[key] else None
        return problem

    def list_problems(self):
        with self._connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT id, title, status, current_stage, max_stage, code_unlocked, updated_at "
                "FROM problems ORDER BY updated_at DESC, id DESC")]

    def update_problem(self, problem_id, **fields):
        for key in ("plan", "trace", "report"):
            if fields.get(key) is not None:
                fields[key] = json.dumps(fields[key])
        sets = ", ".join(f"{key} = ?" for key in fields)  # keys come from our own code only
        with self._connect() as con:
            con.execute(f"UPDATE problems SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (*fields.values(), problem_id))

    def delete_problem(self, problem_id):
        with self._connect() as con:
            con.execute("DELETE FROM problems WHERE id = ?", (problem_id,))

    def reset_lesson(self, problem_id):
        """Start again from step 1. Used when a new plan replaces the old one."""
        with self._connect() as con:
            con.execute("DELETE FROM stages WHERE problem_id = ?", (problem_id,))
            con.execute("DELETE FROM messages WHERE problem_id = ?", (problem_id,))
            con.execute("UPDATE problems SET status = 'planning', error = NULL, plan = NULL, trace = NULL, report = NULL, "
                        "current_stage = 1, max_stage = 1, code_unlocked = 0 WHERE id = ?", (problem_id,))

    def fail_interrupted(self):
        with self._connect() as con:
            con.execute("UPDATE problems SET status = 'failed', error = ? WHERE status = 'planning'",
                        ("The app was closed while this lesson was being prepared. Press Try again.",))

    # lesson content
    def get_stage(self, problem_id, stage):
        with self._connect() as con:
            row = con.execute("SELECT content FROM stages WHERE problem_id = ? AND stage = ?",
                              (problem_id, stage)).fetchone()
        return row["content"] if row else None

    def save_stage(self, problem_id, stage, content):
        with self._connect() as con:
            con.execute("INSERT INTO stages VALUES (?, ?, ?) ON CONFLICT(problem_id, stage) "
                        "DO UPDATE SET content = excluded.content", (problem_id, stage, content))

    def get_messages(self, problem_id, stage):
        with self._connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT kind, question, answer FROM messages WHERE problem_id = ? AND stage = ? ORDER BY id",
                (problem_id, stage))]

    def add_message(self, problem_id, stage, kind, question, answer):
        with self._connect() as con:
            con.execute("INSERT INTO messages (problem_id, stage, kind, question, answer) VALUES (?, ?, ?, ?, ?)",
                        (problem_id, stage, kind, question, answer))
