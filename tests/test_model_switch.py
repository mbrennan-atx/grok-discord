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

from grok_discord.acp.broker import AcpBroker, AcpError
from grok_discord.bot import GrokDiscordBot
from grok_discord.commands.models_catalog import ModelCatalog, ModelInfo
from grok_discord.session_service import (
    COMPACT_PROMPT,
    SessionService,
    needs_history_compaction,
)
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
            thread_id,
            "hub-claude-5-sonnet",
            effort="high",
            channel_id=99,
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


@pytest.mark.parametrize(
    ("previous", "target", "expected"),
    [
        ("hub-claude-opus-5", "grok-4.6", True),
        ("claude-opus-5", "grok-4.6", True),  # resolved id sqlite actually stores
        ("gpt-5.6-sol", "grok-4.6", True),
        ("deepseek-v4-pro", "grok-4.5", True),
        ("grok-4.5", "grok-4.6", False),
        ("grok-4.6", "hub-claude-opus-5", False),  # reverse direction is safe
        ("claude-opus-5", "hub-claude-sonnet-5", False),
        (None, "grok-4.6", False),  # nothing to replay yet
        ("", "grok-4.6", False),
    ],
)
def test_needs_history_compaction(previous, target, expected) -> None:
    assert needs_history_compaction(previous, target) is expected


def test_parse_model_scope() -> None:
    parse = GrokDiscordBot._parse_model_scope
    assert parse("grok-4.6") == ("grok-4.6", None, "thread")
    assert parse("grok-4.6 high channel") == ("grok-4.6", "high", "channel")
    assert parse("hub-claude-opus-5 harness") == (
        "hub-claude-opus-5",
        None,
        "harness",
    )
    assert parse("sonnet system") == ("sonnet", None, "harness")
    assert parse("opus channel high") == ("opus", "high", "channel")


@pytest.mark.asyncio
async def test_switch_to_grok_compacts_foreign_history_first(
    service: SessionService,
) -> None:
    """claude -> grok must compact before set_model, and say so."""
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 21
    await service.ensure_session(thread_id)
    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        await bot._switch_model(thread_id, "hub-claude-5-sonnet")

    prompts: list[str] = []
    orig_prompt = service.broker.prompt_turn
    order: list[str] = []

    async def spy_prompt(session_id: str, text: str, **kwargs):
        prompts.append(text)
        order.append("prompt")
        return await orig_prompt(session_id, text, **kwargs)

    orig_set_model = service.broker.set_model

    async def spy_set_model(session_id: str, model_id: str, **kwargs):
        order.append(f"set_model:{model_id}")
        return await orig_set_model(session_id, model_id, **kwargs)

    service.broker.prompt_turn = spy_prompt  # type: ignore[method-assign]
    service.broker.set_model = spy_set_model  # type: ignore[method-assign]

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        reply = await bot._switch_model(thread_id, "grok-4.5")

    assert prompts == [COMPACT_PROMPT]
    assert order == ["prompt", "set_model:grok-4.5"]
    assert "✅" in reply
    assert "Compacted" in reply

    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model == "grok-4.5"


@pytest.mark.asyncio
async def test_switch_away_from_grok_does_not_compact(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 22
    await service.ensure_session(thread_id)
    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        await bot._switch_model(thread_id, "grok-4.5")

    prompts: list[str] = []
    orig_prompt = service.broker.prompt_turn

    async def spy_prompt(session_id: str, text: str, **kwargs):
        prompts.append(text)
        return await orig_prompt(session_id, text, **kwargs)

    service.broker.prompt_turn = spy_prompt  # type: ignore[method-assign]

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        reply = await bot._switch_model(thread_id, "hub-claude-5-sonnet")

    assert prompts == []
    assert "Compacted" not in reply


@pytest.mark.asyncio
async def test_switch_still_happens_when_compaction_fails(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()

    thread_id = 23
    await service.ensure_session(thread_id)
    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        await bot._switch_model(thread_id, "hub-claude-5-sonnet")

    async def boom(*args, **kwargs):
        raise AcpError("agent stdout closed")

    service.broker.prompt_turn = boom  # type: ignore[method-assign]

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())):
        reply = await bot._switch_model(thread_id, "grok-4.5")

    assert "✅" in reply
    assert "⚠️" in reply
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model == "grok-4.5"


@pytest.mark.asyncio
async def test_switch_model_resolves_unique_alias(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()
    thread_id = 31
    await service.ensure_session(thread_id)

    with patch(
        "grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=_fake_catalog())
    ):
        reply = await bot._switch_model(thread_id, "sonnet")

    assert "✅" in reply
    assert "hub-claude-5-sonnet" in reply
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model == "hub-claude-5-sonnet"


@pytest.mark.asyncio
async def test_switch_model_ambiguous_alias_does_not_switch(
    service: SessionService,
) -> None:
    bot = GrokDiscordBot.__new__(GrokDiscordBot)
    bot.sessions = service
    bot.config = type("Cfg", (), {"grok_command": "grok"})()
    thread_id = 32
    await service.ensure_session(thread_id)
    catalog = ModelCatalog(
        default_id="grok-4.5",
        models=[
            ModelInfo(id="grok-4.5", is_default=True),
            ModelInfo(id="hub-claude-5-sonnet"),
            ModelInfo(id="hub-claude-opus-5"),
        ],
        raw="",
        fetched_at=0.0,
    )

    with patch("grok_discord.bot.fetch_catalog", new=AsyncMock(return_value=catalog)):
        reply = await bot._switch_model(thread_id, "claude")

    assert "❌" in reply
    assert "more than one" in reply
    record = await service.store.get(thread_id)
    assert record is not None
    assert record.model is None
