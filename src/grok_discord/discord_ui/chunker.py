"""Fence-aware Discord chunker (2000-char limit).

Never split inside a fence when avoidable; close/reopen fences across chunks.
GFM pipe tables are rewritten to labeled bullets (Discord does not render tables;
fencing them as monospace is unreadable).

The model may insert a line containing only ``DISCORD_CHUNK`` to force a
message boundary. Each resulting piece is still safety-split at 2000 chars.
"""

from __future__ import annotations

import re

DISCORD_MAX_CHARS = 2000
EFFECTIVE_MAX = DISCORD_MAX_CHARS - 50

# GFM separator cells: ---, :---, ---:, :---:
_SEP_CELL = re.compile(r"^:?-{1,}:?$")

# Model-emitted message boundary (optional colon, nothing else on the line).
_CHUNK_MARK_RE = re.compile(r"(?m)^[ \t]*DISCORD_CHUNK:?[ \t]*$")

_HEADING_LINE_RE = re.compile(r"(?m)^#{1,3}[ \t]+\S")
_LIST_ITEM_RE = re.compile(r"(?m)^(?:[-*][ \t]|\d+\.[ \t])")
_URL_TAIL_RE = re.compile(r"https?://[^\s]*$")
_UNCLOSED_LINK_LABEL_RE = re.compile(r"\[[^\]]*$")
_UNCLOSED_LINK_DEST_RE = re.compile(r"\[[^\]]*\]\([^)]*$")


def normalize_answer(text: str) -> str:
    """Collapse runaway blank lines and trim outer whitespace."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_message(text: str, max_chars: int = EFFECTIVE_MAX) -> list[str]:
    if not text:
        return []

    text = _rewrite_loose_tables(text)
    pieces = _split_on_chunk_markers(text)
    chunks: list[str] = []
    for piece in pieces:
        chunks.extend(_chunk_oversized(piece, max_chars))
    return [c for c in chunks if c.strip()]


def _split_on_chunk_markers(text: str) -> list[str]:
    """Split on standalone DISCORD_CHUNK lines; drop the marker itself."""
    parts = _CHUNK_MARK_RE.split(text)
    return [p.strip("\n") for p in parts if p.strip()]


def _chunk_oversized(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chars:
            chunks.append(remaining)
            break
        split_at = _find_split_point(remaining, max_chars)
        chunk = remaining[:split_at].rstrip()
        remaining = remaining[split_at:].lstrip("\n")
        chunk, fence_lang = _close_open_fence(chunk)
        if chunk:
            chunks.append(chunk)
        if fence_lang is not None:
            remaining = f"```{fence_lang}\n{remaining}"
    return chunks


def _rewrite_loose_tables(text: str) -> str:
    """Convert unfenced GFM pipe-table blocks to labeled Discord bullets."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    table_buf: list[str] = []

    def flush_table() -> None:
        nonlocal table_buf
        if not table_buf:
            return
        raw = [line.rstrip("\n\r") for line in table_buf]
        out.append(_table_to_bullets(raw))
        if not out[-1].endswith("\n"):
            out[-1] += "\n"
        table_buf = []

    for line in lines:
        stripped = line.rstrip("\n\r")
        if stripped.strip().startswith("```"):
            flush_table()
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        if _is_table_line(stripped):
            table_buf.append(line)
        else:
            flush_table()
            out.append(line)
    flush_table()
    return "".join(out)


def _table_to_bullets(table_lines: list[str]) -> str:
    """Turn a GFM pipe table into `- **col0:** col1 · col2` bullets."""
    rows: list[list[str]] = []
    for line in table_lines:
        cells = _parse_cells(line)
        if not cells:
            continue
        if _is_separator_row(cells):
            continue
        rows.append(cells)
    if not rows:
        return "\n".join(table_lines) + ("\n" if table_lines else "")

    # Drop a header row when there is at least one data row after it.
    # Header is still useful for 3+ columns as a one-line caption.
    header: list[str] | None = None
    data = rows
    if len(rows) >= 2:
        header = rows[0]
        data = rows[1:]

    bullets: list[str] = []
    if header and len(header) >= 3:
        bullets.append(" · ".join(header))

    for cells in data:
        if len(cells) == 1:
            bullets.append(f"- {cells[0]}")
        elif len(cells) == 2:
            bullets.append(f"- **{cells[0]}:** {cells[1]}")
        else:
            label, *rest = cells
            bullets.append(f"- **{label}:** " + " · ".join(rest))
    return "\n".join(bullets) + "\n"


def _parse_cells(line: str) -> list[str]:
    s = line.strip()
    if not s:
        return []
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _is_separator_row(cells: list[str]) -> bool:
    if not cells:
        return False
    return all(_SEP_CELL.fullmatch(c.replace(" ", "") or "") for c in cells)


def _is_table_line(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    # separator or row
    return s.startswith("|") or s.count("|") >= 2


def _find_split_point(text: str, max_chars: int) -> int:
    """Pick a Discord-safe cut: prefer heading / fence / paragraph / list / line.

    Never returns 0. Falls back to a hard cut at ``max_chars`` only when the
    window has no usable break.
    """
    window = text[:max_chars]
    min_ok = max(1, max_chars // 3)
    fence_open_at = _unclosed_fence_start(window)

    # Overflowing fence: keep the opener with the code if the intro is tiny,
    # otherwise start the next message at the opening ```.
    if fence_open_at is not None:
        if fence_open_at >= min_ok:
            return fence_open_at
        return _split_inside_fence(window, fence_open_at, min_ok, max_chars)

    best: tuple[int, int] | None = None  # (priority, pos) — lower prio wins

    def consider(priority: int, pos: int) -> None:
        nonlocal best
        if pos < min_ok or pos > max_chars:
            return
        if _cut_is_inside_inline(window, pos):
            return
        if best is None or priority < best[0] or (priority == best[0] and pos > best[1]):
            best = (priority, pos)

    for match in _HEADING_LINE_RE.finditer(window):
        consider(0, match.start())

    for pos in _closed_fence_ends(window):
        consider(1, pos)

    idx = window.rfind("\n\n")
    if idx != -1:
        consider(2, idx + 2)

    for match in _LIST_ITEM_RE.finditer(window):
        if match.start() > 0:
            consider(3, match.start())

    idx = window.rfind("\n")
    if idx != -1:
        consider(4, idx + 1)

    idx = _last_safe_space(window, max_chars, min_ok)
    if idx is not None:
        consider(5, idx)

    if best is not None:
        return best[1]
    return max_chars


def _split_inside_fence(window: str, fence_open_at: int, min_ok: int, max_chars: int) -> int:
    """Split a long fence at the last newline (close/reopen handles the rest)."""
    search_from = max(min_ok, fence_open_at + 1)
    idx = window.rfind("\n", search_from)
    if idx >= search_from:
        return idx + 1
    idx = window.rfind(" ", search_from)
    if idx >= search_from:
        return idx + 1
    return max_chars


def _unclosed_fence_start(text: str) -> int | None:
    """Start index of an opening ``` line that is still open at end of text."""
    in_fence = False
    open_at = 0
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.strip().startswith("```"):
            if not in_fence:
                in_fence = True
                open_at = offset
            else:
                in_fence = False
        offset += len(line)
    return open_at if in_fence else None


def _closed_fence_ends(text: str) -> list[int]:
    """Positions immediately after a closing ``` line (outside a fence)."""
    ends: list[int] = []
    in_fence = False
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.strip().startswith("```"):
            if not in_fence:
                in_fence = True
            else:
                in_fence = False
                ends.append(offset + len(line))
        offset += len(line)
    return ends


def _last_safe_space(text: str, max_chars: int, min_ok: int) -> int | None:
    idx = text.rfind(" ", min_ok, max_chars)
    while idx >= min_ok:
        if not _cut_is_inside_inline(text, idx):
            return idx + 1
        idx = text.rfind(" ", min_ok, idx)
    return None


def _cut_is_inside_inline(text: str, idx: int) -> bool:
    """True when ``idx`` sits inside a URL, markdown link, code, or emphasis span."""
    if idx <= 0 or idx > len(text):
        return False
    left = text[:idx]
    if _URL_TAIL_RE.search(left):
        return True
    if _UNCLOSED_LINK_LABEL_RE.search(left) or _UNCLOSED_LINK_DEST_RE.search(left):
        return True
    if _unmatched_inline_backticks(left):
        return True
    if left.count("**") % 2 == 1:
        return True
    if left.count("||") % 2 == 1:
        return True
    return False


def _unmatched_inline_backticks(left: str) -> bool:
    """Odd number of non-fence backticks means we are inside inline code."""
    # Strip ``` tokens so fence markers don't flip the inline-code parity.
    stripped = left.replace("```", "")
    return stripped.count("`") % 2 == 1


def _close_open_fence(chunk: str) -> tuple[str, str | None]:
    """If chunk ends inside a fence, close it and return (lang or '')."""
    in_fence = False
    lang = ""
    for line in chunk.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_fence:
                in_fence = True
                lang = stripped[3:].strip()
            else:
                in_fence = False
                lang = ""
    if in_fence:
        if not chunk.endswith("\n"):
            chunk += "\n"
        chunk += "```"
        return chunk, lang
    return chunk, None
