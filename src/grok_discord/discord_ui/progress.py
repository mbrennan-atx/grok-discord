"""Assemble intermediate agent narrations vs final answer for Discord.

Grok often emits short progress sentences as separate ``agent_message_chunk``
bursts between tool calls. Naively joining them with ``""`` glues sentences
together (``page.AWS is on…``). This module:

1. Joins streaming chunks safely (same message id / mid-sentence continuity).
2. Treats text that preceded a tool call as *intermediate* progress.
3. Formats intermediate lines as Discord blockquotes so they stay visible but
   visually secondary to the final answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def join_text_chunks(parts: list[str]) -> str:
    """Join streamed text pieces without gluing discrete sentences together.

    Same-stream token chunks usually already include leading spaces. Discrete
    progress sentences often arrive as complete units ending in punctuation
    with the next unit starting uppercase — insert a paragraph break there.
    """
    out = ""
    for part in parts:
        if not part:
            continue
        if not out:
            out = part
            continue
        if out[-1].isspace() or part[0].isspace():
            out += part
            continue
        # Discrete sentence / section boundary between complete units
        if out[-1] in ".!?:;" and (part[0].isupper() or part[0] in "#*-`>"):
            out += "\n\n" + part
            continue
        if out[-1] in ".!?" and part.startswith("#"):
            out += "\n\n" + part
            continue
        # Default: streaming continuation (e.g. mid-word / mid-clause)
        out += part
    return out


def _looks_like_progress_paragraph(para: str) -> bool:
    """Heuristic: short, single-ish sentence status lines without structure."""
    s = para.strip()
    if not s or len(s) > 400:
        return False
    if s.startswith("#") or s.startswith("```") or s.startswith("|"):
        return False
    if s.startswith("- ") or s.startswith("* ") or s.startswith("> "):
        return False
    # Multi-line structured body is not intermediate progress
    if "\n" in s and len(s) > 120:
        return False
    return True


def format_progress_answer(
    *,
    intermediate: list[str],
    final: str,
    model_label: str | None = None,
) -> str:
    """Build the user-visible Discord body for one turn.

    Optional model stamp at the top (permanent). Intermediate narrations become
    line-by-line blockquotes under a small ``-#`` label. The final answer is
    left as normal markdown.
    """
    final = (final or "").strip()
    inter = [p.strip() for p in intermediate if p and p.strip()]

    if not inter and not final:
        return ""

    stamp = f"> *Model: {model_label}*\n\n" if model_label else ""

    if not inter:
        return f"{stamp}{final}"

    # If there is no separate final body, the last intermediate *is* the answer
    # when it looks structured; otherwise quote everything lightly.
    if not final:
        if len(inter) == 1 and not _looks_like_progress_paragraph(inter[0]):
            return f"{stamp}{inter[0]}"
        # All progress, no formal answer — still show as quotes so it's clear
        # these were in-flight notes (unless a single long structured blob).
        if len(inter) == 1 and len(inter[0]) > 400:
            return f"{stamp}{inter[0]}"
        quoted = _quote_lines(inter)
        return f"{stamp}-# intermediate\n{quoted}"

    quoted = _quote_lines(inter)
    return f"{stamp}-# intermediate\n{quoted}\n\n{final}"


def _quote_lines(paragraphs: list[str]) -> str:
    lines: list[str] = []
    for para in paragraphs:
        # One blockquote line per paragraph; collapse internal newlines
        flat = re.sub(r"\s*\n\s*", " ", para.strip())
        if not flat:
            continue
        lines.append(f"> {flat}")
    return "\n".join(lines)


@dataclass
class TurnProgressBuffer:
    """Tracks intermediate vs final agent text for one Discord turn.

    Text that arrives *before* a tool call is intermediate progress. Text that
    remains after the last tool is the final answer. Pure-text turns (no tools)
    treat everything as the final answer.
    """

    intermediate: list[str] = field(default_factory=list)
    _current_parts: list[str] = field(default_factory=list)
    _saw_tool: bool = False

    def on_agent_text(self, text: str | None, *, message_id: str | None = None) -> None:
        # message_id accepted for API symmetry / future use; flush is tool-driven
        # so multi-chunk final answers with changing ids stay intact.
        del message_id
        if not text:
            return
        self._current_parts.append(text)

    def on_tool(self) -> None:
        """Any tool activity marks prior agent text as intermediate progress."""
        self._saw_tool = True
        if self._current_parts:
            self._flush_current()

    def _flush_current(self) -> None:
        joined = join_text_chunks(self._current_parts).strip()
        self._current_parts.clear()
        if not joined:
            return
        # Split multi-paragraph blobs so each progress beat is one quote line
        for para in re.split(r"\n\s*\n", joined):
            p = para.strip()
            if p:
                self.intermediate.append(p)

    def latest_progress(self) -> str:
        """Last progress beat only (compat). Prefer ``progress_lines``."""
        lines = self.progress_lines()
        return lines[-1] if lines else ""

    def progress_lines(self) -> list[str]:
        """Full sequential intermediate trail for live status / review.

        Flushed intermediate paragraphs first, then any in-flight text still in
        the current buffer (so the quote block grows rather than replacing).
        """
        lines = list(self.intermediate)
        if self._current_parts:
            current = join_text_chunks(self._current_parts).strip()
            if current:
                for para in re.split(r"\n\s*\n", current):
                    p = para.strip()
                    if p:
                        lines.append(p)
        return lines

    def finalize(self) -> tuple[list[str], str]:
        """Return ``(intermediate_paragraphs, final_answer)``."""
        final = join_text_chunks(self._current_parts).strip()
        self._current_parts.clear()

        if not self._saw_tool:
            # Pure text turn: nothing is intermediate
            return [], final

        # Tools ran: leftover current buffer is the final answer.
        return list(self.intermediate), final

    def format_answer(self, *, model_label: str | None = None) -> str:
        inter, final = self.finalize()
        return format_progress_answer(
            intermediate=inter, final=final, model_label=model_label
        )
