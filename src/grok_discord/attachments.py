"""Download and persist Discord message attachments for agent access.

Discord attachments are not forwarded to the ACP agent by default — see
gateway issue #2. This module downloads each attachment to a per-thread,
per-message directory on disk and renders a compact note (real paths) that
gets prepended to the agent prompt in place of the old
``[Attachments not yet forwarded: ...]`` stub.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

# Extensions still saved (never silently dropped) but flagged as risky in the
# prompt note so the agent/user knows to treat the content as untrusted.
DANGEROUS_EXTENSIONS = frozenset(
    {
        ".exe", ".bat", ".cmd", ".com", ".msi", ".scr", ".ps1", ".psm1",
        ".sh", ".bash", ".zsh", ".jar", ".app", ".dll", ".so", ".dylib",
        ".vbs", ".js", ".apk",
    }
)

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_NAME_LEN = 200


class AttachmentLike(Protocol):
    """Structural type for what we need from ``discord.Attachment``."""

    filename: str
    size: int
    content_type: str | None

    async def save(
        self, fp: Any, *, seek_begin: bool = True, use_cached: bool = False
    ) -> int: ...


@dataclass(frozen=True)
class SavedAttachment:
    original_filename: str
    path: Path
    size: int
    content_type: str | None
    warning: str | None = None


@dataclass(frozen=True)
class SkippedAttachment:
    original_filename: str
    reason: str


def sanitize_filename(name: str, *, fallback: str = "attachment") -> str:
    """Reduce a Discord-supplied filename to a safe, flat basename.

    Strips directory components (both ``/`` and ``\\`` separators, so this
    also blocks ``../`` traversal), normalizes unicode, replaces any
    character outside ``[A-Za-z0-9._-]`` with ``_``, drops leading dots
    (no hidden files), and truncates to a sane length. Falls back to
    ``fallback`` if nothing safe remains.
    """
    name = unicodedata.normalize("NFKC", name or "")
    name = name.replace("\\", "/")
    name = Path(name).name  # drop any path components / traversal segments
    name = name.strip().lstrip(".")
    name = _UNSAFE_CHARS.sub("_", name)
    name = name[:_MAX_NAME_LEN]
    return name or fallback


def format_size(num_bytes: int) -> str:
    """Human-readable size, e.g. ``12.3 KB``."""
    size = float(num_bytes)
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    return f"{size:.1f} GB"  # pragma: no cover - unreachable in practice


def _dedupe_name(name: str, used: set[str]) -> str:
    if name not in used:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 1
    candidate = f"{stem}-{n}{suffix}"
    while candidate in used:
        n += 1
        candidate = f"{stem}-{n}{suffix}"
    return candidate


async def save_attachments(
    attachments: Sequence[AttachmentLike],
    *,
    base_dir: Path,
    thread_id: int,
    message_id: int,
    max_bytes: int,
) -> tuple[list[SavedAttachment], list[SkippedAttachment]]:
    """Download each attachment to ``base_dir/{thread_id}/{message_id}/``.

    Attachments over ``max_bytes`` are skipped (not downloaded, reported as
    skipped). Filenames are sanitized and de-duplicated within the batch so
    two same-named attachments on one message don't clobber each other.
    """
    saved: list[SavedAttachment] = []
    skipped: list[SkippedAttachment] = []
    used_names: set[str] = set()
    target_dir = base_dir / str(thread_id) / str(message_id)

    for idx, attachment in enumerate(attachments):
        if attachment.size > max_bytes:
            skipped.append(
                SkippedAttachment(
                    original_filename=attachment.filename,
                    reason=(
                        f"exceeds {format_size(max_bytes)} limit "
                        f"({format_size(attachment.size)})"
                    ),
                )
            )
            continue

        safe_name = sanitize_filename(attachment.filename, fallback=f"attachment-{idx}")
        final_name = _dedupe_name(safe_name, used_names)
        used_names.add(final_name)

        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / final_name
        await attachment.save(dest)

        ext = Path(attachment.filename).suffix.lower()
        warning = (
            "executable/script file — treat as untrusted"
            if ext in DANGEROUS_EXTENSIONS
            else None
        )

        saved.append(
            SavedAttachment(
                original_filename=attachment.filename,
                path=dest,
                size=attachment.size,
                content_type=attachment.content_type,
                warning=warning,
            )
        )

    return saved, skipped


def format_attachment_note(
    saved: list[SavedAttachment], skipped: list[SkippedAttachment]
) -> str:
    """Render the prompt block describing saved/skipped attachments.

    Returns ``""`` when there is nothing to report (caller should skip
    appending it in that case).
    """
    if not saved and not skipped:
        return ""
    lines = ["[Discord attachments saved]"]
    for a in saved:
        ctype = a.content_type or "unknown type"
        line = f"- {a.original_filename} \u2192 {a.path} ({format_size(a.size)}, {ctype})"
        if a.warning:
            line += f" [warning: {a.warning}]"
        lines.append(line)
    for s in skipped:
        lines.append(f"- {s.original_filename} \u2192 SKIPPED ({s.reason})")
    return "\n".join(lines)
