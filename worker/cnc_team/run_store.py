"""Локальная очередь и неизменяемые входы для API и одного воркера."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel


RunStatus = Literal["queued", "running", "completed", "blocked", "needs_engineer", "failed"]
Mode = Literal["live", "fixture"]


class RunRecord(BaseModel):
    run_id: UUID
    parent_run_id: UUID | None
    part_id: str
    revision: str
    mode: Mode
    include_sketches: bool = False
    status: RunStatus
    created_at: datetime
    updated_at: datetime
    reason: str | None
    error_code: str | None


class RunConflict(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    seq INTEGER PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE,
                    parent_run_id TEXT REFERENCES jobs(run_id),
                    part_id TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    mode TEXT NOT NULL CHECK (mode IN ('live', 'fixture')),
                    include_sketches INTEGER NOT NULL DEFAULT 0 CHECK (include_sketches IN (0, 1)),
                    status TEXT NOT NULL CHECK (status IN
                        ('queued', 'running', 'completed', 'blocked', 'needs_engineer', 'failed')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    reason TEXT,
                    error_code TEXT,
                    request_key TEXT UNIQUE,
                    request_hash TEXT NOT NULL
                )
            """)
            if "include_sketches" not in {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}:
                conn.execute("ALTER TABLE jobs ADD COLUMN include_sketches INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, seq)")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.root / "jobs.sqlite3", timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def directory(self, run_id: UUID) -> Path:
        return self.root / "runs" / str(run_id)

    def input_root(self, job: RunRecord) -> Path:
        while job.parent_run_id is not None:
            parent = self.get(job.parent_run_id)
            if parent is None:
                raise ValueError("Исходный запуск не найден.")
            job = parent
        folder = self.directory(job.run_id)
        relative = (folder / "input-root.txt").read_text(encoding="utf-8")
        root = (folder / relative).resolve()
        if not root.is_relative_to(folder / "inputs"):
            raise ValueError("У запуска повреждён путь к снимку входов.")
        return root

    @staticmethod
    def _record(row: sqlite3.Row | None) -> RunRecord | None:
        return RunRecord.model_validate(dict(row)) if row is not None else None

    def get(self, run_id: UUID) -> RunRecord | None:
        with self.connect() as conn:
            return self._record(conn.execute("SELECT * FROM jobs WHERE run_id = ?", (str(run_id),)).fetchone())

    def list(self, limit: int, offset: int) -> list[RunRecord]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY seq DESC LIMIT ? OFFSET ?", (limit, offset))
            return [self._record(row) for row in rows]

    def enqueue(self, *, part_id: str, revision: str, mode: Mode, payload: bytes,
                parent: RunRecord | None = None, key: str | None = None,
                include_sketches: bool = False) -> RunRecord:
        parent_id = str(parent.run_id) if parent else None
        if parent is not None:
            include_sketches = parent.include_sketches
        identity = [part_id, revision, mode, parent_id]
        if include_sketches:
            identity.append(True)
        meta = json.dumps(identity, ensure_ascii=False).encode()
        digest = sha256(meta + b"\0" + payload).hexdigest()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if key is not None:
                existing = conn.execute("SELECT * FROM jobs WHERE request_key = ?", (key,)).fetchone()
                if existing is not None:
                    if existing["request_hash"] != digest:
                        raise RunConflict("Ключ идемпотентности уже связан с другим запросом.")
                    return self._record(existing)
            run_id = uuid4()
            folder = self.directory(run_id)
            folder.mkdir(parents=True, exist_ok=False)
            (folder / ("change.csv" if parent else "bundle.zip")).write_bytes(payload)
            now = _now()
            row = conn.execute("""
                INSERT INTO jobs (run_id, parent_run_id, part_id, revision, mode, include_sketches, status,
                                  created_at, updated_at, request_key, request_hash)
                VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?) RETURNING *
            """, (str(run_id), parent_id, part_id, revision, mode, include_sketches,
                  now, now, key, digest)).fetchone()
            return self._record(row)

    def claim(self) -> RunRecord | None:
        with self.connect() as conn:
            return self._record(conn.execute("""
                UPDATE jobs SET status = 'running', updated_at = ?
                WHERE seq = (SELECT seq FROM jobs WHERE status = 'queued' ORDER BY seq LIMIT 1)
                RETURNING *
            """, (_now(),)).fetchone())

    def finish(self, run_id: UUID, status: RunStatus, reason: str, error_code: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute("""
                UPDATE jobs SET status = ?, updated_at = ?, reason = ?, error_code = ?
                WHERE run_id = ? AND status = 'running'
            """, (status, _now(), reason, error_code, str(run_id)))

    def recover_interrupted(self) -> None:
        with self.connect() as conn:
            conn.execute("""
                UPDATE jobs SET status = 'failed', updated_at = ?, error_code = 'INTERRUPTED',
                    reason = 'Воркер остановился во время расчёта. Создайте новый запуск.'
                WHERE status = 'running'
            """, (_now(),))
