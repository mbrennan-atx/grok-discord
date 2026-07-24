from grok_discord.thread_title import (
    PROVISIONAL_THREAD_NAME,
    extract_rename_directive,
    fallback_title_from_prompt,
    is_provisional_title,
    rename_instruction,
    sanitize_title,
)


def test_sanitize_strips_quotes_and_prefix() -> None:
    assert sanitize_title('Title: "Fix the TeamCity MCP"') == "Fix the TeamCity MCP"
    assert sanitize_title("  multi\nline  topic  ") == "multi line topic"


def test_sanitize_truncates() -> None:
    long = "x" * 200
    out = sanitize_title(long)
    assert len(out) <= 80


def test_extract_rename_last_wins() -> None:
    answer = (
        "Looking into it.\n"
        "DISCORD_THREAD_RENAME: draft title\n"
        "More analysis.\n"
        "DISCORD_THREAD_RENAME: TeamCity MCP log pagination\n"
        "Done."
    )
    cleaned, title = extract_rename_directive(answer)
    assert title == "TeamCity MCP log pagination"
    assert "DISCORD_THREAD_RENAME" not in cleaned
    assert "Looking into it." in cleaned
    assert "Done." in cleaned


def test_extract_alt_directive() -> None:
    cleaned, title = extract_rename_directive("THREAD_TITLE: Clear stale slash commands\nOk")
    assert title == "Clear stale slash commands"
    assert "THREAD_TITLE" not in cleaned


def test_extract_no_directive() -> None:
    cleaned, title = extract_rename_directive("just a normal answer")
    assert title is None
    assert cleaned == "just a normal answer"


def test_rename_instruction_requires_summary() -> None:
    text = rename_instruction("vague forum post")
    assert "vague forum post" in text
    assert "DISCORD_THREAD_RENAME:" in text
    assert "NOT the final title" in text


def test_provisional_detects_raw_first_message() -> None:
    assert is_provisional_title(PROVISIONAL_THREAD_NAME)
    assert is_provisional_title("New chat")
    assert is_provisional_title(
        "my discord has a number of slash commands still registered from previous connect"
    )
    assert is_provisional_title("can you fix the build please")
    assert is_provisional_title("ok looks good now, next step")
    assert not is_provisional_title("Clear stale Discord slash commands")
    assert not is_provisional_title("MCP health check")


def test_fallback_from_prompt() -> None:
    t = fallback_title_from_prompt(
        "my discord has a number of slash commands still registered from previous connections"
    )
    assert t
    assert len(t) <= 60
    assert "slash commands" in t.lower() or "discord" in t.lower()
