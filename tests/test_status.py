from grok_discord.discord_ui.status import (
    TurnStatusView,
    categorize_tool,
    format_model_stamp,
    icon_for,
    label_for,
    pretty_model_name,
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


def test_view_switches_icon_without_tool_names():
    v = TurnStatusView()
    assert v.render() == "⏳ Working…"

    v.on_tool_call(tool_call_id="1", title="search_replace", kind=None)
    assert v.render() == "✏️ Editing…"
    assert "search_replace" not in v.render()
    assert "in_progress" not in v.render()

    v.on_tool_update(
        tool_call_id="1", title=None, kind=None, status="completed"
    )
    # still shows last category after complete (no active)
    assert "✏️" in v.render()

    v.on_tool_call(tool_call_id="2", title="run_terminal_command", kind=None)
    body = v.render()
    assert "💻" in body
    assert "Running" in body
    assert "→" not in body
    assert "completed" not in body


def test_view_failed_and_heartbeat():
    v = TurnStatusView()
    v.on_tool_call(tool_call_id="1", title="run_terminal_command", kind=None)
    v.on_tool_update(tool_call_id="1", title=None, kind=None, status="failed")
    assert v.failed == 1
    assert "⚠️" in v.render()

    v.on_tool_call(tool_call_id="2", title="read_file", kind=None)
    hb = v.render(elapsed_s=42, heartbeat=True)
    assert "Still working… (42s)" in hb
    assert "📖" in hb


def test_trail_shows_prior_categories():
    v = TurnStatusView()
    v.on_tool_call(tool_call_id="1", title="read_file", kind=None)
    v.on_tool_call(tool_call_id="2", title="search_replace", kind=None)
    body = v.render()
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

    v.on_tool_call(tool_call_id="1", title="read_file", kind=None)
    v.set_progress("Reading vault files.")
    body = v.render()
    lines = body.splitlines()
    assert lines[0] == "> *Model: Grok 4.5*"
    assert "📖" in lines[1]
    assert lines[2] == "> Reading vault files."
