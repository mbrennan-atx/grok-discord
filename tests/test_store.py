from pathlib import Path

import pytest

from grok_discord.store import ThreadStore


@pytest.mark.asyncio
async def test_store_roundtrip(tmp_path: Path) -> None:
    store = ThreadStore(tmp_path / "t.db")
    await store.open()
    await store.save(111, "sess-abc", "/home/example/project", model="hub-kimi-k2.6")
    rec = await store.get(111)
    assert rec is not None
    assert rec.session_id == "sess-abc"
    assert rec.model == "hub-kimi-k2.6"
    assert rec.title is None
    assert rec.tag is None
    await store.set_title(111, "TeamCity MCP log pagination")
    await store.set_tag(111, "Code")
    rec2 = await store.get(111)
    assert rec2 is not None
    assert rec2.title == "TeamCity MCP log pagination"
    assert rec2.tag == "Code"
    await store.clear_meta(111)
    rec3 = await store.get(111)
    assert rec3 is not None
    assert rec3.title == ""
    assert rec3.tag == ""
    assert await store.delete(111) is True
    assert await store.get(111) is None
    await store.close()


@pytest.mark.asyncio
async def test_store_migrates_tag_column(tmp_path: Path) -> None:
    """Older DBs without a tag column get migrated on open."""
    import aiosqlite

    db_path = tmp_path / "old.db"
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            CREATE TABLE threads (
                thread_id   INTEGER PRIMARY KEY,
                session_id  TEXT    NOT NULL,
                cwd         TEXT    NOT NULL,
                model       TEXT,
                title       TEXT,
                created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            "INSERT INTO threads (thread_id, session_id, cwd) VALUES (1, 's', '/tmp')"
        )
        await db.commit()

    store = ThreadStore(db_path)
    await store.open()
    rec = await store.get(1)
    assert rec is not None
    assert rec.tag is None
    await store.set_tag(1, "Harness")
    rec2 = await store.get(1)
    assert rec2 is not None
    assert rec2.tag == "Harness"
    await store.close()
