"""Load configuration from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _truthy(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _csv_ids(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()
    out: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return frozenset(out)


def _load_channel_ids() -> frozenset[int]:
    """Home channels: ``DISCORD_CHANNEL_ID`` (+ optional ``DISCORD_CHANNEL_IDS``).

    ``DISCORD_CHANNEL_ID`` may be a single snowflake or a comma-separated list.
    Extra IDs may also live in ``DISCORD_CHANNEL_IDS``.
    """
    primary = _csv_ids(os.environ.get("DISCORD_CHANNEL_ID"))
    extra = _csv_ids(os.environ.get("DISCORD_CHANNEL_IDS"))
    combined = primary | extra
    if not combined:
        raise ValueError(
            "DISCORD_CHANNEL_ID must be a numeric snowflake "
            "(or comma-separated list); optional DISCORD_CHANNEL_IDS for more"
        )
    return frozenset(combined)


@dataclass(frozen=True)
class Config:
    discord_token: str
    # All home channel snowflakes (text + forum parents). Threads under any of
    # these are answered.
    discord_channel_ids: frozenset[int]
    # First configured ID — logging / primary only; membership uses the set.
    discord_channel_id: int
    discord_guild_id: int | None
    allow_user_ids: frozenset[int]

    grok_command: str
    grok_model: str | None
    grok_cwd: Path
    always_approve: bool
    answer_mode: str  # finalize | live
    max_parallel_turns: int
    show_thoughts: bool
    text_slash: bool
    # Inject DISCORD_THREAD_RENAME instruction on first turn of each thread
    auto_rename_threads: bool
    # Forum posts: inject DISCORD_THREAD_TAG and apply available_tags on rename
    auto_tag_threads: bool
    # Tag turns as Discord-origin (session rules + per-turn <channel_context>)
    inject_channel_context: bool

    db_path: Path
    log_file: Path | None
    # Directory attachments are downloaded into: {attachments_dir}/{thread_id}/{message_id}/{name}
    attachments_dir: Path
    attachments_max_bytes: int

    @classmethod
    def load(cls, env_file: str | Path | None = None) -> Config:
        if env_file:
            load_dotenv(env_file)
        else:
            load_dotenv()

        token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("DISCORD_BOT_TOKEN is required")

        channel_ids = _load_channel_ids()
        # Stable primary: prefer explicit DISCORD_CHANNEL_ID first token
        primary_raw = (os.environ.get("DISCORD_CHANNEL_ID") or "").split(",")[0].strip()
        primary = int(primary_raw) if primary_raw.isdigit() else next(iter(channel_ids))

        guild_raw = os.environ.get("DISCORD_GUILD_ID", "").strip()
        guild_id = int(guild_raw) if guild_raw.isdigit() else None

        # Empty allowlist = any user in a home channel. Set IDs to lock down.
        allow = _csv_ids(os.environ.get("DISCORD_ALLOW_USER_IDS"))

        model = os.environ.get("GROK_MODEL", "").strip() or None
        # Default to process cwd (set GROK_CWD for a vault/project root).
        cwd = Path(os.environ.get("GROK_CWD", ".")).expanduser()
        answer_mode = os.environ.get("GROK_ANSWER_MODE", "finalize").strip().lower()
        if answer_mode not in {"finalize", "live"}:
            raise ValueError("GROK_ANSWER_MODE must be 'finalize' or 'live'")

        max_parallel = int(os.environ.get("GROK_MAX_PARALLEL_TURNS", "4"))
        db = Path(os.environ.get("GROK_DISCORD_DB", "./data/threads.db")).expanduser()
        log_raw = os.environ.get("GROK_DISCORD_LOG_FILE", "").strip()
        log_file = Path(log_raw).expanduser() if log_raw else None
        attachments_raw = os.environ.get("GROK_DISCORD_ATTACHMENTS_DIR", "").strip()
        attachments_dir = (
            Path(attachments_raw).expanduser() if attachments_raw else db.parent / "attachments"
        )
        attachments_max_mb = float(os.environ.get("GROK_DISCORD_ATTACHMENT_MAX_MB", "10"))
        attachments_max_bytes = int(attachments_max_mb * 1024 * 1024)

        return cls(
            discord_token=token,
            discord_channel_ids=channel_ids,
            discord_channel_id=primary,
            discord_guild_id=guild_id,
            allow_user_ids=allow,
            grok_command=os.environ.get("GROK_COMMAND", "grok").strip() or "grok",
            grok_model=model,
            grok_cwd=cwd,
            always_approve=_truthy(os.environ.get("GROK_ALWAYS_APPROVE"), default=True),
            answer_mode=answer_mode,
            max_parallel_turns=max(1, max_parallel),
            show_thoughts=_truthy(os.environ.get("GROK_SHOW_THOUGHTS"), default=False),
            text_slash=_truthy(os.environ.get("GROK_TEXT_SLASH"), default=True),
            auto_rename_threads=_truthy(
                os.environ.get("GROK_AUTO_RENAME_THREADS"), default=True
            ),
            auto_tag_threads=_truthy(
                os.environ.get("GROK_AUTO_TAG_THREADS"), default=True
            ),
            inject_channel_context=_truthy(
                os.environ.get("GROK_INJECT_CHANNEL_CONTEXT"), default=True
            ),
            db_path=db,
            log_file=log_file,
            attachments_dir=attachments_dir,
            attachments_max_bytes=attachments_max_bytes,
        )
