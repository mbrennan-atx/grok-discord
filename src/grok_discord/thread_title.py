"""Discord thread title helpers: sanitize + extract agent rename directives."""

from __future__ import annotations

import re

# Discord thread name limit is 100; leave margin for safety.
_DISCORD_THREAD_NAME_LIMIT = 100
_MAX_TITLE_LENGTH = 80

# Temporary name when we create a thread from a channel message (before rename).
PROVISIONAL_THREAD_NAME = "New chat"

# Agent emits this line in the final answer; gateway renames and strips it.
_RENAME_LINE_RE = re.compile(
    r"^\s*DISCORD_THREAD_RENAME:\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# Also accept a few accidental variants models sometimes emit.
_RENAME_ALT_RE = re.compile(
    r"^\s*(?:THREAD_RENAME|THREAD_TITLE|DISCORD_TITLE)\s*[:：]\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

_PREFIX_RE = re.compile(
    r"^(?:title|here'?s?\s+(?:a\s+)?(?:suggested\s+)?title|suggested title)\s*[:：]\s*",
    re.IGNORECASE,
)

# Names that mean "not yet given a real topic title"
_PROVISIONAL_NAMES = frozenset(
    {
        "",
        "new chat",
        "new session",
        "grok",
        "thread",
        "(unnamed)",
        "(kept)",
    }
)


def sanitize_title(raw: str, *, max_length: int = _MAX_TITLE_LENGTH) -> str:
    """Normalize a free-form title into a Discord-safe thread name."""
    text = (raw or "").strip()
    text = _PREFIX_RE.sub("", text).strip()
    text = text.strip("`\"'")
    text = re.sub(r"\s+", " ", text)
    # Drop trailing punctuation noise often left by models
    text = text.strip(" .;:|")
    if not text:
        return ""
    if len(text) > max_length:
        cut = text[:max_length].rstrip()
        # Prefer word boundary
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut or text[:max_length].rstrip()
    if len(text) > _DISCORD_THREAD_NAME_LIMIT:
        text = text[:_DISCORD_THREAD_NAME_LIMIT].rstrip()
    return text


def is_provisional_title(name: str | None) -> bool:
    """True if this Discord/store title still needs a topic summary rename."""
    n = (name or "").strip()
    if n.lower() in _PROVISIONAL_NAMES:
        return True
    # Raw first-message style: long, or ends mid-sentence / ellipsis from truncate
    if len(n) > 55:
        return True
    if n.endswith("…") or n.endswith("..."):
        return True
    # Lowercase sentence openers common in first messages
    if re.match(
        r"^(ok|okay|hey|hi|hello|can you|could you|please|i |my |how do|what |why )",
        n,
        re.I,
    ):
        return True
    return False


def extract_rename_directive(answer: str) -> tuple[str, str | None]:
    """Pull ``DISCORD_THREAD_RENAME: …`` (or alt forms) out of an agent answer.

    Returns ``(cleaned_answer, title_or_None)``. If multiple lines match, the
    last one wins.
    """
    if not answer:
        return answer, None

    matches = list(_RENAME_LINE_RE.finditer(answer))
    alt = list(_RENAME_ALT_RE.finditer(answer))
    # Prefer canonical directive; fall back to alt only if none
    chosen = matches or alt
    if not chosen:
        return answer, None

    title = sanitize_title(chosen[-1].group(1))
    cleaned = _RENAME_LINE_RE.sub("", answer)
    cleaned = _RENAME_ALT_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, title or None


def rename_instruction(current_name: str) -> str:
    """Prefix injected until the gateway successfully renames the thread."""
    name = (current_name or "").strip() or "(unnamed)"
    return (
        "## Discord thread name\n"
        f'This conversation is in a Discord thread currently named: "{name}"\n'
        "On this turn, choose a short logical thread title that captures the "
        "topic (≤80 chars, plain text, no quotes, no markdown, no brackets "
        "like [grok]).\n"
        "The current name is a placeholder or the user's raw first message — "
        "it is NOT the final title. Always propose a better topic summary.\n"
        "Include exactly one line in your final answer:\n"
        "DISCORD_THREAD_RENAME: <title>\n"
        "The gateway renames the Discord thread and strips that line from what "
        "the user sees. Do this every turn until the name has been updated.\n"
        "---\n"
    )


def fallback_title_from_prompt(user_text: str, *, max_length: int = 60) -> str:
    """Last-resort title from the user message if the model never emitted a rename."""
    text = (user_text or "").strip()
    # Drop channel_context wrapper if present
    if text.startswith("<channel_context>"):
        parts = text.split("</channel_context>", 1)
        text = parts[1].strip() if len(parts) > 1 else text
    # First non-empty line
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            text = line
            break
    text = re.sub(r"^/+\s*", "", text)
    return sanitize_title(text, max_length=max_length)
