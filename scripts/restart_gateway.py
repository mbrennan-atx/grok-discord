#!/usr/bin/env python3
"""Programmatic restart that matches Discord ``/restart``.

1. Write ``data/pending_restart.json`` (thread + session for post-start bump)
2. SIGTERM the running unit so main() can stop the ACP broker cleanly
3. Wait for a **new** MainPID (systemd ``Restart=always``) — never block on
   ``systemctl restart`` (that hangs agent tool runs and races the Discord turn)

Usage::

    uv run python scripts/restart_gateway.py
    uv run python scripts/restart_gateway.py --thread-id 1530…
    ./scripts/restart-gateway.sh --thread-id 1530… --reason deploy

Env (optional overrides)::

    GROK_DISCORD_DB, DISCORD_THREAD_ID, DISCORD_GUILD_ID, DISCORD_USER_ID
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

# Allow running without installing as site package when cwd is repo root.
_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from grok_discord.commands.pending_restart import (  # noqa: E402
    now_pending,
    pending_path,
    write_pending,
)

UNIT = "grok-discord.service"
DEFAULT_DB = _ROOT / "data" / "threads.db"


def _db_path() -> Path:
    raw = os.environ.get("GROK_DISCORD_DB", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    # Prefer .env next to service if present
    env_file = _ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("GROK_DISCORD_DB="):
                val = line.split("=", 1)[1].strip().strip("\"'")
                if val:
                    p = Path(val).expanduser()
                    if not p.is_absolute():
                        p = (_ROOT / p).resolve()
                    return p
    return DEFAULT_DB.resolve()


def _lookup_session(db: Path, thread_id: int) -> str | None:
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(str(db))
        try:
            row = con.execute(
                "SELECT session_id FROM threads WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        print(f"warn: sqlite lookup failed: {exc}", file=sys.stderr)
        return None
    if not row:
        return None
    return str(row[0]) if row[0] else None


def _systemctl(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sudo", "-n", "systemctl", *args],
        check=check,
        text=True,
        capture_output=True,
    )


def _main_pid() -> int | None:
    r = _systemctl("show", UNIT, "-p", "MainPID", "--value")
    if r.returncode != 0:
        return None
    try:
        pid = int((r.stdout or "").strip() or "0")
    except ValueError:
        return None
    return pid if pid > 0 else None


def _is_active() -> bool:
    r = _systemctl("is-active", UNIT)
    return (r.stdout or "").strip() == "active"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--thread-id",
        type=int,
        default=None,
        help="Discord thread to bump after restart (or env DISCORD_THREAD_ID)",
    )
    ap.add_argument("--session-id", default=None, help="Override ACP session id")
    ap.add_argument("--user-id", type=int, default=None)
    ap.add_argument("--guild-id", type=int, default=None)
    ap.add_argument("--parent-channel-id", type=int, default=None)
    ap.add_argument(
        "--reason",
        default="programmatic_restart",
        help="Stored in pending marker (default: programmatic_restart)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=45.0,
        help="Seconds to wait for new MainPID after SIGTERM",
    )
    ap.add_argument(
        "--no-wait",
        action="store_true",
        help="Write marker + SIGTERM and return immediately",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Write pending marker only; do not signal the service",
    )
    args = ap.parse_args()

    thread_id = args.thread_id
    if thread_id is None:
        env_tid = os.environ.get("DISCORD_THREAD_ID", "").strip()
        if env_tid.isdigit():
            thread_id = int(env_tid)

    user_id = args.user_id
    if user_id is None:
        env_uid = os.environ.get("DISCORD_USER_ID", "").strip()
        if env_uid.isdigit():
            user_id = int(env_uid)

    guild_id = args.guild_id
    if guild_id is None:
        env_gid = os.environ.get("DISCORD_GUILD_ID", "").strip()
        if env_gid.isdigit():
            guild_id = int(env_gid)

    parent_id = args.parent_channel_id
    if parent_id is None:
        env_pid = os.environ.get("DISCORD_PARENT_CHANNEL_ID", "").strip()
        if env_pid.isdigit():
            parent_id = int(env_pid)

    db = _db_path()
    session_id = args.session_id
    if session_id is None and thread_id is not None:
        session_id = _lookup_session(db, thread_id)

    pending = now_pending(
        thread_id=thread_id,
        session_id=session_id,
        user_id=user_id,
        reason=args.reason,
        guild_id=guild_id,
        parent_channel_id=parent_id,
    )
    # pid in marker = *this* script's pid is fine; consumer only needs thread/session
    path = pending_path(db)
    write_pending(path, pending)
    print(
        f"pending restart written: {path}\n"
        f"  thread_id={thread_id} session_id={session_id} reason={args.reason}"
    )

    if args.dry_run:
        print("dry-run: not signaling service")
        return 0

    old_pid = _main_pid()
    if old_pid is None:
        print("service has no MainPID; starting unit instead of SIGTERM")
        r = _systemctl("start", UNIT)
        if r.returncode != 0:
            print(r.stderr or r.stdout, file=sys.stderr)
            return r.returncode or 1
        return 0

    print(f"SIGTERM {UNIT} (MainPID={old_pid}) — clean stop + Restart=always")
    # Prefer systemctl kill so systemd tracks the stop; avoid `systemctl restart`
    # which blocks for the full stop+start and has hung agent tool sessions.
    r = _systemctl("kill", "-s", "SIGTERM", UNIT)
    if r.returncode != 0:
        # Fallback: kill the PID directly
        print(f"systemctl kill failed ({r.stderr.strip()}); kill -TERM {old_pid}")
        try:
            os.kill(old_pid, 15)
        except ProcessLookupError:
            pass
        except PermissionError:
            kr = subprocess.run(
                ["sudo", "-n", "kill", "-TERM", str(old_pid)],
                capture_output=True,
                text=True,
            )
            if kr.returncode != 0:
                print(kr.stderr, file=sys.stderr)
                return 1

    if args.no_wait:
        print("no-wait: returning; systemd should respawn the unit")
        return 0

    deadline = time.monotonic() + max(5.0, args.timeout)
    saw_death = False
    while time.monotonic() < deadline:
        time.sleep(0.4)
        pid = _main_pid()
        if pid is None or pid == 0:
            saw_death = True
            continue
        if pid != old_pid and _is_active():
            print(f"up: new MainPID={pid} (was {old_pid})")
            return 0
        if saw_death and pid == old_pid:
            # rare race
            continue
    print(
        f"warn: timed out waiting for new MainPID (old={old_pid}, now={_main_pid()})",
        file=sys.stderr,
    )
    # Still success-ish if active — unit may have been slow to renumber
    return 0 if _is_active() else 1


if __name__ == "__main__":
    raise SystemExit(main())
