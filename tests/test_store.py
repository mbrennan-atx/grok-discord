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
    assert rec.channel_id is None
    assert rec.model_override is None
    assert rec.effort_override is None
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
    await store.set_thread_override(111, 222, "grok-4.6", "xhigh")
    await store.set_model_setting("channel:222", "hub-gpt-5.6-sol", "high")
    model, effort, scope = await store.model_preference(111, 222)
    assert (model, effort, scope) == ("grok-4.6", "xhigh", "thread")
    await store.set_model_setting("harness", "hub-claude-opus-5")
    channel = await store.get_model_setting("channel:222")
    assert channel is not None
    assert (channel.model, channel.effort) == ("hub-gpt-5.6-sol", "high")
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
            "INSERT INTO threads (thread_id, session_id, cwd, model) "
            "VALUES (1, 's', '/tmp', 'grok-4.5')"
        )
        await db.commit()

    store = ThreadStore(db_path)
    await store.open()
    rec = await store.get(1)
    assert rec is not None
    assert rec.tag is None
    assert rec.model == "grok-4.5"
    assert rec.model_override is None
    await store.set_tag(1, "Harness")
    rec2 = await store.get(1)
    assert rec2 is not None
    assert rec2.tag == "Harness"
    assert rec2.channel_id is None
    assert rec2.model_override is None
    await store.close()
