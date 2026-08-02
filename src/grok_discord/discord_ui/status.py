"""Compact Discord status line for in-flight turns + durable tool timeline.

Live turns still use a single status message whose emoji tracks the current
tool category. As each tool finishes, a persistent log line is appended with
its duration. When the turn ends the same message becomes the permanent
summary (total elapsed, tool list, context tokens when known).

Also formats the durable model stamp shown at the top of live status and the
final answer (``> *Model: Grok 4.5*``).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

# ── Model stamp (live status + permanent final answer) ─────────────

_VERSION_RE = re.compile(r"^\d+(\.\d+)*$")
# e.g. k2.6, gpt5 — letter prefix + digits/dots
_TOKEN_VER_RE = re.compile(r"^[A-Za-z]+\d+(\.\d+)*$")


def pretty_model_name(model_id: str | None) -> str:
    """Human label for a Grok CLI model id.

    ``grok-4.5`` → ``Grok 4.5``;
    ``hub-claude-4.5-sonnet`` → ``Claude 4.5 Sonnet``.
    """
    raw = (model_id or "").strip()
    if not raw:
        return "default"
    s = raw[4:] if raw.lower().startswith("hub-") else raw
    parts: list[str] = []
    for w in re.split(r"[-_\s]+", s):
        if not w:
            continue
        if _VERSION_RE.fullmatch(w):
            parts.append(w)
        elif _TOKEN_VER_RE.fullmatch(w):
            parts.append(w[0].upper() + w[1:])
        elif w.isupper() or any(c.isupper() for c in w[1:]):
            parts.append(w)  # already mixed/upper (e.g. GPT)
        else:
            parts.append(w.capitalize())
    return " ".join(parts) if parts else raw


def format_model_stamp(model_id: str | None, *, label: str | None = None) -> str:
    """Discord blockquote line: ``> *Model: Grok 4.5*``."""
    name = label if label is not None else pretty_model_name(model_id)
    return f"> *Model: {name}*"


# ── Icon + short verb per category ─────────────────────────────────

_CATALOG: dict[str, tuple[str, str]] = {
    "edit": ("✏️", "Editing…"),
    "read": ("📖", "Reading…"),
    "search": ("🔍", "Searching…"),
    "shell": ("💻", "Running…"),
    "web": ("🌐", "Looking up…"),
    "image": ("🖼️", "Imaging…"),
    "browser": ("🧭", "Browsing…"),
    "mcp": ("🔌", "Using tools…"),
    "think": ("🧠", "Thinking…"),
    "other": ("🔧", "Working…"),
    "idle": ("⏳", "Working…"),
    "failed": ("⚠️", "Tool failed…"),
}

# ACP ``kind`` values (when present) → category
_KIND_MAP: dict[str, str] = {
    "edit": "edit",
    "write": "edit",
    "read": "read",
    "search": "search",
    "execute": "shell",
    "shell": "shell",
    "bash": "shell",
    "terminal": "shell",
    "fetch": "web",
    "web": "web",
    "think": "think",
    "delete": "edit",
    "move": "edit",
}

# Substrings in tool title / name (lowercase) → category
# Order matters: first match wins.
_TITLE_RULES: list[tuple[str, str]] = [
    ("search_replace", "edit"),
    ("strreplace", "edit"),
    ("write_file", "edit"),
    ("write", "edit"),
    ("edit", "edit"),
    ("apply_patch", "edit"),
    ("create_file", "edit"),
    ("delete_file", "edit"),
    ("read_file", "read"),
    ("read", "read"),
    ("cat ", "read"),
    ("grep", "search"),
    ("glob", "search"),
    ("find", "search"),
    ("list_dir", "search"),
    ("listdir", "search"),
    ("semantic_search", "search"),
    ("codebase_search", "search"),
    ("web_search", "web"),
    ("web_fetch", "web"),
    ("open_page", "web"),
    ("browse", "browser"),
    ("run_terminal", "shell"),
    ("bash", "shell"),
    ("shell", "shell"),
    ("terminal", "shell"),
    ("command", "shell"),
    ("image_gen", "image"),
    ("image_edit", "image"),
    ("image_to_video", "image"),
    ("video", "image"),
    ("mcp", "mcp"),
    ("use_tool", "mcp"),
]


def categorize_tool(title: str | None, kind: str | None = None) -> str:
    """Map tool title/kind to a status category key."""
    if kind:
        k = kind.strip().lower()
        if k in _KIND_MAP:
            return _KIND_MAP[k]
        # unknown kind string may still be useful
        if k in _CATALOG:
            return k

    name = (title or "").strip().lower()
    if not name:
        return "other"
    for needle, cat in _TITLE_RULES:
        if needle in name:
            return cat
    return "other"


def icon_for(title: str | None, kind: str | None = None) -> str:
    cat = categorize_tool(title, kind)
    return _CATALOG[cat][0]


def label_for(title: str | None, kind: str | None = None) -> str:
    cat = categorize_tool(title, kind)
    return _CATALOG[cat][1]


def format_duration(seconds: float) -> str:
    """Human duration for tool/turn timings (e.g. ``0.4s``, ``12s``, ``1m 05s``)."""
    if seconds < 0:
        seconds = 0.0
    if seconds < 10:
        return f"{seconds:.1f}s"
    if seconds < 60:
        return f"{seconds:.0f}s"
    total = int(round(seconds))
    m, s = divmod(total, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def short_tool_title(title: str | None, *, max_len: int = 72) -> str:
    """Single-line tool label for Discord; collapse whitespace and truncate."""
    t = " ".join((title or "tool").split())
    if not t:
        t = "tool"
    if len(t) <= max_len:
        return t
    return t[: max_len - 1].rstrip() + "…"


@dataclass
class ToolLogEntry:
    """One tool invocation with wall-clock timing."""

    tool_call_id: str
    title: str
    kind: str | None
    cat: str
    started: float
    ended: float | None = None
    status: str = "running"  # running | completed | failed | cancelled


@dataclass
class TurnStatusView:
    """Tracks live status emoji + durable tool timeline for one Discord turn."""

    icon: str = "⏳"
    label: str = "Working…"
    tool_count: int = 0
    failed: int = 0
    # Pretty model name for the durable stamp line (``> *Model: …*``)
    model_label: str | None = None
    # Sequential intermediate narrations (blockquoted under the icon line)
    progress_lines: list[str] = field(default_factory=list)
    # toolCallId → category (active / last known)
    _active: dict[str, str] = field(default_factory=dict)
    # recent categories for a small trail (unique, ordered)
    _trail: list[str] = field(default_factory=list)
    _trail_max: int = 4
    # Ordered tool log (persistent timeline)
    _tools: dict[str, ToolLogEntry] = field(default_factory=dict)
    _tool_order: list[str] = field(default_factory=list)
    _anon_tool_n: int = 0

    def on_tool_call(
        self,
        *,
        tool_call_id: str | None,
        title: str | None,
        kind: str | None,
        status: str | None = None,
        now: float | None = None,
    ) -> None:
        cat = categorize_tool(title, kind)
        self.tool_count += 1
        t = now if now is not None else time.monotonic()
        tid = (tool_call_id or "").strip()
        if not tid:
            self._anon_tool_n += 1
            tid = f"anon-{self._anon_tool_n}"
        if tid not in self._tools:
            self._tools[tid] = ToolLogEntry(
                tool_call_id=tid,
                title=title or "tool",
                kind=kind,
                cat=cat,
                started=t,
            )
            self._tool_order.append(tid)
        else:
            entry = self._tools[tid]
            if title:
                entry.title = title
            if kind:
                entry.kind = kind
            entry.cat = cat
        self._active[tid] = cat
        self._push_trail(cat)
        self._set_from_category(cat)
        if status and status.lower() in {"failed", "error"}:
            self._finish_tool(tid, status="failed", now=t)
            self.failed += 1
            self._set_from_category("failed")

    def on_tool_update(
        self,
        *,
        tool_call_id: str | None,
        title: str | None,
        kind: str | None,
        status: str | None,
        now: float | None = None,
    ) -> None:
        st = (status or "").lower()
        t = now if now is not None else time.monotonic()
        tid = (tool_call_id or "").strip() or None
        cat = None
        if tid and tid in self._active:
            cat = self._active[tid]
        elif title or kind:
            cat = categorize_tool(title, kind)
            if tid and cat:
                self._active[tid] = cat

        if tid and tid in self._tools:
            entry = self._tools[tid]
            if title:
                entry.title = title
            if kind:
                entry.kind = kind
            if cat:
                entry.cat = cat

        if st in {"failed", "error"}:
            self.failed += 1
            if tid:
                self._finish_tool(tid, status="failed", now=t)
                self._active.pop(tid, None)
            self._set_from_category("failed")
            return

        if st in {"completed", "cancelled", "canceled", "success"}:
            done = "cancelled" if st in {"cancelled", "canceled"} else "completed"
            if tid:
                self._finish_tool(tid, status=done, now=t)
                self._active.pop(tid, None)
            # Prefer another in-flight tool's icon, else keep last trail icon
            if self._active:
                last_cat = next(reversed(self._active.values()))
                self._set_from_category(last_cat)
            elif cat:
                self._set_from_category(cat)
            return

        if st in {"in_progress", "pending", "running"} or cat:
            if cat:
                self._push_trail(cat)
                self._set_from_category(cat)

    def _finish_tool(
        self, tool_call_id: str, *, status: str, now: float
    ) -> None:
        entry = self._tools.get(tool_call_id)
        if entry is None:
            return
        if entry.ended is None:
            entry.ended = now
        entry.status = status

    def close_open_tools(self, *, now: float | None = None, status: str = "completed") -> None:
        """Mark any still-running tools finished (turn end / cancel)."""
        t = now if now is not None else time.monotonic()
        for tid in list(self._active.keys()):
            self._finish_tool(tid, status=status, now=t)
        self._active.clear()

    def set_progress(self, text: str | None) -> None:
        """Replace the trail with a single line (compat / simple callers)."""
        if not text:
            return
        self.set_progress_lines([text])

    def set_progress_lines(self, lines: list[str] | None) -> None:
        """Set the full sequential intermediate trail for the status quote block."""
        if not lines:
            return
        cleaned: list[str] = []
        for line in lines:
            flat = " ".join((line or "").split())
            if flat:
                cleaned.append(flat)
        if cleaned:
            self.progress_lines = cleaned

    def _push_trail(self, cat: str) -> None:
        if cat in {"idle", "failed"}:
            return
        if self._trail and self._trail[-1] == cat:
            return
        self._trail.append(cat)
        if len(self._trail) > self._trail_max:
            self._trail = self._trail[-self._trail_max :]

    def _set_from_category(self, cat: str) -> None:
        icon, label = _CATALOG.get(cat, _CATALOG["other"])
        self.icon = icon
        self.label = label

    def tool_log_lines(self, *, now: float | None = None) -> list[str]:
        """One display line per tool in order (with duration when known)."""
        lines: list[str] = []
        for tid in self._tool_order:
            entry = self._tools.get(tid)
            if entry is None:
                continue
            icon = _CATALOG.get(entry.cat, _CATALOG["other"])[0]
            title = short_tool_title(entry.title)
            if entry.ended is not None:
                dur = format_duration(entry.ended - entry.started)
                if entry.status == "failed":
                    lines.append(f"{icon} {title} · {dur} · failed")
                elif entry.status == "cancelled":
                    lines.append(f"{icon} {title} · {dur} · cancelled")
                else:
                    lines.append(f"{icon} {title} · {dur}")
            else:
                elapsed = (now if now is not None else time.monotonic()) - entry.started
                lines.append(f"{icon} {title} · {format_duration(elapsed)}…")
        return lines

    def render(
        self,
        *,
        elapsed_s: int | None = None,
        heartbeat: bool = False,
        now: float | None = None,
    ) -> str:
        """Model stamp, status line, tool timeline, intermediate narrations."""
        stamp = ""
        if self.model_label:
            stamp = format_model_stamp(None, label=self.model_label)

        trail = ""
        # Show a compact icon trail when multiple categories were used
        icons = [_CATALOG[c][0] for c in self._trail if c in _CATALOG]
        if len(icons) > 1:
            prior = icons[:-1]
            if prior:
                trail = " ".join(prior) + " · "

        if heartbeat and elapsed_s is not None:
            head = f"{trail}{self.icon} Still working… ({elapsed_s}s)"
        else:
            head = f"{trail}{self.icon} {self.label}"

        if stamp:
            head = f"{stamp}\n{head}"

        body_sections: list[str] = [head]
        tool_lines = self.tool_log_lines(now=now)
        if tool_lines:
            body_sections.append("-# tools")
            body_sections.extend(f"> {line}" for line in tool_lines)
        if self.progress_lines:
            body_sections.extend(f"> {line}" for line in self.progress_lines)

        packed = "\n".join(body_sections)
        if len(packed) <= 1900:
            return packed

        # Prefer newest tool + progress lines under a fixed head.
        return self._pack_under_budget(head, tool_lines, self.progress_lines, 1900)

    def render_done(
        self,
        *,
        stop_reason: str,
        elapsed_s: float,
        usage_used: int | None = None,
        usage_size: int | None = None,
        now: float | None = None,
        ok: bool = True,
    ) -> str:
        """Permanent post-turn status: totals + full tool timeline."""
        t = now if now is not None else time.monotonic()
        self.close_open_tools(now=t, status="completed" if ok else "cancelled")

        stamp = ""
        if self.model_label:
            stamp = format_model_stamp(None, label=self.model_label)

        mark = "✅" if ok else "❌"
        head = f"{mark} Done · {stop_reason} · {format_duration(elapsed_s)}"
        if self.tool_count:
            head += f" · {self.tool_count} tools"
        if self.failed:
            head += f" · {self.failed} failed"
        if usage_used is not None and usage_size:
            head += f" · ctx {usage_used:,}/{usage_size:,}"
        elif usage_used is not None:
            head += f" · ctx {usage_used:,}"

        if stamp:
            head = f"{stamp}\n{head}"

        tool_lines = self.tool_log_lines(now=t)
        if not tool_lines:
            return head[:1900]

        body = head + "\n-# tools\n" + "\n".join(f"> {line}" for line in tool_lines)
        if len(body) <= 1900:
            return body
        return self._pack_under_budget(head, tool_lines, [], 1900)

    def _pack_under_budget(
        self,
        head: str,
        tool_lines: list[str],
        progress_lines: list[str],
        budget: int,
    ) -> str:
        """Keep head; drop oldest tool/progress lines until under budget."""
        tools = list(tool_lines)
        progress = list(progress_lines)
        omit_tools = False
        omit_progress = False

        def pack() -> str:
            parts = [head]
            if tools:
                parts.append("-# tools")
                if omit_tools:
                    parts.append("> …")
                parts.extend(f"> {line}" for line in tools)
            if progress:
                if omit_progress:
                    parts.append("> …")
                parts.extend(f"> {line}" for line in progress)
            return "\n".join(parts)

        body = pack()
        if len(body) <= budget:
            return body

        # Drop oldest progress first, then oldest tools
        while progress and len(pack()) > budget:
            progress.pop(0)
            omit_progress = True
        while tools and len(pack()) > budget:
            tools.pop(0)
            omit_tools = True

        body = pack()
        if len(body) <= budget:
            return body
        return head[:budget]
