from grok_discord.discord_ui.chunker import chunk_message, normalize_answer


def test_normalize_collapses_blank_lines() -> None:
    assert normalize_answer("a\n\n\n\nb\n") == "a\n\nb"


def test_chunk_short() -> None:
    assert chunk_message("hello") == ["hello"]


def test_chunk_preserves_fence_across_split() -> None:
    body = "intro\n\n```python\n" + ("x = 1\n" * 400) + "```\n\noutro"
    chunks = chunk_message(body, max_chars=500)
    assert len(chunks) >= 2
    # Every chunk that opened a fence should be closed
    for c in chunks:
        assert c.count("```") % 2 == 0


def test_table_becomes_bullets_not_fence() -> None:
    text = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    chunks = chunk_message(text)
    assert len(chunks) == 1
    out = chunks[0]
    assert not out.startswith("```")
    assert "```" not in out
    assert "- **1:** 2" in out


def test_table_two_col_uses_first_as_label() -> None:
    text = (
        "| Launch context | Persona |\n"
        "|---|---|\n"
        "| Vault cwd | Built-in Grok + AGENTS |\n"
        "| Random repo | Generic Grok Build |\n"
    )
    out = chunk_message(text)[0]
    assert "- **Vault cwd:** Built-in Grok + AGENTS" in out
    assert "- **Random repo:** Generic Grok Build" in out
    assert "|" not in out


def test_table_three_col_caption_and_bullets() -> None:
    text = (
        "| Env | Model | Notes |\n"
        "|---|---|---|\n"
        "| vault | grok-4.5 | full rules |\n"
    )
    out = chunk_message(text)[0]
    assert "Env · Model · Notes" in out
    assert "- **vault:** grok-4.5 · full rules" in out


def test_fenced_code_not_rewritten_as_table() -> None:
    text = "```\n| a | b |\n| 1 | 2 |\n```\n"
    out = chunk_message(text)[0]
    assert out.startswith("```")
    assert "| a | b |" in out
