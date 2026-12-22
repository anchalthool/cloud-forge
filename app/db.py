"""SQLite persistence: requests, their lifecycle state, and an audit log.

Design notes
------------
* One short-lived connection per operation, so the repository is safe to use
  from FastAPI's thread pool and from background tasks.
* Status changes go through `transition()`, a single conditional UPDATE
  (`... WHERE status IN (...)`). Two concurrent `/deploy` calls cannot both
  win: the second one sees `rowcount == 0` and is rejected.
* Every state change also appends a row to `request_events`, giving an audit
  trail of who did what and when.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.models import Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS iac_requests (
    request_id           TEXT PRIMARY KEY,
    user_request         TEXT NOT NULL,
    template_type        TEXT NOT NULL,
    status               TEXT NOT NULL,
    template             TEXT,
    template_sha256      TEXT,
    generation_attempts  INTEGER NOT NULL DEFAULT 0,
    checks               TEXT,
    requires_iam         INTEGER NOT NULL DEFAULT 0,
    plan_summary         TEXT,
    plan_output          TEXT,
    plan_artifact_sha256 TEXT,
    change_set_id        TEXT,
    stack_name           TEXT,
    approved_by          TEXT,
    approved_at          TEXT,
    rejected_by          TEXT,
    rejection_reason     TEXT,
    s3_path              TEXT,
    deployment           TEXT,
    error                TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_iac_requests_status ON iac_requests(status);

CREATE TABLE IF NOT EXISTS request_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT NOT NULL REFERENCES iac_requests(request_id),
    created_at  TEXT NOT NULL,
    event       TEXT NOT NULL,
    actor       TEXT,
    detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_request_events_request ON request_events(request_id);

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    template_type TEXT NOT NULL,
    busy INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    request_id TEXT REFERENCES iac_requests(request_id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_conversation ON chat_messages(conversation_id, id);
"""

JSON_COLUMNS = {"checks", "plan_summary", "deployment"}
BOOL_COLUMNS = {"requires_iam"}
COLUMNS = {
    "request_id", "user_request", "template_type", "status", "template",
    "template_sha256", "generation_attempts", "checks", "requires_iam",
    "plan_summary", "plan_output", "plan_artifact_sha256", "change_set_id",
    "stack_name", "approved_by", "approved_at", "rejected_by",
    "rejection_reason", "s3_path", "deployment", "error", "created_at",
    "updated_at",
}


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class NotFoundError(LookupError):
    pass


class Repository:
    # Column names interpolated into SQL always come from the fixed COLUMNS
    # allowlist (checked in _encode); values are always bound parameters.
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    # ------------------------------------------------------------------ setup
    def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---------------------------------------------------------- serialization
    @staticmethod
    def _encode(fields: dict[str, Any]) -> dict[str, Any]:
        unknown = set(fields) - COLUMNS
        if unknown:
            raise ValueError(f"Unknown columns: {sorted(unknown)}")
        out: dict[str, Any] = {}
        for key, value in fields.items():
            if isinstance(value, Status):
                value = value.value
            elif key in JSON_COLUMNS and value is not None:
                value = json.dumps(value, default=str)
            elif key in BOOL_COLUMNS:
                value = int(bool(value))
            elif hasattr(value, "value"):  # other enums, e.g. TemplateType
                value = value.value
            out[key] = value
        return out

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        for key in JSON_COLUMNS:
            if record.get(key):
                record[key] = json.loads(record[key])
        for key in BOOL_COLUMNS:
            record[key] = bool(record.get(key))
        return record

    # ------------------------------------------------------------------ CRUD
    def create(self, **fields: Any) -> dict[str, Any]:
        now = utcnow()
        fields.setdefault("created_at", now)
        fields.setdefault("updated_at", now)
        data = self._encode(fields)
        cols = ", ".join(data)
        params = ", ".join(f":{c}" for c in data)
        with self._connect() as conn:
            conn.execute(f"INSERT INTO iac_requests ({cols}) VALUES ({params})", data)  # noqa: S608
        return self.get(fields["request_id"])

    def get(self, request_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM iac_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(request_id)
        return self._decode(row)

    def list(self, status: Status | None = None, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM iac_requests"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (status.value,)
        query += " ORDER BY created_at DESC LIMIT ?"
        params += (limit,)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._decode(r) for r in rows]

    def update(self, request_id: str, **fields: Any) -> dict[str, Any]:
        fields["updated_at"] = utcnow()
        data = self._encode(fields)
        assignments = ", ".join(f"{c} = :{c}" for c in data)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE iac_requests SET {assignments} WHERE request_id = :_id",  # noqa: S608
                {**data, "_id": request_id},
            )
            if cur.rowcount == 0:
                raise NotFoundError(request_id)
        return self.get(request_id)

    def transition(
        self,
        request_id: str,
        from_statuses: Iterable[Status],
        to_status: Status,
        **fields: Any,
    ) -> bool:
        """Atomically move a request to `to_status` iff it is currently in one
        of `from_statuses`. Returns False (and changes nothing) otherwise."""
        allowed = [s.value for s in from_statuses]
        fields["status"] = to_status
        fields["updated_at"] = utcnow()
        data = self._encode(fields)
        assignments = ", ".join(f"{c} = :{c}" for c in data)
        placeholders = ", ".join(f":_s{i}" for i in range(len(allowed)))
        params = {**data, "_id": request_id, **{f"_s{i}": s for i, s in enumerate(allowed)}}
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE iac_requests SET {assignments} "  # noqa: S608
                f"WHERE request_id = :_id AND status IN ({placeholders})",
                params,
            )
            return cur.rowcount == 1

    # ------------------------------------------------------------- audit log
    def add_event(
        self,
        request_id: str,
        event: str,
        actor: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO request_events (request_id, created_at, event, actor, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                (request_id, utcnow(), event, actor,
                 json.dumps(detail, default=str) if detail is not None else None),
            )

    def events(self, request_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT created_at, event, actor, detail FROM request_events "
                "WHERE request_id = ? ORDER BY id",
                (request_id,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item["detail"]) if item["detail"] else None
            out.append(item)
        return out
