from grok_discord.thread_title import (
    PROVISIONAL_THREAD_NAME,
    extract_rename_directive,
    extract_tag_directive,
    extract_thread_directives,
    fallback_title_from_prompt,
    infer_tag,
    is_provisional_title,
    match_tag_name,
    rename_instruction,
    sanitize_title,
)

TAGS = [
    "Status Reports",
    "Grogu",
    "Code",
    "Harness",
    "1:1",
    "Meetings",
    "Vault",
    "Quick ask",
]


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


def test_extract_tag_directive() -> None:
    answer = "Done.\nDISCORD_THREAD_TAG: Status Reports\n"
    cleaned, tag = extract_tag_directive(answer, available=TAGS)
    assert tag == "Status Reports"
    assert "DISCORD_THREAD_TAG" not in cleaned
    assert "Done." in cleaned


def test_extract_tag_case_and_substring() -> None:
    cleaned, tag = extract_tag_directive(
        "THREAD_TAG: status report\nOk", available=TAGS
    )
    assert tag == "Status Reports"
    assert "THREAD_TAG" not in cleaned


def test_extract_both_directives() -> None:
    answer = (
        "Plan below.\n"
        "DISCORD_THREAD_RENAME: Discord forum auto-tag\n"
        "DISCORD_THREAD_TAG: Harness\n"
        "Details…"
    )
    cleaned, title, tag = extract_thread_directives(answer, available_tags=TAGS)
    assert title == "Discord forum auto-tag"
    assert tag == "Harness"
    assert "DISCORD_THREAD_RENAME" not in cleaned
    assert "DISCORD_THREAD_TAG" not in cleaned
    assert "Plan below." in cleaned


def test_rename_instruction_requires_summary() -> None:
    text = rename_instruction("vague forum post")
    assert "vague forum post" in text
    assert "DISCORD_THREAD_RENAME:" in text
    assert "NOT the final title" in text


def test_rename_instruction_with_tags() -> None:
    text = rename_instruction(
        "my dumb title",
        available_tags=TAGS,
        need_title=True,
        need_tag=True,
    )
    assert "DISCORD_THREAD_RENAME:" in text
    assert "DISCORD_THREAD_TAG:" in text
    assert "Status Reports" in text
    assert "Harness" in text


def test_rename_instruction_tag_only() -> None:
    text = rename_instruction(
        "Already Good Title",
        available_tags=TAGS,
        need_title=False,
        need_tag=True,
    )
    assert "DISCORD_THREAD_RENAME:" not in text
    assert "DISCORD_THREAD_TAG:" in text


def test_provisional_detects_raw_first_message() -> None:
    assert is_provisional_title(PROVISIONAL_THREAD_NAME)
    assert is_provisional_title("New chat")
    assert is_provisional_title(
        "my discord has a number of slash commands still registered from previous connect"
    )
    assert is_provisional_title("can you fix the build please")
    assert is_provisional_title("ok looks good now, next step")
    assert is_provisional_title("is there anything we can do to make threads better?")
    assert is_provisional_title("go ahead and create the tags")
    assert is_provisional_title("help with status report?")
    assert not is_provisional_title("Clear stale Discord slash commands")
    assert not is_provisional_title("MCP health check")
    assert not is_provisional_title("Discord thread org tags & efficiency")


def test_provisional_threshold_matches_instructed_max_length() -> None:
    """Regression: a title at/under the 80-char budget models are told to use
    (system prompt says "≤80 chars") must not be flagged as provisional, or a
    perfectly valid title gets stuck in the rename fallback loop forever.
    Bug found 2026-08-02: threshold was hardcoded to 55, out of sync with
    _MAX_TITLE_LENGTH (80).
    """
    title_58_chars = "Grok Build + Anthropic subscription credits — not possible"
    assert len(title_58_chars) == 58
    assert not is_provisional_title(title_58_chars)

    title_80_chars = "x" * 80
    assert not is_provisional_title(title_80_chars)

    title_81_chars = "x" * 81
    assert is_provisional_title(title_81_chars)


def test_format_rename_status_suffix() -> None:
    """Regression: bot.py used to build this string as `meta = f"{meta} · " + ...`
    with `meta` never assigned first, an UnboundLocalError that killed the
    whole on_message handler (and with it, the turn's actual answer) any time
    a rename or tag was applied. Found 2026-08-02 via a live Discord thread
    where two consecutive replies never delivered any answer text.
    """
    from grok_discord.thread_title import format_rename_status_suffix

    assert (
        format_rename_status_suffix("✅ Done", applied_title=None, applied_tag=None)
        is None
    )
    assert (
        format_rename_status_suffix("✅ Done", applied_title="New Title", applied_tag=None)
        == "✅ Done · renamed → New Title"
    )
    assert (
        format_rename_status_suffix("✅ Done", applied_title=None, applied_tag="Code")
        == "✅ Done · tag → Code"
    )
    assert (
        format_rename_status_suffix(
            "✅ Done", applied_title="New Title", applied_tag="Code"
        )
        == "✅ Done · renamed → New Title · tag → Code"
    )


def test_fallback_from_prompt() -> None:
    t = fallback_title_from_prompt(
        "my discord has a number of slash commands still registered from previous connections"
    )
    assert t
    assert len(t) <= 60
    assert "slash commands" in t.lower() or "discord" in t.lower()


def test_infer_tag_status_report() -> None:
    assert infer_tag("prepare the weekly status report for WE-2026-07-25", TAGS) == (
        "Status Reports"
    )


def test_infer_tag_grogu() -> None:
    assert infer_tag("update AI Tooling Standards hub", TAGS) == "Grogu"


def test_infer_tag_harness() -> None:
    assert infer_tag("fix grok-discord gateway rename", TAGS) == "Harness"


def test_infer_tag_code() -> None:
    assert infer_tag("debug the TeamCity pipeline failure", TAGS) == "Code"


def test_infer_tag_default_quick_ask() -> None:
    assert infer_tag("random unrelated thought", TAGS) == "Quick ask"


def test_match_tag_name() -> None:
    assert match_tag_name("code", TAGS) == "Code"
    assert match_tag_name("nope", TAGS) is None
