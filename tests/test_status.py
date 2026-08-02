from grok_discord.discord_ui.status import (
    TurnStatusView,
    categorize_tool,
    format_duration,
    format_model_stamp,
    icon_for,
    label_for,
    pretty_model_name,
    short_tool_title,
)


def test_categorize_common_tools():
    assert categorize_tool("search_replace") == "edit"
    assert categorize_tool("read_file") == "read"
    assert categorize_tool("run_terminal_command") == "shell"
    assert categorize_tool("web_search") == "web"
    assert categorize_tool("grep") == "search"
    assert categorize_tool(None, kind="execute") == "shell"
    assert categorize_tool(None, kind="edit") == "edit"
    assert categorize_tool("mystery_tool") == "other"


def test_icons_and_labels():
    assert icon_for("search_replace") == "✏️"
    assert "Edit" in label_for("search_replace")
    assert icon_for("run_terminal_command") == "💻"
    assert icon_for("read_file") == "📖"


def test_format_duration():
    assert format_duration(0.4) == "0.4s"
    assert format_duration(12.2) == "12s"
    assert format_duration(65) == "1m 05s"
    assert format_duration(3725) == "1h 02m"


def test_short_tool_title():
    assert short_tool_title("read_file") == "read_file"
    long = "x" * 100
    assert short_tool_title(long).endswith("…")
    assert len(short_tool_title(long)) == 72


def test_view_switches_icon_and_logs_tools():
    v = TurnStatusView()
    assert v.render() == "⏳ Working…"

    v.on_tool_call(tool_call_id="1", title="search_replace", kind=None, now=100.0)
    live = v.render(now=100.5)
    assert "✏️ Editing…" in live
    assert "in_progress" not in live
    # In-flight tool appears under -# tools with running duration
    assert "-# tools" in live
    assert "search_replace" in live
    assert "…" in live

    v.on_tool_update(
        tool_call_id="1", title=None, kind=None, status="completed", now=101.5
    )
    # completed tool stays in the durable log with duration
    after = v.render(now=102.0)
    assert "✏️" in after
    assert "search_replace · 1.5s" in after

    v.on_tool_call(
        tool_call_id="2", title="run_terminal_command", kind=None, now=102.0
    )
    body = v.render(now=103.0)
    assert "💻" in body
    assert "Running" in body
    assert "→" not in body
    assert "completed" not in body
    assert "run_terminal_command" in body


def test_view_failed_and_heartbeat():
    v = TurnStatusView()
    v.on_tool_call(
        tool_call_id="1", title="run_terminal_command", kind=None, now=1.0
    )
    v.on_tool_update(
        tool_call_id="1", title=None, kind=None, status="failed", now=2.0
    )
    assert v.failed == 1
    assert "⚠️" in v.render(now=2.0)
    assert "failed" in v.render(now=2.0)

    v.on_tool_call(tool_call_id="2", title="read_file", kind=None, now=2.0)
    hb = v.render(elapsed_s=42, heartbeat=True, now=3.0)
    assert "Still working… (42s)" in hb
    assert "📖" in hb


def test_trail_shows_prior_categories():
    v = TurnStatusView()
    v.on_tool_call(tool_call_id="1", title="read_file", kind=None, now=1.0)
    v.on_tool_call(tool_call_id="2", title="search_replace", kind=None, now=2.0)
    body = v.render(now=2.0)
    # prior read icon in trail + current edit
    assert "📖" in body
    assert "✏️" in body
    assert "·" in body


def test_pretty_model_name():
    assert pretty_model_name("grok-4.5") == "Grok 4.5"
    assert pretty_model_name("hub-claude-4.5-sonnet") == "Claude 4.5 Sonnet"
    assert pretty_model_name("hub-kimi-k2.6") == "Kimi K2.6"
    assert pretty_model_name(None) == "default"
    assert pretty_model_name("") == "default"


def test_format_model_stamp():
    assert format_model_stamp("grok-4.5") == "> *Model: Grok 4.5*"
    assert format_model_stamp(None, label="Grok 4.5") == "> *Model: Grok 4.5*"


def test_view_model_stamp_at_top():
    v = TurnStatusView(model_label="Grok 4.5")
    body = v.render()
    assert body.startswith("> *Model: Grok 4.5*")
    assert "⏳ Working…" in body

    v.on_tool_call(tool_call_id="1", title="read_file", kind=None, now=1.0)
    v.set_progress("Reading vault files.")
    body = v.render(now=1.0)
    lines = body.splitlines()
    assert lines[0] == "> *Model: Grok 4.5*"
    assert "📖" in lines[1]
    assert "-# tools" in body
    assert "> Reading vault files." in body


def test_render_done_timeline_and_tokens():
    v = TurnStatusView(model_label="Grok 4.5")
    v.on_tool_call(tool_call_id="1", title="read_file", kind="read", now=10.0)
    v.on_tool_update(
        tool_call_id="1", title=None, kind=None, status="completed", now=10.4
    )
    v.on_tool_call(
        tool_call_id="2", title="run_terminal_command", kind="execute", now=10.4
    )
    v.on_tool_update(
        tool_call_id="2", title=None, kind=None, status="completed", now=18.9
    )
    done = v.render_done(
        stop_reason="end_turn",
        elapsed_s=12.5,
        usage_used=45000,
        usage_size=200000,
        now=22.5,
    )
    assert done.startswith("> *Model: Grok 4.5*")
    assert "✅ Done · end_turn · 12s · 2 tools" in done
    assert "ctx 45,000/200,000" in done
    assert "-# tools" in done
    assert "read_file · 0.4s" in done
    assert "run_terminal_command · 8.5s" in done
