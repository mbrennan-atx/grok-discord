"""Fence-aware Discord chunker (2000-char limit).

Simplified port of ccdb's splitter: never split inside a fence when avoidable;
close/reopen fences across chunks. GFM tables are fenced as monospace blocks.
"""

from __future__ import annotations

import re

DISCORD_MAX_CHARS = 2000
EFFECTIVE_MAX = DISCORD_MAX_CHARS - 50


def normalize_answer(text: str) -> str:
    """Collapse runaway blank lines and trim outer whitespace."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_message(text: str, max_chars: int = EFFECTIVE_MAX) -> list[str]:
    if not text:
        return []

    text = _wrap_loose_tables(text)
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


def _wrap_loose_tables(text: str) -> str:
    """If a pipe-table block is not already fenced, wrap it in ```."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    table_buf: list[str] = []

    def flush_table() -> None:
        nonlocal table_buf
        if not table_buf:
            return
        body = "\n".join(line.rstrip("\n\r") for line in table_buf)
        out.append("```\n" + body + "\n```\n")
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
