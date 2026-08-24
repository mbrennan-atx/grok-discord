from grok_discord.channel_context import (
    DISCORD_SESSION_RULES,
    session_meta_rules,
    wrap_user_prompt,
)


def test_session_meta_rules_has_rules_string():
    meta = session_meta_rules()
    assert "rules" in meta
    assert "Discord" in meta["rules"]
    assert "grok-discord" in meta["rules"]
    assert "DISCORD_CHUNK" in meta["rules"]
    assert "DISCORD_MODEL_SET" in meta["rules"]
    assert meta["rules"] == DISCORD_SESSION_RULES


def test_wrap_user_prompt_header_and_body():
    out = wrap_user_prompt(
        "fix the vault",
        thread_id=123,
        thread_name="hello world",
        author_name="Matthew",
        author_id=999,
        parent_channel_id=111,
        guild_id=222,
    )
    assert out.startswith("<channel_context>")
    assert "channel: discord" in out
    assert "gateway: grok-discord" in out
    assert "thread_id: 123" in out
    assert 'thread_name: "hello world"' in out
    assert "author: Matthew (999)" in out
    assert "parent_channel_id: 111" in out
    assert "guild_id: 222" in out
    assert "DISCORD_CHUNK" in out
    assert "DISCORD_MODEL_SET" in out
    assert out.endswith("fix the vault")
    assert "</channel_context>\n\nfix the vault" in out


def test_wrap_user_prompt_empty_body():
    out = wrap_user_prompt(
        "  ",
        thread_id=1,
        thread_name="",
        author_name="",
        author_id=0,
    )
    assert "<channel_context>" in out
    assert 'thread_name: "(unnamed)"' in out
    assert "author: (unknown) (0)" in out
    assert out.strip().endswith("</channel_context>")
