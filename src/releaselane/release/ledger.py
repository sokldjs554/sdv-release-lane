"""Durable record of runs, approvals and releases in SQLite.

Adapted from RDL TestBridge `team/workflow.py`: BEGIN IMMEDIATE transactions and the
digest-bound approval. New here: the hash-chained event log, release rows with an
idempotency key, bench state and the process registry used for crash recovery.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

# A release that was replaced keeps the state `active`; which one is running is the bench row's `active` column.
TERMINAL = ("active", "rolled_back", "failed", "interrupted")
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, case_id TEXT NOT NULL, evidence TEXT NOT NULL, decision TEXT NOT NULL,
  artifact TEXT, created_at TEXT NOT NULL, actor TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
  run_id TEXT PRIMARY KEY REFERENCES runs(id), evidence TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS benches (
  name TEXT PRIMARY KEY, vss TEXT NOT NULL, broker TEXT NOT NULL, active INTEGER, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT, bench TEXT NOT NULL REFERENCES benches(name), run_id TEXT NOT NULL,
  artifact TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, key TEXT NOT NULL, actor TEXT NOT NULL,
  previous INTEGER, started_at TEXT NOT NULL, finished_at TEXT, detail TEXT NOT NULL DEFAULT '{}',
  UNIQUE (bench, key));
CREATE TABLE IF NOT EXISTS processes (
  bench TEXT NOT NULL, role TEXT NOT NULL, pid INTEGER NOT NULL, port INTEGER NOT NULL, tag TEXT NOT NULL,
  PRIMARY KEY (bench, role));
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  subject TEXT NOT NULL, detail TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Ledger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    @contextmanager
    def write(self):
        """One writer at a time: the lock is taken before the first read, so checks cannot go stale."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def read(self, sql: str, args: tuple = ()) -> list[dict]:
        with closing(self._connect()) as conn:
            return [dict(row) for row in conn.execute(sql, args)]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.read(sql, args)
        return rows[0] if rows else None

    @staticmethod
    def event(conn, actor: str, action: str, subject: str, detail: dict | None = None) -> None:
        row = conn.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else "0" * 64
        at, body = now(), _json(detail or {})
        digest = hashlib.sha256("\n".join([prev, at, actor, action, subject, body]).encode()).hexdigest()
        conn.execute("INSERT INTO events(at,actor,action,subject,detail,prev,hash) VALUES(?,?,?,?,?,?,?)",
                     (at, actor, action, subject, body, prev, digest))

    def verify_chain(self) -> tuple[bool, int]:
        """Recompute every event hash. Returns (intact, number of events)."""
        prev, count = "0" * 64, 0
        for row in self.read("SELECT * FROM events ORDER BY seq"):
            body = "\n".join([prev, row["at"], row["actor"], row["action"], row["subject"], row["detail"]])
            if row["prev"] != prev or hashlib.sha256(body.encode()).hexdigest() != row["hash"]:
                return False, count
            prev, count = row["hash"], count + 1
        return True, count

    # --- runs and approvals ----------------------------------------------------

    def save_run(self, run_id: str, run: dict, actor: str) -> None:
        with self.write() as conn:
            conn.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                         (run_id, run["case"]["id"], run["evidence_sha256"], run["gate"]["decision"],
                          run["candidate"]["digest"], now(), actor, _json(run)))
            self.event(conn, actor, "verify", run_id, {"case": run["case"]["id"], "decision": run["gate"]["decision"],
                                                       "evidence": run["evidence_sha256"],
                                                       "artifact": run["candidate"]["digest"]})

    def run(self, run_id: str) -> dict | None:
        row = self.one("SELECT data FROM runs WHERE id=?", (run_id,))
        return json.loads(row["data"]) if row else None

    def events(self, limit: int = 200) -> list[dict]:
        rows = self.read("SELECT seq,at,actor,action,subject,detail,hash FROM events ORDER BY seq DESC LIMIT ?", (limit,))
        return [{**row, "detail": json.loads(row["detail"])} for row in rows]

    def releases(self, bench: str | None = None, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM releases" + (" WHERE bench=?" if bench else "") + " ORDER BY id DESC LIMIT ?"
        rows = self.read(sql, (bench, limit) if bench else (limit,))
        return [{**row, "detail": json.loads(row["detail"])} for row in rows]
