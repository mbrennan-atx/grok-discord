"""AcpBroker against the fake agent process."""

from __future__ import annotations

import pytest
from fake_agent import spawn_fake_agent_process

from grok_discord.acp.broker import AcpBroker, AcpError


@pytest.fixture
async def broker():
    b = AcpBroker(process_factory=spawn_fake_agent_process)
    await b.start()
    yield b
    await b.stop()


@pytest.mark.asyncio
async def test_initialize_capabilities(broker: AcpBroker) -> None:
    assert broker.capabilities.load_session is True
    assert broker.capabilities.resume is True
    assert broker.capabilities.close is True


@pytest.mark.asyncio
async def test_session_new_and_prompt(broker: AcpBroker) -> None:
    sid = await broker.session_new("/tmp")
    assert sid.startswith("sess-test-")

    updates: list[str] = []

    async def on_update(u) -> None:
        updates.append(u.kind)

    result = await broker.prompt_turn(sid, "ping", on_update=on_update)
    assert result.stop_reason == "end_turn"
    assert "Hello " in result.answer_text
    assert "ping" in result.answer_text
    assert "read_file vault" in result.tool_titles
    assert result.usage_used == 1200
    assert "tool_call" in updates
    assert "agent_message_chunk" in updates


@pytest.mark.asyncio
async def test_two_sessions_isolated(broker: AcpBroker) -> None:
    a = await broker.session_new("/tmp/a")
    b = await broker.session_new("/tmp/b")
    ra = await broker.prompt_turn(a, "alpha")
    rb = await broker.prompt_turn(b, "beta")
    assert "alpha" in ra.answer_text
    assert "beta" in rb.answer_text
    assert "beta" not in ra.answer_text


@pytest.mark.asyncio
async def test_set_model_success(broker: AcpBroker) -> None:
    sid = await broker.session_new("/tmp")
    resolved = await broker.set_model(sid, "hub-claude-5-sonnet")
    assert resolved == "hub-claude-5-sonnet"


@pytest.mark.asyncio
async def test_set_model_unknown_raises(broker: AcpBroker) -> None:
    sid = await broker.session_new("/tmp")
    with pytest.raises(AcpError):
        await broker.set_model(sid, "bogus-model")


def test_pick_allow_prefers_always() -> None:
    from grok_discord.acp.broker import _pick_allow_option

    oid = _pick_allow_option(
        {
            "options": [
                {"optionId": "reject-once", "kind": "reject_once"},
                {"optionId": "allow-once", "kind": "allow_once"},
                {"optionId": "allow-always", "kind": "allow_always"},
            ]
        }
    )
    assert oid == "allow-always"
