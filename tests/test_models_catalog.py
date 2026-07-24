from grok_discord.commands.models_catalog import (
    filter_for_autocomplete,
    format_catalog,
    parse_grok_models_output,
)

SAMPLE = """
You are logged in with grok.com.

Default model: grok-4.5

Available models:
  * grok-4.5 (default)
  - hub-claude-4.6-sonnet
  - hub-kimi-k2.6
  - hub-gpt-5.4
  - hub-gemini-2.5-pro
"""


def test_parse_grok_models_output() -> None:
    cat = parse_grok_models_output(SAMPLE)
    assert cat.default_id == "grok-4.5"
    ids = cat.ids
    assert "grok-4.5" in ids
    assert "hub-kimi-k2.6" in ids
    assert len(ids) == 5
    defaults = [m for m in cat.models if m.is_default]
    assert len(defaults) == 1
    assert defaults[0].id == "grok-4.5"


def test_format_catalog_includes_default_marker() -> None:
    cat = parse_grok_models_output(SAMPLE)
    text = format_catalog(cat)
    assert "default `grok-4.5`" in text
    assert "`hub-kimi-k2.6`" in text
    assert "(default)" in text


def test_format_catalog_filter() -> None:
    cat = parse_grok_models_output(SAMPLE)
    text = format_catalog(cat, query="kimi")
    assert "`hub-kimi-k2.6`" in text
    assert "`hub-gpt-5.4`" not in text


def test_autocomplete_prefix_and_limit() -> None:
    cat = parse_grok_models_output(SAMPLE)
    hits = filter_for_autocomplete(cat, "hub-k")
    assert hits[0].startswith("hub-k") or all("hub-k" in h for h in hits)
    assert "hub-kimi-k2.6" in hits

    empty = filter_for_autocomplete(cat, "")
    assert empty[0] == "grok-4.5"  # default first
    assert len(empty) <= 25


def test_autocomplete_caps_at_25() -> None:
    lines = ["Default model: m0", "Available models:", "  * m0 (default)"]
    for i in range(1, 40):
        lines.append(f"  - m{i}")
    cat = parse_grok_models_output("\n".join(lines))
    assert len(cat.ids) == 40
    assert len(filter_for_autocomplete(cat, "")) == 25
