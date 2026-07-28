"""Compact Discord status line for in-flight turns (icon-only tool feedback).

Replaces the noisy ``• search_replace → in_progress → completed`` list with a
single-line message whose emoji tracks the current tool category.

Also formats the durable model stamp shown at the top of live status and the
final answer (``> *Model: Grok 4.5*``).
"""

from __future__ import annotations

import re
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


@dataclass
class TurnStatusView:
    """Tracks the live status emoji for one Discord turn."""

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

    def on_tool_call(
        self,
        *,
        tool_call_id: str | None,
        title: str | None,
        kind: str | None,
        status: str | None = None,
    ) -> None:
        cat = categorize_tool(title, kind)
        self.tool_count += 1
        if tool_call_id:
            self._active[tool_call_id] = cat
        self._push_trail(cat)
        self._set_from_category(cat)
        if status and status.lower() in {"failed", "error"}:
            self.failed += 1
            self._set_from_category("failed")

    def on_tool_update(
        self,
        *,
        tool_call_id: str | None,
        title: str | None,
        kind: str | None,
        status: str | None,
    ) -> None:
        st = (status or "").lower()
        cat = None
        if tool_call_id and tool_call_id in self._active:
            cat = self._active[tool_call_id]
        elif title or kind:
            cat = categorize_tool(title, kind)
            if tool_call_id and cat:
                self._active[tool_call_id] = cat

        if st in {"failed", "error"}:
            self.failed += 1
            if tool_call_id:
                self._active.pop(tool_call_id, None)
            self._set_from_category("failed")
            return

        if st in {"completed", "cancelled", "success"}:
            if tool_call_id:
                self._active.pop(tool_call_id, None)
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

    def render(self, *, elapsed_s: int | None = None, heartbeat: bool = False) -> str:
        """Model stamp (optional), status line, blockquoted intermediate trail."""
        stamp = ""
        if self.model_label:
            stamp = format_model_stamp(None, label=self.model_label)

        trail = ""
        # Show a compact icon trail when multiple categories were used
        icons = [_CATALOG[c][0] for c in self._trail if c in _CATALOG]
        # Dedupe consecutive already handled; drop current icon from trail display
        # if it would double the primary
        if len(icons) > 1:
            # trail of prior categories only (exclude last = current)
            prior = icons[:-1]
            if prior:
                trail = " ".join(prior) + " · "

        if heartbeat and elapsed_s is not None:
            head = f"{trail}{self.icon} Still working… ({elapsed_s}s)"
        else:
            head = f"{trail}{self.icon} {self.label}"

        # Stamp sits above the icon line for the whole turn (live + edits).
        if stamp:
            head = f"{stamp}\n{head}"

        if not self.progress_lines:
            return head[:1900]

        # Budget for the quoted trail under the icon line. Prefer keeping the
        # *newest* lines when we have to drop older ones (Discord 2000 cap).
        budget = 1900 - len(head) - 1  # newline before quotes
        if budget < 40:
            return head[:1900]

        quoted = self._format_progress_quotes(budget)
        if not quoted:
            return head[:1900]
        return f"{head}\n{quoted}"[:1900]

    def _format_progress_quotes(self, budget: int) -> str:
        """Blockquote each progress line; drop oldest if over budget."""
        lines = list(self.progress_lines)
        if not lines:
            return ""

        def pack(items: list[str], *, omit_prefix: bool = False) -> str:
            body = "\n".join(f"> {x}" for x in items)
            if omit_prefix:
                return f"> …\n{body}"
            return body

        packed = pack(lines)
        if len(packed) <= budget:
            return packed

        # Drop oldest lines until it fits (keep a "…" marker if we drop any)
        kept = list(lines)
        while kept:
            candidate = pack(kept, omit_prefix=len(kept) < len(lines))
            if len(candidate) <= budget:
                return candidate
            kept.pop(0)

        # Single oversized line: hard-truncate the newest
        newest = lines[-1]
        prefix = "> …\n> " if len(lines) > 1 else "> "
        room = budget - len(prefix) - 1
        if room < 8:
            return ""
        return f"{prefix}{newest[:room].rstrip()}…"
