"""Discord thread title + forum tag helpers.

Gateway injects rename/tag instructions until a real topic title (and, for
forum posts, a category tag) has been applied. The agent emits control lines
in the final answer; the gateway applies them and strips the lines from what
the user sees.
"""

from __future__ import annotations

import re

# Discord thread name limit is 100; leave margin for safety.
_DISCORD_THREAD_NAME_LIMIT = 100
_MAX_TITLE_LENGTH = 80

# Temporary name when we create a thread from a channel message (before rename).
PROVISIONAL_THREAD_NAME = "New chat"

# Agent emits these lines in the final answer; gateway applies and strips them.
_RENAME_LINE_RE = re.compile(
    r"^\s*DISCORD_THREAD_RENAME:\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# Also accept a few accidental variants models sometimes emit.
_RENAME_ALT_RE = re.compile(
    r"^\s*(?:THREAD_RENAME|THREAD_TITLE|DISCORD_TITLE)\s*[:：]\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

_TAG_LINE_RE = re.compile(
    r"^\s*DISCORD_THREAD_TAG:\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

_TAG_ALT_RE = re.compile(
    r"^\s*(?:THREAD_TAG|FORUM_TAG|DISCORD_TAG)\s*[:：]\s*(.+?)\s*$",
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

# Canonical forum tag catalog (names must match #main available_tags).
# Order is display order preference only; IDs live on Discord.
DEFAULT_FORUM_TAGS: tuple[str, ...] = (
    "Status Reports",
    "Grogu",
    "Code",
    "Harness",
    "1:1",
    "Meetings",
    "Vault",
    "Quick ask",
)

# Keyword → tag heuristics for fallback when the model omits DISCORD_THREAD_TAG.
# First match wins; keep patterns specific before broad.
_TAG_HEURISTICS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(status\s*report|weekly\s+(status|update|rollup)|WE[- ]?\d|"
            r"team\s+status|devx\s+status)\b",
            re.I,
        ),
        "Status Reports",
    ),
    (
        re.compile(
            r"\b(grogu|ai\s+tooling|tooling\s+standards|roku\s*code|rmcp|"
            r"skills?\s+registry|agentic\s+skills)\b",
            re.I,
        ),
        "Grogu",
    ),
    (
        re.compile(
            r"\b(1\s*[:/]?\s*1|one[- ]on[- ]one|direct\s+report|agenda\s+for|"
            r"people\s+page|1on1)\b",
            re.I,
        ),
        "1:1",
    ),
    (
        re.compile(
            r"\b(meeting|zoom|transcript|standup|sync\s+notes|call\s+summary)\b",
            re.I,
        ),
        "Meetings",
    ),
    (
        re.compile(
            r"\b(discord|grok[- ]?discord|gateway|mcp|harness|cron|systemd|"
            r"slash\s+command|bot\s+token|session\s+log\s+backfill)\b",
            re.I,
        ),
        "Harness",
    ),
    (
        re.compile(
            r"\b(vault|obsidian|session\s+log|wikilink|frontmatter|para\b)\b",
            re.I,
        ),
        "Vault",
    ),
    (
        re.compile(
            r"\b(mr\b|merge\s+request|gitlab|pipeline|ci\b|build|bug|fix|"
            r"implement|refactor|code|repo|commit|pr\b|teamcity|test\b)\b",
            re.I,
        ),
        "Code",
    ),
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
    # Raw first-message style: long, or ends mid-sentence / ellipsis from truncate.
    # Keep this in sync with _MAX_TITLE_LENGTH (the budget models are told to use
    # for DISCORD_THREAD_RENAME) -- a stricter cutoff here flags a perfectly valid,
    # instructed-length title as "still a stub" and drives it into the fallback loop.
    if len(n) > _MAX_TITLE_LENGTH:
        return True
    if n.endswith("…") or n.endswith("..."):
        return True
    # Lowercase sentence openers common in first messages / forum post stubs
    if re.match(
        r"^(ok|okay|hey|hi|hello|can you|could you|please|i |my |how do|what |"
        r"why |is there|are there|do we|should we|go ahead|help|fix this|"
        r"look at|check |need |want |try |make |add |create |update |write )",
        n,
        re.I,
    ):
        return True
    # Ends with a question mark → almost always the raw user question
    if n.endswith("?"):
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


def sanitize_tag_name(raw: str) -> str:
    """Normalize a free-form tag label (strip quotes, take first token list)."""
    text = (raw or "").strip().strip("`\"'")
    # Models sometimes emit "Status Reports, Code" — take the first
    if "," in text:
        text = text.split(",", 1)[0].strip()
    text = re.sub(r"\s+", " ", text).strip(" .;:|")
    return text


def match_tag_name(raw: str, available: list[str]) -> str | None:
    """Resolve a free-form tag string against available forum tag names.

    Case-insensitive exact match first, then unique substring match.
    """
    want = sanitize_tag_name(raw)
    if not want or not available:
        return None
    lower_map = {a.lower(): a for a in available}
    if want.lower() in lower_map:
        return lower_map[want.lower()]
    # Unique prefix / substring
    hits = [a for a in available if want.lower() in a.lower() or a.lower() in want.lower()]
    if len(hits) == 1:
        return hits[0]
    return None


def extract_tag_directive(
    answer: str, *, available: list[str] | None = None
) -> tuple[str, str | None]:
    """Pull ``DISCORD_THREAD_TAG: …`` out of an agent answer.

    Returns ``(cleaned_answer, matched_tag_name_or_None)``. When ``available``
    is provided, the value is resolved against that catalog; unresolved names
    become ``None`` (line still stripped).
    """
    if not answer:
        return answer, None

    matches = list(_TAG_LINE_RE.finditer(answer))
    alt = list(_TAG_ALT_RE.finditer(answer))
    chosen = matches or alt
    cleaned = _TAG_LINE_RE.sub("", answer)
    cleaned = _TAG_ALT_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not chosen:
        return cleaned, None

    raw = chosen[-1].group(1)
    if available:
        return cleaned, match_tag_name(raw, available)
    return cleaned, sanitize_tag_name(raw) or None


def extract_thread_directives(
    answer: str, *, available_tags: list[str] | None = None
) -> tuple[str, str | None, str | None]:
    """Extract rename + tag directives; return ``(cleaned, title, tag)``."""
    cleaned, title = extract_rename_directive(answer)
    cleaned, tag = extract_tag_directive(cleaned, available=available_tags)
    return cleaned, title, tag


def infer_tag(text: str, available: list[str]) -> str | None:
    """Keyword fallback when the model omits ``DISCORD_THREAD_TAG``."""
    if not available:
        return None
    body = text or ""
    avail_lower = {a.lower(): a for a in available}
    for pattern, tag in _TAG_HEURISTICS:
        if pattern.search(body):
            resolved = avail_lower.get(tag.lower())
            if resolved:
                return resolved
    # Default catch-all if present
    return avail_lower.get("quick ask")


def rename_instruction(
    current_name: str,
    *,
    available_tags: list[str] | None = None,
    need_title: bool = True,
    need_tag: bool = False,
) -> str:
    """Prefix injected until the gateway successfully renames/tags the thread."""
    name = (current_name or "").strip() or "(unnamed)"
    parts = [
        "## Discord thread name",
        f'This conversation is in a Discord thread currently named: "{name}"',
    ]

    if need_title:
        parts.extend(
            [
                "On this turn, choose a short logical thread title that captures "
                "the topic (≤80 chars, plain text, no quotes, no markdown, no "
                "brackets like [grok]).",
                "The current name is a placeholder, a required forum-post stub, "
                "or the user's raw first message — it is NOT the final title. "
                "Always propose a better topic summary (not a question, not a "
                "sentence fragment of the user message).",
                "Include exactly one line in your final answer:",
                "DISCORD_THREAD_RENAME: <title>",
                "The gateway renames the Discord thread and strips that line "
                "from what the user sees. Do this every turn until the name "
                "has been updated.",
            ]
        )

    if need_tag and available_tags:
        tag_list = ", ".join(available_tags)
        parts.extend(
            [
                "",
                "## Discord forum tag",
                "This is a forum post. Assign exactly one category tag from "
                f"this list: {tag_list}",
                "Pick the single best fit for the topic (not multiple).",
                "Include exactly one line in your final answer:",
                "DISCORD_THREAD_TAG: <tag name>",
                "Use the tag name exactly as listed. The gateway applies the "
                "tag and strips that line. Do this every turn until a tag is "
                "applied.",
            ]
        )

    parts.append("---")
    return "\n".join(parts) + "\n"


def format_rename_status_suffix(
    done_body: str, *, applied_title: str | None, applied_tag: str | None
) -> str | None:
    """Append "renamed → X" / "tag → Y" notes onto the terminal status body.

    Returns ``None`` when neither a title nor a tag was applied this turn, so
    the caller can skip the extra edit entirely.
    """
    bits: list[str] = []
    if applied_title:
        bits.append(f"renamed → {applied_title}")
    if applied_tag:
        bits.append(f"tag → {applied_tag}")
    if not bits:
        return None
    return f"{done_body} · " + " · ".join(bits)


def fallback_title_from_prompt(user_text: str, *, max_length: int = 60) -> str:
    """Last-resort title from the user message if the model never emitted a rename."""
    text = (user_text or "").strip()
    # Drop channel_context wrapper if present
    if text.startswith("<channel_context>"):
        parts = text.split("</channel_context>", 1)
        text = parts[1].strip() if len(parts) > 1 else text
    # Drop our own rename instruction if somehow present
    if text.startswith("## Discord thread name"):
        # Take content after the separator if present
        if "\n---\n" in text:
            text = text.split("\n---\n", 1)[1].strip()
    # First non-empty line
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("<"):
            text = line
            break
    text = re.sub(r"^/+\s*", "", text)
    return sanitize_title(text, max_length=max_length)
