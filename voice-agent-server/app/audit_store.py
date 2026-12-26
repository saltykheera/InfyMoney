from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from loguru import logger

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "conversation_audit.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConversationAuditStore:
    """Thread-safe SQLite WAL store for voice and text conversation audit trails."""

    def __init__(self, db_path: Path | str = _DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS conversation_sessions (
                        session_id TEXT PRIMARY KEY,
                        app TEXT NOT NULL,
                        language TEXT,
                        started_at TEXT NOT NULL,
                        ended_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS conversation_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        app TEXT NOT NULL,
                        turn INTEGER NOT NULL DEFAULT 0,
                        role TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        content TEXT NOT NULL DEFAULT '',
                        tool_name TEXT,
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_conv_events_session
                        ON conversation_events(session_id, id);
                    CREATE INDEX IF NOT EXISTS idx_conv_events_created
                        ON conversation_events(created_at DESC);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def start_session(self, session_id: str, app: str, language: str | None = None) -> None:
        try:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO conversation_sessions (session_id, app, language, started_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (session_id, app, language, _utc_now()),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception as exc:
            logger.warning("Audit start_session failed: {}", exc)

    def end_session(self, session_id: str) -> None:
        try:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE conversation_sessions SET ended_at = ? WHERE session_id = ?",
                        (_utc_now(), session_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception as exc:
            logger.warning("Audit end_session failed: {}", exc)

    def log_event(
        self,
        *,
        session_id: str,
        app: str,
        role: str,
        event_type: str,
        content: str = "",
        turn: int = 0,
        tool_name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            meta_str = json.dumps(metadata or {}, ensure_ascii=False, default=str)
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO conversation_sessions (session_id, app, started_at)
                        VALUES (?, ?, ?)
                        """,
                        (session_id, app, _utc_now()),
                    )
                    conn.execute(
                        """
                        INSERT INTO conversation_events
                            (session_id, app, turn, role, event_type, content, tool_name, metadata_json, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            session_id,
                            app,
                            turn,
                            role,
                            event_type,
                            content,
                            tool_name,
                            meta_str,
                            _utc_now(),
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception as exc:
            logger.warning("Audit log_event failed: {}", exc)

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        limit = max(1, min(100, limit))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT s.session_id, s.app, s.language, s.started_at, s.ended_at,
                           COUNT(e.id) AS event_count
                    FROM conversation_sessions s
                    LEFT JOIN conversation_events e ON e.session_id = s.session_id
                    GROUP BY s.session_id
                    ORDER BY s.started_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_session_events(self, session_id: str, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(500, limit))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, session_id, app, turn, role, event_type, content, tool_name, metadata_json, created_at
                    FROM conversation_events
                    WHERE session_id = ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (session_id, limit),
                ).fetchall()
                out = []
                for r in rows:
                    item = dict(r)
                    try:
                        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
                    except Exception:
                        item["metadata"] = {}
                    out.append(item)
                return out
            finally:
                conn.close()


audit_store = ConversationAuditStore()
