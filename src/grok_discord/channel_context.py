"""Mark Discord-origin turns so Grok can distinguish them from CLI/TUI chats.

Two layers (both default on):

1. **Session rules** — passed as ACP ``session/new`` ``_meta.rules`` (same as
   ``grok --rules``). Appended to the system prompt for that session.
2. **Per-turn envelope** — short header prepended to every user message so the
   model still sees channel metadata after resume/load (rules only apply on
   ``session/new``).
"""

from __future__ import annotations

from typing import Any

# Kept short: rules load every session; verbosity burns context.
DISCORD_SESSION_RULES = """\
# Channel: Discord (grok-discord gateway)

You are talking to the user through **Discord**, not the Grok CLI/TUI.

Implications:
- Each Discord **thread** is one Grok session. History is this thread only.
- **Tight replies.** Lead with the answer. Prefer short bullets over long
  prose or multi-section memos. Same facts, less padding.
- **No GFM pipe tables** (`| a | b |`) and **no monospaced text-tables**
  inside code fences. Discord does not render tables; use labeled bullets
  (`- **Label:** value`). Fences are for real code, commands, or logs only.
- Links in prose or bullets (clickable). Never bury URLs inside fences.
- Final answers become Discord messages (2000-char cap). Prefer one
  message. If longer, put a line containing only DISCORD_CHUNK between
  standalone pieces. Never put DISCORD_CHUNK inside a code fence and never
  split a fence yourself — the gateway keeps a fence in one message unless
  that single fence exceeds 2000 chars. Each piece must render alone:
  closed fences, finished links and list items, no mid-sentence cut.
- Tool/status updates stream live as a status message (icon + optional
  blockquoted intermediate narration).
- Do not assume interactive terminal UX (no keybinds, no full-screen TUI).
- Gateway slash commands (`/stop`, `/new`, `/status`, `/restart`, `/mcps`,
  `/help`, and Grok passthroughs like `/session-info`, `/context`, `/compact`,
  `/model`, `/effort`, `/doctor`, `/workflows`, `/workflow`) are handled by
  the gateway. MCP **tools**
  (Glean, Slack, Jira, …) are available during normal chat via the Grok agent;
  `/mcps` only reports server health. Only treat a leading `/…` as user prose
  when it is clearly not one of those commands.
- If the user asks in chat to change the model for this thread, this channel,
  or the harness/system default, do it. Include exactly one line in the final
  answer: `DISCORD_MODEL_SET: <id> [effort] [thread|channel|harness]`
  Scope defaults to `thread`. Map "system" to `harness`. Catalog ids preferred;
  short names (`sonnet`, `opus`, `grok`) are fine. Only emit when they asked
  to switch — do not tell them to run `/model`. The gateway applies after this
  turn and strips the line; the next user message uses the new model.
- When a turn-level `<channel_context>` block is present, treat it as gateway
  metadata (not user prose). Answer the user text after that block.
"""


def session_meta_rules() -> dict[str, Any]:
    """ACP ``session/new`` ``_meta`` fragment."""
    return {"rules": DISCORD_SESSION_RULES}


def wrap_user_prompt(
    user_text: str,
    *,
    thread_id: int,
    thread_name: str,
    author_name: str,
    author_id: int,
    parent_channel_id: int | None = None,
    guild_id: int | None = None,
) -> str:
    """Prepend a compact machine-readable channel header to the user message."""
    name = (thread_name or "").strip() or "(unnamed)"
    author = (author_name or "").strip() or "(unknown)"
    lines = [
        "<channel_context>",
        "channel: discord",
        "gateway: grok-discord",
        f"thread_id: {thread_id}",
        f'thread_name: "{name}"',
        f"author: {author} ({author_id})",
    ]
    if parent_channel_id is not None:
        lines.append(f"parent_channel_id: {parent_channel_id}")
    if guild_id is not None:
        lines.append(f"guild_id: {guild_id}")
    lines.append(
        "output: discord-md; DISCORD_CHUNK between messages if over 1800 chars"
    )
    lines.append(
        "model_switch: if asked, emit DISCORD_MODEL_SET: "
        "<id> [effort] [thread|channel|harness]"
    )
    lines.append("</channel_context>")
    header = "\n".join(lines)
    body = user_text if user_text is not None else ""
    if not body.strip():
        return header
    return f"{header}\n\n{body}"
