"""Fence-aware Discord chunker (2000-char limit).

Never split inside a fence when avoidable; close/reopen fences across chunks.
GFM pipe tables are rewritten to labeled bullets (Discord does not render tables;
fencing them as monospace is unreadable).
"""

from __future__ import annotations

import re

DISCORD_MAX_CHARS = 2000
EFFECTIVE_MAX = DISCORD_MAX_CHARS - 50

# GFM separator cells: ---, :---, ---:, :---:
_SEP_CELL = re.compile(r"^:?-{1,}:?$")


def normalize_answer(text: str) -> str:
    """Collapse runaway blank lines and trim outer whitespace."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_message(text: str, max_chars: int = EFFECTIVE_MAX) -> list[str]:
    if not text:
        return []

    text = _rewrite_loose_tables(text)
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
    return [c for c in chunks if c.strip()]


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
    window = text[:max_chars]
    # Prefer paragraph break
    idx = window.rfind("\n\n")
    if idx >= max_chars // 3:
        return idx + 2
    idx = window.rfind("\n")
    if idx >= max_chars // 3:
        return idx + 1
    idx = window.rfind(" ")
    if idx >= max_chars // 3:
        return idx + 1
    return max_chars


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
