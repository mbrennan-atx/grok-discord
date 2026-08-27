from grok_discord.commands.defs import (
    TEXT_COMMANDS,
    help_text,
    resolve_passthrough_prompt,
)
from grok_discord.commands.restart import under_systemd


def test_passthrough_session_info():
    assert resolve_passthrough_prompt("session-info") == "/session-info"
    assert resolve_passthrough_prompt("info") == "/session-info"
    assert resolve_passthrough_prompt("/INFO") == "/session-info"


def test_passthrough_with_args():
    assert resolve_passthrough_prompt("compact", "keep auth") == "/compact keep auth"
    # /model and /effort are gateway-owned (session/set_model + reasoningEffort)
    assert resolve_passthrough_prompt("model", "grok-4") is None
    assert resolve_passthrough_prompt("effort", "high") is None
    assert resolve_passthrough_prompt("context") == "/context"
    assert resolve_passthrough_prompt("doctor") == "/doctor"
    assert resolve_passthrough_prompt("workflows") == "/workflows"
    assert (
        resolve_passthrough_prompt("workflow", "pause review-changes")
        == "/workflow pause review-changes"
    )
    assert resolve_passthrough_prompt("wf", "stop review-changes-2") == (
        "/workflow stop review-changes-2"
    )


def test_unknown_passthrough():
    assert resolve_passthrough_prompt("not-a-real-cmd") is None
    assert resolve_passthrough_prompt("stop") is None  # gateway-local


def test_text_commands_include_gateway_and_passthrough():
    assert "stop" in TEXT_COMMANDS
    assert "restart" in TEXT_COMMANDS
    assert "session-info" in TEXT_COMMANDS
    assert "info" in TEXT_COMMANDS
    assert "compact" in TEXT_COMMANDS
    assert "model" in TEXT_COMMANDS
    assert "models" in TEXT_COMMANDS
    assert "effort" in TEXT_COMMANDS
    assert "workflows" in TEXT_COMMANDS
    assert "workflow" in TEXT_COMMANDS
    assert "wf" in TEXT_COMMANDS


def test_help_text_lists_commands():
    text = help_text(home_channel_ids=frozenset({1, 2}))
    assert "/restart" in text
    assert "/session-info" in text
    assert "/workflows" in text
    assert "/workflow" in text
    assert "/status" in text
    assert "DISCORD_MODEL_SET" in text
    assert "1" in text and "2" in text


def test_under_systemd_bool():
    assert isinstance(under_systemd(), bool)
