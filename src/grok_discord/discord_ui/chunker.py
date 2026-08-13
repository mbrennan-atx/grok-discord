"""Fence-aware Discord chunker (2000-char limit).

Fenced code blocks are atomic: a fence that fits in one message is never split
across messages. Only a fence larger than the limit is close/reopened, and each
piece is a complete fence (no empty ```lang / stray closer).

GFM pipe tables are rewritten to labeled bullets (Discord does not render tables).

The model may insert a line containing only ``DISCORD_CHUNK`` to force a
message boundary. Markers inside a fence are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DISCORD_MAX_CHARS = 2000
EFFECTIVE_MAX = DISCORD_MAX_CHARS - 50

# GFM separator cells: ---, :---, ---:, :---:
_SEP_CELL = re.compile(r"^:?-{1,}:?$")

# Model-emitted message boundary (optional colon, nothing else on the line).
_CHUNK_MARK_RE = re.compile(r"(?m)^[ \t]*DISCORD_CHUNK:?[ \t]*\r?$")

_HEADING_LINE_RE = re.compile(r"(?m)^#{1,3}[ \t]+\S")
_LIST_ITEM_RE = re.compile(r"(?m)^(?:[-*][ \t]|\d+\.[ \t])")
_URL_TAIL_RE = re.compile(r"https?://[^\s]*$")
_UNCLOSED_LINK_LABEL_RE = re.compile(r"\[[^\]]*$")
_UNCLOSED_LINK_DEST_RE = re.compile(r"\[[^\]]*\]\([^)]*$")

# Discord fence: 3+ backticks, optional lang. Closer must have at least as many.
_FENCE_OPEN_RE = re.compile(r"^(\s*)(`{3,})([^`\n]*)\s*$")
_FENCE_CLOSE_RE = re.compile(r"^\s*(`{3,})\s*$")


@dataclass(frozen=True, slots=True)
class _Block:
    kind: str  # prose | fence | break
    text: str


def normalize_answer(text: str) -> str:
    """Collapse runaway blank lines and trim outer whitespace."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_message(text: str, max_chars: int = EFFECTIVE_MAX) -> list[str]:
    if not text:
        return []

    text = _rewrite_loose_tables(text)
    blocks = _expand_markers(_parse_blocks(text))
    return _pack_blocks(blocks, max_chars)


# ── tables ──────────────────────────────────────────────────────────


def _rewrite_loose_tables(text: str) -> str:
    """Convert unfenced GFM pipe-table blocks to labeled Discord bullets."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    fence_n = 3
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
        if not in_fence:
            opened = _fence_open(stripped)
            if opened:
                flush_table()
                in_fence = True
                fence_n = opened[0]
                out.append(line)
                continue
        elif _fence_close(stripped, fence_n):
            in_fence = False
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
    return s.startswith("|") or s.count("|") >= 2


# ── blocks ──────────────────────────────────────────────────────────


def _fence_open(line: str) -> tuple[int, str] | None:
    m = _FENCE_OPEN_RE.match(line.rstrip("\n\r"))
    if not m:
        return None
    return len(m.group(2)), m.group(3).strip()


def _fence_close(line: str, n: int) -> bool:
    m = _FENCE_CLOSE_RE.match(line.rstrip("\n\r"))
    return bool(m and len(m.group(1)) >= n)


def _parse_blocks(text: str) -> list[_Block]:
    """Split into prose / fence blocks. An unclosed fence runs to EOF."""
    blocks: list[_Block] = []
    lines = text.splitlines(keepends=True)
    i = 0
    prose: list[str] = []

    def flush_prose() -> None:
        if prose:
            blocks.append(_Block("prose", "".join(prose)))
            prose.clear()

    while i < len(lines):
        opened = _fence_open(lines[i])
        if opened:
            flush_prose()
            n, _lang = opened
            fence = [lines[i]]
            i += 1
            while i < len(lines):
                fence.append(lines[i])
                if _fence_close(lines[i], n):
                    i += 1
                    break
                i += 1
            blocks.append(_Block("fence", "".join(fence)))
            continue
        prose.append(lines[i])
        i += 1
    flush_prose()
    return blocks


def _expand_markers(blocks: list[_Block]) -> list[_Block]:
    """Honor DISCORD_CHUNK in prose only. Markers inside fences stay literal."""
    out: list[_Block] = []
    for block in blocks:
        if block.kind != "prose":
            out.append(block)
            continue
        if not _CHUNK_MARK_RE.search(block.text):
            out.append(block)
            continue
        parts = _CHUNK_MARK_RE.split(block.text)
        for i, part in enumerate(parts):
            if i:
                out.append(_Block("break", ""))
            stripped = part.strip("\n")
            if stripped.strip():
                out.append(_Block("prose", stripped))
    return out


def _pack_blocks(blocks: list[_Block], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""

    def emit(text: str) -> None:
        text = text.rstrip()
        if not text:
            return
        text, _lang = _close_open_fence(text)
        chunks.append(text)

    def flush() -> None:
        nonlocal current
        emit(current)
        current = ""

    def join(a: str, b: str) -> str:
        if not a:
            return b
        if not b:
            return a
        if a.endswith("\n") or b.startswith("\n"):
            return a + b
        return a + "\n" + b

    for block in blocks:
        if block.kind == "break":
            flush()
            continue

        text = block.text
        if block.kind == "fence":
            if len(text) > max_chars:
                flush()
                for piece in _split_huge_fence(text, max_chars):
                    emit(piece)
                continue
            candidate = join(current, text)
            if current and len(candidate) > max_chars:
                flush()
                current = text
            else:
                current = candidate
            continue

        # prose
        if len(text) <= max_chars:
            candidate = join(current, text)
            if current and len(candidate) > max_chars:
                flush()
                current = text
            else:
                current = candidate
            continue

        remaining = text
        if current:
            sep = "" if current.endswith("\n") else "\n"
            room = max_chars - len(current) - len(sep)
            if room > max(32, max_chars // 6):
                split_at = _find_split_point(remaining, room)
                piece = remaining[:split_at].rstrip()
                if piece and not _cut_is_inside_inline(remaining, split_at):
                    current = join(current, piece)
                    remaining = remaining[split_at:].lstrip("\n")
            flush()
        for piece in _chunk_prose(remaining, max_chars):
            emit(piece)

    flush()
    return chunks


def _split_huge_fence(text: str, max_chars: int) -> list[str]:
    """Split a fence that itself exceeds max_chars into complete fences."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return []
    opener = lines[0]
    opened = _fence_open(opener)
    n = opened[0] if opened else 3
    prefix = opener if opener.endswith("\n") else opener + "\n"
    body = lines[1:]
    if body and _fence_close(body[-1], n):
        body = body[:-1]
    close = "`" * n
    budget = max_chars - len(prefix) - len(close)
    if budget < 8:
        budget = 8

    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0

    def emit_buf() -> None:
        nonlocal buf, buf_len
        if not buf:
            return
        body_text = "".join(buf)
        if not body_text.endswith("\n"):
            body_text += "\n"
        chunks.append(prefix + body_text + close)
        buf = []
        buf_len = 0

    for line in body:
        if len(line) > budget:
            emit_buf()
            for i in range(0, len(line), budget):
                piece = line[i : i + budget]
                if not piece.endswith("\n"):
                    piece += "\n"
                chunks.append(prefix + piece + close)
            continue
        if buf and buf_len + len(line) > budget:
            emit_buf()
        buf.append(line)
        buf_len += len(line)
    emit_buf()
    if not chunks:
        closed, _lang = _close_open_fence(text)
        return [closed]
    return chunks


def _chunk_prose(text: str, max_chars: int) -> list[str]:
    if not text:
        return []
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
        if chunk:
            chunks.append(chunk)
    return chunks


def _find_split_point(text: str, max_chars: int) -> int:
    """Pick a Discord-safe cut in prose: heading / paragraph / list / line / space."""
    window = text[:max_chars]
    min_ok = max(1, max_chars // 3)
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

    idx = window.rfind("\n\n")
    if idx != -1:
        consider(1, idx + 2)

    for match in _LIST_ITEM_RE.finditer(window):
        if match.start() > 0:
            consider(2, match.start())

    idx = window.rfind("\n")
    if idx != -1:
        consider(3, idx + 1)

    idx = _last_safe_space(window, max_chars, min_ok)
    if idx is not None:
        consider(4, idx)

    if best is not None:
        return best[1]
    return max_chars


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
    stripped = left.replace("```", "")
    return stripped.count("`") % 2 == 1


def _close_open_fence(chunk: str) -> tuple[str, str | None]:
    """If chunk ends inside a fence, close it and return (lang or '')."""
    in_fence = False
    lang = ""
    n = 3
    for line in chunk.splitlines():
        if not in_fence:
            opened = _fence_open(line)
            if opened:
                n, lang = opened
                in_fence = True
        elif _fence_close(line, n):
            in_fence = False
            lang = ""
    if in_fence:
        if not chunk.endswith("\n"):
            chunk += "\n"
        chunk += "`" * n
        return chunk, lang
    return chunk, None
