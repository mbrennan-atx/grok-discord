"""SQLite map: Discord thread_id → Grok ACP session_id."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    thread_id   INTEGER PRIMARY KEY,
    session_id  TEXT    NOT NULL,
    cwd         TEXT    NOT NULL,
    model       TEXT,
    title       TEXT,
    tag         TEXT,
    effort      TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
"""

_MIGRATIONS = (
    "ALTER TABLE threads ADD COLUMN tag TEXT",
    "ALTER TABLE threads ADD COLUMN effort TEXT",
)


@dataclass
class ThreadRecord:
    thread_id: int
    session_id: str
    cwd: str
    model: str | None
    title: str | None
    tag: str | None = None
    effort: str | None = None


class ThreadStore:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_SCHEMA)
        await self._migrate()
        await self._db.commit()

    async def _migrate(self) -> None:
        """Idempotent column adds for older DBs (tag, effort, …)."""
        assert self._db is not None
        cur = await self._db.execute("PRAGMA table_info(threads)")
        cols = {row[1] for row in await cur.fetchall()}
        if "tag" not in cols:
            await self._db.execute("ALTER TABLE threads ADD COLUMN tag TEXT")
        if "effort" not in cols:
            await self._db.execute("ALTER TABLE threads ADD COLUMN effort TEXT")

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    def _conn(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("ThreadStore is not open")
        return self._db

    async def get(self, thread_id: int) -> ThreadRecord | None:
        cur = await self._conn().execute(
            "SELECT thread_id, session_id, cwd, model, title, tag, effort "
            "FROM threads WHERE thread_id = ?",
            (thread_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        # effort may be missing on very old rows before migration re-read
        keys = row.keys()
        return ThreadRecord(
            thread_id=row["thread_id"],
            session_id=row["session_id"],
            cwd=row["cwd"],
            model=row["model"],
            title=row["title"],
            tag=row["tag"],
            effort=row["effort"] if "effort" in keys else None,
        )

    async def save(
        self,
        thread_id: int,
        session_id: str,
        cwd: str,
        *,
        model: str | None = None,
        title: str | None = None,
        tag: str | None = None,
        effort: str | None = None,
    ) -> None:
        await self._conn().execute(
            """
            INSERT INTO threads (thread_id, session_id, cwd, model, title, tag, effort)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                session_id = excluded.session_id,
                cwd = excluded.cwd,
                model = COALESCE(excluded.model, threads.model),
                title = COALESCE(excluded.title, threads.title),
                tag = COALESCE(excluded.tag, threads.tag),
                effort = COALESCE(excluded.effort, threads.effort),
                updated_at = datetime('now')
            """,
            (thread_id, session_id, cwd, model, title, tag, effort),
        )
        await self._conn().commit()

    async def set_title(self, thread_id: int, title: str) -> None:
        """Record the Discord thread title we applied (skips rename re-prompt)."""
        await self._conn().execute(
            """
            UPDATE threads
            SET title = ?, updated_at = datetime('now')
            WHERE thread_id = ?
            """,
            (title, thread_id),
        )
        await self._conn().commit()

    async def set_tag(self, thread_id: int, tag: str) -> None:
        """Record the forum tag we applied (skips tag re-prompt)."""
        await self._conn().execute(
            """
            UPDATE threads
            SET tag = ?, updated_at = datetime('now')
            WHERE thread_id = ?
            """,
            (tag, thread_id),
        )
        await self._conn().commit()

    async def clear_meta(self, thread_id: int) -> None:
        """Clear title + tag so the next turn re-prompts rename/tag (e.g. /new)."""
        await self._conn().execute(
            """
            UPDATE threads
            SET title = '', tag = '', updated_at = datetime('now')
            WHERE thread_id = ?
            """,
            (thread_id,),
        )
        await self._conn().commit()

    async def delete(self, thread_id: int) -> bool:
        cur = await self._conn().execute(
            "DELETE FROM threads WHERE thread_id = ?",
            (thread_id,),
        )
        await self._conn().commit()
        return cur.rowcount > 0
