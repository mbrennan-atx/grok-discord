"""GrokDiscordBot._switch_model — the fix for issue #1.

Confirms `/model <id>` is a gateway-owned session/set_model RPC, never a
chat-forwarded prompt: valid ids switch and persist, invalid ids hard-fail
with an explicit error instead of silently becoming a normal agent turn.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fake_agent import spawn_fake_agent_process

from grok_discord.acp.broker import AcpBroker
from grok_discord.bot import GrokDiscordBot
from grok_discord.commands.models_catalog import ModelCatalog, ModelInfo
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


def _fake_catalog() -> ModelCatalog:
    return ModelCatalog(
        default_id="grok-4.5",
        models=[
            ModelInfo(id="grok-4.5", is_default=True),
            ModelInfo(id="hub-claude-5-sonnet"),
        ],
        raw="",
        fetched_at=0.0,
    )


@pytest.mark.asyncio
async def test_switch_model_valid_id_switches_and_confirms(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 7
    await service.ensure_session(thread_id)

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        reply = await bot._switch_model(
            thread_id, "hub-claude-5-sonnet", effort="high"
        )

    assert "✅" in reply
    assert "hub-claude-5-sonnet" in reply
    assert "effort" in reply and "high" in reply

    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model == "hub-claude-5-sonnet"
    assert record.effort == "high"


@pytest.mark.asyncio
async def test_switch_model_unknown_id_hard_fails_without_chat_fallback(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 8
    await service.ensure_session(thread_id)

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        reply = await bot._switch_model(thread_id, "not-a-real-model")

    assert "❌" in reply
    assert "not-a-real-model" in reply

    # Model must never have been persisted as if a switch happened.
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model is None
