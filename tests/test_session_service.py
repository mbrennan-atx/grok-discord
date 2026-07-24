"""SessionService.switch_model against the fake agent process."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_agent import spawn_fake_agent_process

from grok_discord.acp.broker import AcpBroker, AcpError
from grok_discord.session_service import SessionService
from grok_discord.store import ThreadStore


@pytest.fixture
async def service(tmp_path: Path):
    broker = AcpBroker(process_factory=spawn_fake_agent_process)
    store = ThreadStore(tmp_path / "t.db")
    await store.open()
    svc = SessionService(broker, store, default_cwd=tmp_path)
    yield svc
    await broker.stop()
    await store.close()


@pytest.mark.asyncio
async def test_switch_model_updates_store(service: SessionService) -> None:
    thread_id = 42
    await service.ensure_session(thread_id)
    resolved = await service.switch_model(thread_id, "hub-claude-5-sonnet")
    assert resolved == "hub-claude-5-sonnet"

    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model == "hub-claude-5-sonnet"


@pytest.mark.asyncio
async def test_switch_model_unknown_raises_and_does_not_persist(
    service: SessionService,
) -> None:
    thread_id = 43
    await service.ensure_session(thread_id)
    with pytest.raises(AcpError):
        await service.switch_model(thread_id, "bogus-model")

    # Store keeps whatever model it had before (None here — never switched).
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model is None
