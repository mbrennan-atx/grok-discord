"""Tests for intermediate-vs-final answer assembly."""

from grok_discord.discord_ui.progress import (
    TurnProgressBuffer,
    format_progress_answer,
    join_text_chunks,
)
from grok_discord.discord_ui.status import TurnStatusView


def test_join_glued_sentences_get_paragraph_breaks() -> None:
    parts = [
        "I'll start with vault session setup and AWS access checks.",
        "AWS is on BAR-Admin (593295786737).",
        "Clear climb into mid-2026 — next I'll break costs.",
    ]
    joined = join_text_chunks(parts)
    assert "checks.AWS" not in joined  # no glue
    assert "checks.\n\nAWS is on" in joined
    assert "737).\n\nClear climb" in joined


def test_join_preserves_streaming_tokens() -> None:
    assert join_text_chunks(["Hello ", "from ", "fake agent."]) == "Hello from fake agent."
    assert join_text_chunks(["Hel", "lo world"]) == "Hello world"


def test_buffer_tools_separate_intermediate_from_final() -> None:
    buf = TurnProgressBuffer()
    buf.on_agent_text("I'll start with vault session setup.")
    buf.on_tool()
    buf.on_agent_text("AWS is on BAR-Admin.")
    buf.on_tool()
    buf.on_agent_text("## Research complete\n\nRoot cause was NFS growth.")

    body = buf.format_answer()
    assert body.startswith("-# intermediate")
    assert "> I'll start with vault session setup." in body
    assert "> AWS is on BAR-Admin." in body
    assert "## Research complete" in body
    # Final answer must not be blockquoted
    assert "> ## Research" not in body
    assert "Root cause was NFS growth." in body


def test_buffer_pure_text_not_quoted() -> None:
    buf = TurnProgressBuffer()
    buf.on_agent_text("Just a normal reply with **markdown**.")
    body = buf.format_answer()
    assert "-# intermediate" not in body
    assert body == "Just a normal reply with **markdown**."


def test_buffer_only_progress_no_final() -> None:
    buf = TurnProgressBuffer()
    buf.on_agent_text("Working on it.")
    buf.on_tool()
    body = buf.format_answer()
    assert "-# intermediate" in body
    assert "> Working on it." in body


def test_format_progress_answer_empty() -> None:
    assert format_progress_answer(intermediate=[], final="") == ""


def test_format_progress_answer_model_stamp_permanent() -> None:
    body = format_progress_answer(
        intermediate=["Reading files."],
        final="## Done\n\nAll good.",
        model_label="Grok 4.5",
    )
    assert body.startswith("> *Model: Grok 4.5*\n\n")
    assert "-# intermediate" in body
    assert "> Reading files." in body
    assert "## Done" in body


def test_buffer_format_answer_model_stamp() -> None:
    buf = TurnProgressBuffer()
    buf.on_agent_text("Just a normal reply.")
    body = buf.format_answer(model_label="Claude 4.5 Sonnet")
    assert body.startswith("> *Model: Claude 4.5 Sonnet*\n\n")
    assert "Just a normal reply." in body


def test_status_render_includes_blockquote_progress() -> None:
    v = TurnStatusView()
    v.on_tool_call(tool_call_id="1", title="read_file", kind=None)
    v.set_progress("I'll start with vault session setup and AWS access checks.")
    body = v.render()
    assert "📖" in body
    # First content line is the icon line when no model stamp is set
    assert body.split("\n", 1)[0].startswith("📖")
    assert "\n> I'll start with vault session setup" in body


def test_status_progress_accumulates_sequentially() -> None:
    buf = TurnProgressBuffer()
    buf.on_agent_text("I'll start with vault session setup.")
    buf.on_tool()
    buf.on_agent_text("AWS is on BAR-Admin.")
    buf.on_tool()
    buf.on_agent_text("Clear climb into mid-2026.")

    v = TurnStatusView()
    v.on_tool_call(tool_call_id="1", title="read_file", kind=None)
    v.set_progress_lines(buf.progress_lines())
    body = v.render()
    assert "> I'll start with vault session setup." in body
    assert "> AWS is on BAR-Admin." in body
    assert "> Clear climb into mid-2026." in body
    # order preserved
    assert body.index("I'll start") < body.index("AWS is on") < body.index("Clear climb")


def test_status_progress_truncates_keeps_newest() -> None:
    v = TurnStatusView()
    # Many lines — oldest should drop first, newest kept
    lines = [f"Step {i}: " + ("x" * 80) for i in range(40)]
    v.set_progress_lines(lines)
    body = v.render()
    assert len(body) <= 1900
    assert "⏳" in body.split("\n", 1)[0]
    assert "Step 39:" in body
    assert "> …" in body  # marker that older lines were omitted


def test_status_progress_truncates_single_long_line() -> None:
    v = TurnStatusView()
    v.set_progress("x" * 5000)
    body = v.render()
    assert len(body) <= 1900
    assert "⏳" in body.split("\n", 1)[0]
    assert "…" in body


def test_status_progress_with_model_stamp_truncates() -> None:
    v = TurnStatusView(model_label="Grok 4.5")
    lines = [f"Step {i}: " + ("x" * 80) for i in range(40)]
    v.set_progress_lines(lines)
    body = v.render()
    assert len(body) <= 1900
    assert body.startswith("> *Model: Grok 4.5*")
    assert "Step 39:" in body
