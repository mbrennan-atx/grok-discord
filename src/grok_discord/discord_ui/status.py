"""Compact Discord status line for in-flight turns (icon-only tool feedback).

Replaces the noisy ``• search_replace → in_progress → completed`` list with a
single-line message whose emoji tracks the current tool category.
"""

from __future__ import annotations

from dataclasses import dataclass, field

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
    # Latest intermediate narration (shown as a blockquote under the icon line)
    progress_snippet: str = ""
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
        """Update the live intermediate narration under the status line."""
        if not text:
            return
        # Collapse whitespace for the compact status quote
        flat = " ".join(text.split())
        self.progress_snippet = flat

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
        """Status line plus optional blockquoted intermediate narration."""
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

        if not self.progress_snippet:
            return head[:1900]

        # Budget: leave room for head + blank line + "> "
        budget = 1900 - len(head) - 4
        if budget < 40:
            return head[:1900]
        snippet = self.progress_snippet
        if len(snippet) > budget:
            snippet = snippet[: budget - 1].rstrip() + "…"
        return f"{head}\n> {snippet}"[:1900]
