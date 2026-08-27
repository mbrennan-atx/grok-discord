"""Command catalog: gateway-local vs Grok ACP passthrough.

Discord slash names are lowercase with hyphens. Text ``/foo`` accepts the same
names (and a few short aliases). Grok builtins are forwarded as a bare
``/name [args]`` prompt with **no** channel_context / rename wrappers so the
agent shell can recognize them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PassthroughCmd:
    """Grok TUI/shell slash command exposed through Discord."""

    # Discord slash name (and primary text form)
    name: str
    # Sent to Grok (usually same as name)
    grok_name: str
    description: str
    # Optional Discord option name for free-text args (None = no option)
    arg_name: str | None = None
    arg_description: str | None = None
    # Extra text aliases (not separate Discord slash entries)
    text_aliases: tuple[str, ...] = ()


# Gateway-owned (handled in-process; not sent to Grok as a slash string).
GATEWAY_COMMANDS: tuple[str, ...] = (
    "stop",
    "new",
    "clear",
    "status",
    "help",
    "restart",
    "mcps",
    "mcp",  # text alias → same as /mcps
    "model",  # list via grok models; switch is gateway-owned session/set_model
    "models",  # text alias → list catalog
    "effort",  # gateway-owned session/set_model + reasoningEffort
)

# Grok builtins safe/useful over ACP (text responses, no pure TUI modals).
GROK_PASSTHROUGH: tuple[PassthroughCmd, ...] = (
    PassthroughCmd(
        name="session-info",
        grok_name="session-info",
        description="Grok session details (auth, model, turns, context)",
        text_aliases=("info",),
    ),
    PassthroughCmd(
        name="context",
        grok_name="context",
        description="Context window breakdown for this Grok session",
    ),
    PassthroughCmd(
        name="compact",
        grok_name="compact",
        description="Compress conversation history to free context",
        arg_name="note",
        arg_description="Optional note about what to keep",
    ),
    # /model and /effort are gateway-owned (session/set_model + reasoningEffort).
    PassthroughCmd(
        name="doctor",
        grok_name="doctor",
        description="Grok environment / terminal diagnostic report",
    ),
    PassthroughCmd(
        name="workflows",
        grok_name="workflows",
        description="List or inspect Grok workflow runs (TUI dashboard is text-only here)",
    ),
    PassthroughCmd(
        name="workflow",
        grok_name="workflow",
        description="Launch or manage a Grok workflow (pause/resume/stop/save)",
        arg_name="args",
        arg_description="Name, JSON args, or pause|resume|stop|save <run>",
        text_aliases=("wf",),
    ),
)

_PASSTHROUGH_BY_NAME: dict[str, PassthroughCmd] = {}
for _cmd in GROK_PASSTHROUGH:
    _PASSTHROUGH_BY_NAME[_cmd.name] = _cmd
    for _alias in _cmd.text_aliases:
        _PASSTHROUGH_BY_NAME[_alias] = _cmd


def resolve_passthrough_prompt(cmd: str, arg: str = "") -> str | None:
    """Map a text/slash command to a Grok prompt, or None if not a passthrough."""
    key = cmd.strip().lower().lstrip("/")
    spec = _PASSTHROUGH_BY_NAME.get(key)
    if spec is None:
        return None
    arg = (arg or "").strip()
    if arg:
        return f"/{spec.grok_name} {arg}"
    return f"/{spec.grok_name}"


def text_command_names() -> frozenset[str]:
    names = set(GATEWAY_COMMANDS)
    for cmd in GROK_PASSTHROUGH:
        names.add(cmd.name)
        names.update(cmd.text_aliases)
    return frozenset(names)


TEXT_COMMANDS: frozenset[str] = text_command_names()


def help_text(*, home_channel_ids: frozenset[int]) -> str:
    homes = ", ".join(str(i) for i in sorted(home_channel_ids))
    lines = [
        "**grok-discord** — Grok Build over ACP",
        f"• Chat in a thread under a home channel (`{homes}`)",
        "• First turn(s): Grok proposes a short topic title "
        "(`DISCORD_THREAD_RENAME:`) — works for text-channel threads *and* "
        "forum posts (your required post name is treated as a stub)",
        "• Forum posts also get one category tag (`DISCORD_THREAD_TAG:`) from "
        "the channel's available tags (Status Reports, Grogu, Code, …)",
        "",
        "**Gateway**",
        "• `/stop` — cancel in-flight turn",
        "• `/new` — fresh Grok session in this thread",
        "• `/status` — gateway session map (id, cwd, model, busy)",
        "• `/restart` — restart this gateway (systemd)",
        "• `/mcps [name]` — MCP server health (via `grok mcp doctor`)",
        "• `/model [id] [effort] [scope]` — list models, or set the thread, "
        "channel, or harness default model. Asking in chat also works "
        "(agent emits `DISCORD_MODEL_SET:`)",
        "• `/effort [level]` — show or set reasoning effort on current model",
        "• `/help` — this message",
        "",
        "**MCP tools in chat**",
        "• Normal messages already use Grok's configured MCP servers "
        "(Glean, Slack, Jira, …) — always-approve ACP agent",
        "• `/mcps` only inspects health; it does not re-host MCP in Discord",
        "",
        "**Grok (forwarded)**",
    ]
    for cmd in GROK_PASSTHROUGH:
        alias = f" (alias `/{'`, `/'.join(cmd.text_aliases)}`)" if cmd.text_aliases else ""
        lines.append(f"• `/{cmd.name}` — {cmd.description}{alias}")
    lines.append("")
    lines.append("Text form: same names as message prefixes when `GROK_TEXT_SLASH=1`.")
    return "\n".join(lines)
