"""Effort parsing + /model effort switch."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fake_agent import spawn_fake_agent_process

from grok_discord.acp.broker import AcpBroker
from grok_discord.bot import GrokDiscordBot
from grok_discord.commands.effort import (
    normalize_effort,
    parse_model_and_effort,
)
from grok_discord.commands.models_catalog import ModelCatalog, ModelInfo
from grok_discord.session_service import SessionService
from grok_discord.store import ThreadStore


def test_normalize_effort():
    assert normalize_effort("HIGH") == "high"
    assert normalize_effort("  xhigh ") == "xhigh"
    assert normalize_effort("nope") is None
    assert normalize_effort("") is None
    assert normalize_effort(None) is None


def test_parse_model_and_effort():
    assert parse_model_and_effort("hub-claude-5-sonnet high") == (
        "hub-claude-5-sonnet",
        "high",
    )
    assert parse_model_and_effort("grok-4.5:medium") == ("grok-4.5", "medium")
    assert parse_model_and_effort("hub-claude-5-sonnet") == (
        "hub-claude-5-sonnet",
        None,
    )
    assert parse_model_and_effort("hub-claude-5-sonnet potato") == (
        "hub-claude-5-sonnet potato",
        None,
    )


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
async def test_set_effort_on_current_model(service: SessionService) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 11
    await service.ensure_session(thread_id)
    await service.switch_model(thread_id, "hub-claude-5-sonnet")

    reply = await bot._set_effort(thread_id, "xhigh")
    assert "✅" in reply
    assert "xhigh" in reply
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.effort == "xhigh"
    assert record.model == "hub-claude-5-sonnet"


@pytest.mark.asyncio
async def test_text_model_arg_with_effort(service: SessionService) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()
    thread_id = 12
    await service.ensure_session(thread_id)

    with patch(
        "grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())
    ):
        mid, eff = parse_model_and_effort("hub-claude-5-sonnet medium")
        reply = await bot._switch_model(thread_id, mid, effort=eff)

    assert "medium" in reply
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.effort == "medium"
