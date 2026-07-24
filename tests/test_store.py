from pathlib import Path

import pytest

from grok_discord.store import ThreadStore


@pytest.mark.asyncio
async def test_store_roundtrip(tmp_path: Path) -> None:
    store = ThreadStore(tmp_path / "t.db")
    await store.open()
    await store.save(111, "sess-abc", "/home/mbrennan/obsidian", model="hub-kimi-k2.6")
    rec = await store.get(111)
    assert rec is not None
    assert rec.session_id == "sess-abc"
    assert rec.model == "hub-kimi-k2.6"
    assert rec.title is None
    await store.set_title(111, "TeamCity MCP log pagination")
    rec2 = await store.get(111)
    assert rec2 is not None
    assert rec2.title == "TeamCity MCP log pagination"
    assert await store.delete(111) is True
    assert await store.get(111) is None
    await store.close()
