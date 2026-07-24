from grok_discord.commands.mcp_status import format_doctor_json


def test_format_doctor_json_summary() -> None:
    data = {
        "servers": [
            {
                "name": "glean",
                "transport": "http",
                "target": "https://roku-be.glean.com/mcp/default",
                "source": "config",
                "healthy": True,
                "checks": [
                    {"label": "handshake OK", "passed": True},
                    {"label": "23 tools discovered", "passed": True},
                ],
            },
            {
                "name": "metastore",
                "transport": "http",
                "target": "http://localhost:8001/mcp/metastore",
                "source": "config",
                "healthy": False,
                "checks": [
                    {
                        "label": "handshake OK",
                        "passed": False,
                        "detail": "Access denied",
                    }
                ],
            },
        ]
    }
    text = format_doctor_json(data)
    assert "1/2 healthy" in text
    assert "`glean`" in text
    assert "`metastore`" in text
    assert "23 tools discovered" in text
    assert "normal chat" in text.lower()


def test_format_doctor_filter_missing() -> None:
    data = {"servers": [{"name": "slack", "healthy": True, "checks": []}]}
    text = format_doctor_json(data, server_filter="nope")
    assert "No MCP server named `nope`" in text
    assert "`slack`" in text


def test_format_doctor_filter_hit() -> None:
    data = {
        "servers": [
            {"name": "slack", "healthy": True, "transport": "http", "checks": []},
            {"name": "glean", "healthy": True, "transport": "http", "checks": []},
        ]
    }
    text = format_doctor_json(data, server_filter="slack")
    assert "`slack`" in text
    assert "`glean`" not in text
