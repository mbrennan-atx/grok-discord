from grok_discord.discord_ui.status import (
    TurnStatusView,
    categorize_tool,
    icon_for,
    label_for,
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
