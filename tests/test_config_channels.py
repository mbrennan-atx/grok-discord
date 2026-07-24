import os
from pathlib import Path

import pytest

from grok_discord.config import Config


def test_multi_channel_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "DISCORD_BOT_TOKEN=test-token\n"
        "DISCORD_CHANNEL_ID=111\n"
        "DISCORD_CHANNEL_IDS=222,333\n"
        "GROK_CWD=/tmp\n"
    )
    # Clear any inherited env that would clobber load_dotenv
    for key in list(os.environ):
        if key.startswith("DISCORD_") or key.startswith("GROK_"):
            monkeypatch.delenv(key, raising=False)
    cfg = Config.load(env)
    assert cfg.discord_channel_ids == frozenset({111, 222, 333})
    assert cfg.discord_channel_id == 111
    assert cfg.auto_rename_threads is True


def test_csv_primary_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "DISCORD_BOT_TOKEN=test-token\n"
        "DISCORD_CHANNEL_ID=111,222\n"
        "GROK_CWD=/tmp\n"
    )
    for key in list(os.environ):
        if key.startswith("DISCORD_") or key.startswith("GROK_"):
            monkeypatch.delenv(key, raising=False)
    cfg = Config.load(env)
    assert cfg.discord_channel_ids == frozenset({111, 222})
