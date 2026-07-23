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


def test_table_gets_fenced() -> None:
    text = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    chunks = chunk_message(text)
    assert chunks[0].startswith("```")
