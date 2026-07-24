from datetime import datetime, timedelta, timezone
from pathlib import Path

from grok_discord.commands.pending_restart import (
    PendingRestart,
    consume_pending,
    load_pending,
    now_pending,
    pending_path,
    write_pending,
)


def test_pending_path_colocates_with_db(tmp_path: Path) -> None:
    db = tmp_path / "data" / "threads.db"
    assert pending_path(db) == (tmp_path / "data" / "pending_restart.json").resolve()


def test_write_load_consume(tmp_path: Path) -> None:
    path = tmp_path / "pending_restart.json"
    p = now_pending(
        thread_id=1530165352498200617,
        session_id="sess-abc",
        user_id=99,
        reason="slash_restart",
        guild_id=1,
        parent_channel_id=2,
    )
    write_pending(path, p)
    loaded = load_pending(path)
    assert loaded is not None
    assert loaded.thread_id == 1530165352498200617
    assert loaded.session_id == "sess-abc"
    assert loaded.user_id == 99
    assert loaded.reason == "slash_restart"
    assert loaded.guild_id == 1
    assert loaded.parent_channel_id == 2
    assert loaded.age_s < 5

    consumed = consume_pending(path)
    assert consumed is not None
    assert consumed.session_id == "sess-abc"
    assert not path.exists()
    assert consume_pending(path) is None


def test_stale_pending_is_dropped(tmp_path: Path) -> None:
    path = tmp_path / "pending_restart.json"
    old = PendingRestart(
        thread_id=1,
        session_id="x",
        user_id=1,
        requested_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        reason="slash_restart",
        pid=1,
    )
    write_pending(path, old)
    assert consume_pending(path, max_age_s=60) is None
    assert not path.exists()
