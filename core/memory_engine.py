"""Long-term memory on SQLite: profile, episodic errors, conversation history.

Three memories, one database:

* ``user_profile``        durable facts about the owner and his projects.
* ``episodic_errors``     every failed script plus the fix that worked, so the
                          same wall is never hit twice.
* ``conversation_history`` the running transcript, per session.

The engine is thread-safe: one connection, one lock, WAL journal.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

#: Words too common to be useful when matching a past failure.
_STOPWORDS = frozenset(
    """the and for with from that this than then them they there here have has
    had was were will would should could not you your his her its our their but
    are can did does doing into out off over under again further once about
    above below after before being between both each few more most other some
    such only own same too very just don now error errors line file code""".split()
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tokenize(text: str) -> List[str]:
    tokens = {t.lower() for t in _TOKEN_RE.findall(text or "")}
    return sorted(t for t in tokens if t not in _STOPWORDS)


class MemoryEngine:
    """Thread-safe SQLite memory with the three Stage 1 stores."""

    def __init__(self, db_path: Any, echo: bool = False) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._echo = echo
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        # Wait rather than raise "database is locked" when another thread or
        # process is mid-write: the 20-thread stress test depends on this.
        self._conn.execute("PRAGMA busy_timeout=10000")
        self._init_schema()

    # ------------------------------------------------------------- schema
    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profile (
                    key        TEXT PRIMARY KEY,
                    value      TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS episodic_errors (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    task       TEXT NOT NULL,
                    code       TEXT NOT NULL,
                    stderr     TEXT NOT NULL,
                    fix        TEXT,
                    created_at TEXT NOT NULL,
                    fixed_at   TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_episodic_task
                    ON episodic_errors (task);

                CREATE TABLE IF NOT EXISTS conversation_history (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role       TEXT NOT NULL,
                    content    TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_history_session
                    ON conversation_history (session_id, id);

                CREATE TABLE IF NOT EXISTS run_log (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind        TEXT NOT NULL,
                    subject     TEXT NOT NULL,
                    status      TEXT NOT NULL,
                    detail      TEXT NOT NULL DEFAULT '',
                    workflow_id TEXT NOT NULL DEFAULT '',
                    created_at  TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_run_log_kind
                    ON run_log (kind, id);
                """
            )
            self._conn.commit()

    # ------------------------------------------------------------ run log
    def record_run(self, kind: str, subject: str, status: str, *,
                   detail: str = "", workflow_id: str = "") -> int:
        """Write one line about something that actually ran.

        The memory this engine already held was written only by the LLM loop, so
        every workflow, saga, team dispatch and approval left nothing behind: the
        one place that could answer "what happened last night" was the place that
        was never told. This is the join - a durable, append-only line per event,
        written by whatever did the work rather than by whoever was chatting.
        """
        name = str(kind or "").strip()
        if not name:
            raise ValueError("record_run needs a kind")
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO run_log (kind, subject, status, detail, workflow_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (name, str(subject or ""), str(status or ""), str(detail or ""),
                 str(workflow_id or ""), _utc_now()),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def recent_runs(self, limit: int = 20, *, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        """The most recent run lines, newest first."""
        count = max(1, int(limit))
        with self._lock:
            if kind is None:
                rows = self._conn.execute(
                    "SELECT * FROM run_log ORDER BY id DESC LIMIT ?", (count,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM run_log WHERE kind = ? ORDER BY id DESC LIMIT ?",
                    (str(kind), count)).fetchall()
        return [dict(row) for row in rows]

    def format_recent_runs(self, limit: int = 10) -> str:
        """The run log as context for a prompt, oldest first, one line each."""
        rows = list(reversed(self.recent_runs(limit)))
        if not rows:
            return ""
        lines = ["Recent runs on this machine, oldest first:"]
        for row in rows:
            detail = f" - {row['detail']}" if row.get("detail") else ""
            lines.append(f"- [{row['created_at']}] {row['kind']} {row['subject']} "
                         f"{row['status']}{detail}")
        return "\n".join(lines)

    # ------------------------------------------------------- user profile
    def set_fact(self, key: str, value: Any) -> Dict[str, Any]:
        """Store or overwrite one durable fact (any JSON-serialisable value)."""
        if not key or not str(key).strip():
            raise ValueError("set_fact: 'key' must be a non-empty string")
        payload = json.dumps(value, ensure_ascii=False)
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_profile (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                                               updated_at=excluded.updated_at
                """,
                (str(key).strip(), payload, now),
            )
            self._conn.commit()
        return {"key": str(key).strip(), "value": value, "updated_at": now}

    def get_fact(self, key: str, default: Any = None) -> Any:
        """Read one fact back with its original type, or ``default``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM user_profile WHERE key = ?", (str(key).strip(),)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    def delete_fact(self, key: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM user_profile WHERE key = ?", (str(key).strip(),)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def all_facts(self) -> Dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM user_profile ORDER BY key"
            ).fetchall()
        facts: Dict[str, Any] = {}
        for row in rows:
            try:
                facts[row["key"]] = json.loads(row["value"])
            except (TypeError, ValueError):
                facts[row["key"]] = row["value"]
        return facts

    def get_all_profile_context(self, max_facts: int = 40) -> str:
        """A compact block of everything known, ready to paste into a prompt."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT key, value FROM user_profile
                ORDER BY updated_at DESC, key ASC
                LIMIT ?
                """,
                (int(max_facts),),
            ).fetchall()
        if not rows:
            return ""
        lines = ["Known facts about the owner and his projects:"]
        for row in rows:
            try:
                value = json.loads(row["value"])
            except (TypeError, ValueError):
                value = row["value"]
            if isinstance(value, (dict, list)):
                rendered = json.dumps(value, ensure_ascii=False)
            else:
                rendered = str(value)
            lines.append(f"- {row['key']}: {rendered}")
        return "\n".join(lines)

    # ---------------------------------------------------- episodic errors
    def record_error(
        self,
        task: str,
        code: str,
        stderr: str,
        fix: Optional[str] = None,
    ) -> int:
        """Log a failed script, optionally together with the fix that worked."""
        now = _utc_now()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO episodic_errors (task, code, stderr, fix, created_at, fixed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (task or "", code or "", stderr or "", fix, now, now if fix else None),
            )
            self._conn.commit()
        return int(cursor.lastrowid)

    def attach_fix(self, error_id: int, fix: str) -> bool:
        """Attach a working fix to an error row logged earlier."""
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE episodic_errors SET fix = ?, fixed_at = ? WHERE id = ?",
                (fix, _utc_now(), int(error_id)),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def find_past_fixes(self, task_or_error: str, limit: int = 3) -> List[Dict[str, Any]]:
        """Retrieve earlier failures that resemble this one, fixes first.

        Matching is lexical: rare tokens from the query are looked up across the
        task, the stderr and the stored fix, and candidates are ranked by how
        many of those tokens they hit and whether they actually carry a fix.
        """
        limit = max(1, int(limit))
        tokens = _tokenize(task_or_error)
        if not tokens:
            return []

        # Rare tokens are the discriminating ones; keep the twelve best.
        clauses = []
        params: List[Any] = []
        for token in tokens[:12]:
            like = f"%{token}%"
            clauses.append(
                "(task LIKE ? OR stderr LIKE ? OR IFNULL(fix, '') LIKE ?)"
            )
            params.extend([like, like, like])

        query = (
            "SELECT id, task, code, stderr, fix, created_at, fixed_at "
            "FROM episodic_errors WHERE " + " OR ".join(clauses) +
            " ORDER BY id DESC LIMIT ?"
        )
        params.append(limit * 8)

        with self._lock:
            rows = self._conn.execute(query, params).fetchall()

        scored: List[tuple] = []
        for row in rows:
            haystack = " ".join(
                [row["task"] or "", row["stderr"] or "", row["fix"] or ""]
            ).lower()
            hits = sum(1 for token in tokens if token in haystack)
            if hits == 0:
                continue
            score = hits * 2 + (3 if row["fix"] else 0)
            scored.append((score, row))

        scored.sort(key=lambda pair: (pair[0], pair[1]["id"]), reverse=True)
        results: List[Dict[str, Any]] = []
        for score, row in scored[:limit]:
            results.append(
                {
                    "id": row["id"],
                    "task": row["task"],
                    "code": row["code"],
                    "stderr": row["stderr"],
                    "fix": row["fix"],
                    "created_at": row["created_at"],
                    "fixed_at": row["fixed_at"],
                    "score": score,
                }
            )
        return results

    def format_past_fixes(self, task_or_error: str, limit: int = 3) -> str:
        """Render :meth:`find_past_fixes` as prompt-ready text."""
        fixes = self.find_past_fixes(task_or_error, limit=limit)
        if not fixes:
            return ""
        lines = ["Earlier failures that look like this one (use the fix):"]
        for item in fixes:
            if not item.get("fix"):
                continue
            lines.append(
                f"- task: {item['task'][:160]}\n"
                f"  error: {(item['stderr'] or '').strip().splitlines()[-1][:200] if item['stderr'] else ''}\n"
                f"  fix: {item['fix'][:600]}"
            )
        return "\n".join(lines) if len(lines) > 1 else ""

    # ------------------------------------------------ conversation history
    def add_message(self, session_id: str, role: str, content: str) -> int:
        """Append one turn to a session transcript."""
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO conversation_history (session_id, role, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (session_id or "default", role or "user", content or "", _utc_now()),
            )
            self._conn.commit()
        return int(cursor.lastrowid)

    def get_recent_messages(
        self, session_id: str, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """The last ``limit`` turns of a session, oldest first."""
        limit = max(1, int(limit))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content, created_at FROM conversation_history
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id or "default", limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def clear_session(self, session_id: str) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM conversation_history WHERE session_id = ?",
                (session_id or "default",),
            )
            self._conn.commit()
        return cursor.rowcount

    def sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT session_id, COUNT(*) AS turns, MAX(created_at) AS last_at
                FROM conversation_history GROUP BY session_id ORDER BY last_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    # --------------------------------------------------------- lifecycle
    def stats(self) -> Dict[str, int]:
        with self._lock:
            facts = self._conn.execute("SELECT COUNT(*) FROM user_profile").fetchone()[0]
            errors = self._conn.execute("SELECT COUNT(*) FROM episodic_errors").fetchone()[0]
            fixes = self._conn.execute(
                "SELECT COUNT(*) FROM episodic_errors WHERE fix IS NOT NULL"
            ).fetchone()[0]
            turns = self._conn.execute("SELECT COUNT(*) FROM conversation_history").fetchone()[0]
        return {
            "profile_facts": int(facts),
            "episodic_errors": int(errors),
            "recorded_fixes": int(fixes),
            "conversation_turns": int(turns),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "MemoryEngine":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
