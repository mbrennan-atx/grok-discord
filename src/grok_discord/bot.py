"""Discord bot: threads → Grok ACP sessions."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from grok_discord.acp import AcpError, SessionUpdate
from grok_discord.attachments import format_attachment_note, save_attachments
from grok_discord.channel_context import wrap_user_prompt
from grok_discord.commands.defs import (
    GROK_PASSTHROUGH,
    TEXT_COMMANDS,
    help_text,
    resolve_passthrough_prompt,
)
from grok_discord.commands.effort import (
    EFFORT_LEVEL_SET,
    EFFORT_SLASH_CHOICES,
    normalize_effort,
    parse_model_and_effort,
)
from grok_discord.commands.mcp_status import mcp_doctor_report
from grok_discord.commands.model_set import (
    ModelSetDirective,
    extract_model_set_directive,
    parse_model_set_payload,
)
from grok_discord.commands.models_catalog import (
    fetch_catalog,
    filter_for_autocomplete,
    format_catalog,
    resolve_model_id,
)
from grok_discord.commands.pending_restart import (
    consume_pending,
    now_pending,
    pending_path,
)
from grok_discord.commands.restart import restart_gateway
from grok_discord.discord_ui.chunker import chunk_message, normalize_answer
from grok_discord.discord_ui.progress import TurnProgressBuffer
from grok_discord.discord_ui.status import (
    TurnStatusView,
    format_model_stamp,
    pretty_model_name,
)
from grok_discord.thread_title import (
    PROVISIONAL_THREAD_NAME,
    extract_thread_directives,
    fallback_title_from_prompt,
    format_rename_status_suffix,
    infer_tag,
    is_provisional_title,
    rename_instruction,
    sanitize_title,
)

if TYPE_CHECKING:
    from grok_discord.config import Config
    from grok_discord.session_service import SessionService

logger = logging.getLogger(__name__)

_TEXT_CMD_RE = re.compile(r"^/([a-zA-Z][\w-]*)(?:\s+(.*))?$", re.DOTALL)
_MODEL_SCOPES = ("thread", "channel", "harness")
_SWITCH_MODEL_ID_RE = re.compile(r"model to `([^`]+)`")


def _directive_model_label(switch_msg: str, directive: ModelSetDirective) -> str:
    match = _SWITCH_MODEL_ID_RE.search(switch_msg or "")
    name = match.group(1) if match else directive.query
    return f"`{name}`"


class GrokDiscordBot(commands.Bot):
    def __init__(self, config: Config, sessions: SessionService) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        super().__init__(command_prefix="!", intents=intents)
        self.config = config
        self.sessions = sessions
        # thread_id → meta (rename/tag) attempts this process (cap fallback after N misses)
        self._rename_attempts: dict[int, int] = {}

    async def setup_hook(self) -> None:
        self._register_slash_commands()
        # Register in exactly one scope. Syncing the same names to both
        # global and guild makes Discord show every command twice.
        if self.config.discord_guild_id:
            guild = discord.Object(id=self.config.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            g_synced = await self.tree.sync(guild=guild)
            await self._clear_global_application_commands()
            logger.info(
                "Slash commands synced guild-only guild=%s count=%s "
                "(global cleared to avoid duplicates)",
                self.config.discord_guild_id,
                len(g_synced),
            )
        else:
            synced = await self.tree.sync()
            logger.info("Slash commands synced global count=%s", len(synced))

    async def _clear_global_application_commands(self) -> None:
        """PUT [] to the app's global command list (guild scope unchanged)."""
        app_id = self.application_id
        if app_id is None and self.user is not None:
            app_id = self.user.id
        if app_id is None:
            logger.warning("Cannot clear global slash commands: no application_id yet")
            return
        route = discord.http.Route(
            "PUT",
            "/applications/{application_id}/commands",
            application_id=app_id,
        )
        await self.http.request(route, json=[])
        logger.info("Cleared global application commands")

    def _register_slash_commands(self) -> None:
        @self.tree.command(name="stop", description="Cancel the in-flight Grok turn")
        async def stop(interaction: discord.Interaction) -> None:
            await self._slash_stop(interaction)

        @self.tree.command(
            name="new", description="Start a fresh Grok session in this thread"
        )
        async def new(interaction: discord.Interaction) -> None:
            await self._slash_new(interaction)

        @self.tree.command(
            name="status", description="Gateway status for this thread (session map)"
        )
        async def status(interaction: discord.Interaction) -> None:
            await self._slash_status(interaction)

        @self.tree.command(name="help", description="How to use grok-discord")
        async def help_cmd(interaction: discord.Interaction) -> None:
            await self._slash_help(interaction)

        @self.tree.command(
            name="restart", description="Restart the grok-discord gateway process"
        )
        async def restart(interaction: discord.Interaction) -> None:
            await self._slash_restart(interaction)

        @self.tree.command(
            name="mcps",
            description="MCP server health (grok mcp doctor); tools work in normal chat",
        )
        @app_commands.describe(server="Optional server name (e.g. glean, slack)")
        async def mcps(
            interaction: discord.Interaction, server: str | None = None
        ) -> None:
            await self._slash_mcps(interaction, server=server or "")

        # Explicit passthroughs (keep option names stable for Discord UX).
        @self.tree.command(
            name="session-info",
            description="Grok session details (auth, model, turns, context)",
        )
        async def session_info(interaction: discord.Interaction) -> None:
            await self._slash_passthrough(interaction, "session-info")

        @self.tree.command(
            name="context",
            description="Context window breakdown for this Grok session",
        )
        async def context(interaction: discord.Interaction) -> None:
            await self._slash_passthrough(interaction, "context")

        @self.tree.command(
            name="compact",
            description="Compress conversation history to free context",
        )
        @app_commands.describe(note="Optional note about what to keep")
        async def compact(
            interaction: discord.Interaction, note: str | None = None
        ) -> None:
            await self._slash_passthrough(interaction, "compact", arg=note or "")

        @self.tree.command(
            name="model",
            description="List models, or switch model (+ optional effort)",
        )
        @app_commands.describe(
            name="Model id (autocomplete). Omit to list all available models.",
            effort="Reasoning effort for reasoning models",
            scope="Apply to this thread, this channel, or the harness default",
        )
        @app_commands.choices(
            effort=[
                app_commands.Choice(name=level, value=level)
                for level in EFFORT_SLASH_CHOICES
            ],
            scope=[
                app_commands.Choice(name=scope, value=scope)
                for scope in _MODEL_SCOPES
            ],
        )
        async def model(
            interaction: discord.Interaction,
            name: str | None = None,
            effort: str | None = None,
            scope: str | None = None,
        ) -> None:
            await self._slash_model(
                interaction,
                name=name or "",
                effort=effort or "",
                scope=scope or "thread",
            )

        @model.autocomplete("name")
        async def model_name_autocomplete(
            interaction: discord.Interaction, current: str
        ) -> list[app_commands.Choice[str]]:
            return await self._model_autocomplete(current)

        @self.tree.command(
            name="effort",
            description="Show or set reasoning effort on the current model",
        )
        @app_commands.describe(level="Effort level (omit to show current)")
        @app_commands.choices(
            level=[
                app_commands.Choice(name=level, value=level)
                for level in EFFORT_SLASH_CHOICES
            ]
        )
        async def effort(
            interaction: discord.Interaction, level: str | None = None
        ) -> None:
            await self._slash_effort(interaction, level=level or "")

        @self.tree.command(
            name="doctor", description="Grok environment / terminal diagnostic report"
        )
        async def doctor(interaction: discord.Interaction) -> None:
            await self._slash_passthrough(interaction, "doctor")

        @self.tree.command(
            name="workflows",
            description="List or inspect Grok workflow runs (text, not the TUI dashboard)",
        )
        async def workflows(interaction: discord.Interaction) -> None:
            await self._slash_passthrough(interaction, "workflows")

        @self.tree.command(
            name="workflow",
            description="Launch or manage a Grok workflow",
        )
        @app_commands.describe(
            args="Name, JSON args, or pause|resume|stop|save <run>",
        )
        async def workflow(
            interaction: discord.Interaction, args: str | None = None
        ) -> None:
            await self._slash_passthrough(
                interaction, "workflow", arg=args or ""
            )

        # Ensure catalog and registered set stay aligned (tests + future adds).
        registered = {c.name for c in self.tree.get_commands()}
        expected = {
            "stop",
            "new",
            "status",
            "help",
            "restart",
            "mcps",
            "model",
            "effort",
        } | {c.name for c in GROK_PASSTHROUGH}
        missing = expected - registered
        if missing:
            raise RuntimeError(f"slash commands not registered: {sorted(missing)}")

    async def on_ready(self) -> None:
        assert self.user is not None
        logger.info("Logged in as %s (%s)", self.user, self.user.id)
        # Only act on the first ready (reconnects also fire on_ready).
        if getattr(self, "_post_restart_done", False):
            return
        self._post_restart_done = True
        asyncio.create_task(
            self._handle_pending_restart_bump(),
            name="post-restart-bump",
        )

    async def _handle_pending_restart_bump(self) -> None:
        """If /restart left a marker, re-warm that thread's ACP session and post."""
        path = pending_path(self.config.db_path)
        pending = consume_pending(path)
        if pending is None:
            return
        if pending.thread_id is None:
            logger.info("Pending restart had no thread_id; nothing to bump")
            return

        thread_id = pending.thread_id
        sid: str | None = pending.session_id
        resume_note = "no prior session map"
        try:
            # Re-warm the Grok session that was attached to this thread.
            sid = await self.sessions.ensure_session(thread_id)
            resume_note = f"session `{sid}` resumed"
        except Exception as exc:
            logger.exception("Post-restart ensure_session failed for %s", thread_id)
            resume_note = f"session warm failed: {exc}"

        body = (
            f"✅ **grok-discord** back online\n"
            f"• trigger: `{pending.reason}`\n"
            f"• {resume_note}\n"
            f"• downtime ≈ {pending.age_s:.0f}s"
        )
        try:
            channel = self.get_channel(thread_id) or await self.fetch_channel(thread_id)
            if isinstance(channel, discord.Thread):
                await channel.send(body)
                logger.info(
                    "Posted post-restart bump to thread %s session=%s",
                    thread_id,
                    sid,
                )
            else:
                logger.warning(
                    "Pending restart thread %s is not a Thread (got %s)",
                    thread_id,
                    type(channel).__name__,
                )
        except discord.HTTPException:
            logger.exception("Failed to post post-restart bump to thread %s", thread_id)

    async def _request_restart(
        self,
        *,
        thread: discord.Thread | None,
        user_id: int | None,
        reason: str = "slash_restart",
    ) -> str:
        """Persist bump target, cancel in-flight turn, schedule clean exit."""
        session_id: str | None = None
        guild_id: int | None = None
        parent_id: int | None = None
        thread_id: int | None = None
        if thread is not None:
            thread_id = thread.id
            guild_id = thread.guild.id if thread.guild else None
            parent_id = thread.parent_id
            rec = await self.sessions.store.get(thread.id)
            if rec is not None:
                session_id = rec.session_id

        pending = now_pending(
            thread_id=thread_id,
            session_id=session_id,
            user_id=user_id,
            reason=reason,
            guild_id=guild_id,
            parent_channel_id=parent_id,
        )

        async def _cancel() -> None:
            if thread_id is not None and self.sessions.is_busy(thread_id):
                try:
                    await self.sessions.cancel(thread_id)
                except Exception:
                    logger.exception("cancel before restart failed for %s", thread_id)

        return await restart_gateway(
            pending=pending,
            db_path=self.config.db_path,
            stop_coro=self.sessions.broker.stop,
            cancel_coro=_cancel,
        )

    # ── Access ────────────────────────────────────────────────────

    def _allowed(self, user_id: int) -> bool:
        if not self.config.allow_user_ids:
            return True
        return user_id in self.config.allow_user_ids

    def _in_home_channel(self, channel: discord.abc.Messageable) -> bool:
        home = self.config.discord_channel_ids
        if isinstance(channel, discord.Thread):
            parent = channel.parent
            return parent is not None and parent.id in home
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            return channel.id in home
        return False

    # ── Messages ──────────────────────────────────────────────────

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        if not self._allowed(message.author.id):
            return
        if not self._in_home_channel(message.channel):
            return

        content = (message.content or "").strip()
        if not content and not message.attachments:
            return

        channel = message.channel
        if not isinstance(channel, discord.Thread):
            if isinstance(channel, discord.TextChannel):
                # Provisional name only — first successful agent turn renames
                # to a short topic summary (do not use the raw user message).
                channel = await message.create_thread(name=PROVISIONAL_THREAD_NAME)
            else:
                # Forum posts arrive as threads already
                return

        if self.config.text_slash:
            m = _TEXT_CMD_RE.match(content)
            if m and m.group(1).lower() in TEXT_COMMANDS:
                await self._dispatch_command(
                    channel,
                    m.group(1).lower(),
                    (m.group(2) or "").strip(),
                    reply=message.reply,
                    author=message.author,
                )
                return

        prompt = content
        if message.attachments:
            saved, skipped = await save_attachments(
                message.attachments,
                base_dir=self.config.attachments_dir,
                thread_id=channel.id,
                message_id=message.id,
                max_bytes=self.config.attachments_max_bytes,
            )
            note = format_attachment_note(saved, skipped)
            if note:
                prompt = f"{prompt}\n\n{note}".strip()

        await self._run_prompt(channel, prompt, author=message.author)

    async def _dispatch_command(
        self,
        thread: discord.Thread,
        cmd: str,
        arg: str,
        *,
        reply,
        author: discord.abc.User | None = None,
    ) -> None:
        if cmd == "stop":
            ok = await self.sessions.cancel(thread.id)
            await reply("⏹ Cancelled." if ok else "Nothing to cancel.")
            return
        if cmd in {"new", "clear"}:
            sid = await self.sessions.new_session(
                thread.id, channel_id=thread.parent_id
            )
            await self.sessions.store.clear_meta(thread.id)
            self._rename_attempts.pop(thread.id, None)
            await reply(f"🔄 New session `{sid}`.")
            return
        if cmd == "status":
            st = await self.sessions.status(thread.id)
            await reply(self._format_status(st))
            return
        if cmd == "help":
            await reply(self._help_text())
            return
        if cmd == "restart":
            uid = int(author.id) if author is not None else None
            msg = await self._request_restart(
                thread=thread, user_id=uid, reason="text_restart"
            )
            await reply(msg)
            return
        if cmd in {"mcps", "mcp"}:
            await self._reply_mcp_status(reply, server=arg)
            return
        if cmd in {"model", "models"}:
            await self._reply_model_command(
                thread, arg, reply=reply, author=author
            )
            return
        if cmd == "effort":
            await self._reply_effort_command(thread, arg, reply=reply)
            return

        prompt = resolve_passthrough_prompt(cmd, arg)
        if prompt is not None:
            await reply(f"↗ `{prompt}`")
            await self._run_prompt(
                thread, prompt, author=author, passthrough=True
            )
            return

        await reply(f"Unknown command `/{cmd}`. Try `/help`.")

    def _forum_parent(self, thread: discord.Thread) -> discord.ForumChannel | None:
        parent = thread.parent
        if isinstance(parent, discord.ForumChannel):
            return parent
        return None

    def _available_tag_names(self, thread: discord.Thread) -> list[str]:
        forum = self._forum_parent(thread)
        if forum is None:
            return []
        return [t.name for t in forum.available_tags]

    def _resolve_forum_tag(
        self, thread: discord.Thread, tag_name: str
    ) -> discord.ForumTag | None:
        forum = self._forum_parent(thread)
        if forum is None or not tag_name:
            return None
        want = tag_name.casefold()
        for tag in forum.available_tags:
            if tag.name.casefold() == want:
                return tag
        return None

    def _thread_has_applied_tag(self, thread: discord.Thread) -> bool:
        applied = getattr(thread, "applied_tags", None) or []
        return len(applied) > 0

    async def _meta_needs(
        self, thread: discord.Thread
    ) -> tuple[bool, bool, bool]:
        """Return ``(prompt?, need_title, need_tag)`` for this thread.

        Forum posts always get a title pass while the Discord name is still a
        stub/question/raw first message, and a tag pass until one applied_tag
        is set (store or live Discord state).
        """
        if self._rename_attempts.get(thread.id, 0) >= 3:
            return False, False, False

        record = await self.sessions.store.get(thread.id)
        stored_title = (record.title if record else None) or ""
        stored_tag = (record.tag if record else None) or ""
        discord_name = thread.name or ""

        need_title = False
        if self.config.auto_rename_threads:
            title_done = bool(stored_title) and not is_provisional_title(stored_title)
            if not title_done:
                # First turns, /new, or Discord still shows a provisional name
                if (
                    is_provisional_title(discord_name)
                    or is_provisional_title(stored_title)
                    or not stored_title.strip()
                    or record is None
                ):
                    need_title = True

        need_tag = False
        if (
            self.config.auto_tag_threads
            and self._forum_parent(thread) is not None
            and self._available_tag_names(thread)
        ):
            tag_done = bool(stored_tag.strip()) or self._thread_has_applied_tag(thread)
            if not tag_done:
                need_tag = True

        return (need_title or need_tag), need_title, need_tag

    async def _apply_thread_rename(
        self, thread: discord.Thread, title: str
    ) -> str | None:
        clean = sanitize_title(title)
        if not clean:
            return None
        if clean == thread.name and not is_provisional_title(thread.name):
            # Already good; still persist so we stop re-prompting
            await self.sessions.store.set_title(thread.id, clean)
            return clean
        try:
            await thread.edit(name=clean)
        except discord.HTTPException:
            logger.warning(
                "Failed to rename thread %s → %r", thread.id, clean, exc_info=True
            )
            return None
        await self.sessions.store.set_title(thread.id, clean)
        logger.info("Renamed thread %s → %r", thread.id, clean)
        return clean

    async def _apply_thread_tag(
        self, thread: discord.Thread, tag_name: str
    ) -> str | None:
        """Apply a single forum tag (replaces any existing applied tags)."""
        forum_tag = self._resolve_forum_tag(thread, tag_name)
        if forum_tag is None:
            logger.warning(
                "Unknown forum tag %r for thread %s (available=%s)",
                tag_name,
                thread.id,
                self._available_tag_names(thread),
            )
            return None
        # Already applied as the sole tag → just persist
        applied = list(getattr(thread, "applied_tags", None) or [])
        if len(applied) == 1 and applied[0].id == forum_tag.id:
            await self.sessions.store.set_tag(thread.id, forum_tag.name)
            return forum_tag.name
        try:
            await thread.edit(applied_tags=[forum_tag])
        except discord.HTTPException:
            logger.warning(
                "Failed to tag thread %s → %r", thread.id, forum_tag.name, exc_info=True
            )
            return None
        await self.sessions.store.set_tag(thread.id, forum_tag.name)
        logger.info("Tagged thread %s → %r", thread.id, forum_tag.name)
        return forum_tag.name

    async def _run_prompt(
        self,
        thread: discord.Thread,
        prompt: str,
        *,
        author: discord.abc.User | None = None,
        passthrough: bool = False,
    ) -> None:
        if self.sessions.is_busy(thread.id):
            await thread.send("⏳ Already working in this thread. `/stop` to cancel.")
            return

        # Raw user text for rename/tag fallback (before channel_context / meta wrap).
        user_text_for_title = prompt if not passthrough else ""

        # Grok slash builtins must stay bare (`/session-info`) so the agent shell
        # can recognize them. Skip channel_context + rename injection.
        if not passthrough and self.config.inject_channel_context:
            author_name = ""
            author_id = 0
            if author is not None:
                author_name = (
                    getattr(author, "display_name", None) or getattr(author, "name", "") or ""
                )
                author_id = int(author.id)
            parent_id = getattr(thread, "parent_id", None)
            guild_id = thread.guild.id if thread.guild else None
            prompt = wrap_user_prompt(
                prompt,
                thread_id=thread.id,
                thread_name=thread.name or "",
                author_name=author_name or "(unknown)",
                author_id=author_id,
                parent_channel_id=int(parent_id) if parent_id else None,
                guild_id=int(guild_id) if guild_id else None,
            )

        ask_meta = False
        need_title = False
        need_tag = False
        available_tags: list[str] = []
        if not passthrough:
            ask_meta, need_title, need_tag = await self._meta_needs(thread)
            if ask_meta:
                available_tags = self._available_tag_names(thread) if need_tag else []
                prompt = (
                    rename_instruction(
                        thread.name,
                        available_tags=available_tags or None,
                        need_title=need_title,
                        need_tag=need_tag,
                    )
                    + prompt
                )

        # Sync sqlite to the live ACP model before stamping. Otherwise the
        # catalog default (grok-4.6) is printed while the session runs
        # something else (seen: gpt-5.6-sol).
        try:
            await self.sessions.ensure_session(
                thread.id, channel_id=thread.parent_id
            )
        except Exception:
            logger.debug("ensure_session before model stamp failed", exc_info=True)
        model_id = await self._model_for_thread(thread.id)
        model_label = pretty_model_name(model_id)
        model_stamp = format_model_stamp(model_id, label=model_label)

        status_view = TurnStatusView(model_label=model_label)
        progress = TurnProgressBuffer()
        status_msg = await thread.send(status_view.render())
        last_edit = 0.0
        last_body = status_view.render()
        started = asyncio.get_running_loop().time()

        def _with_model_stamp(body: str) -> str:
            """Ensure the durable model stamp stays on terminal status lines."""
            text = (body or "").strip()
            if not text:
                return model_stamp
            if text.startswith(model_stamp):
                return text
            return f"{model_stamp}\n{text}"

        async def _edit_status(body: str, *, force: bool = False) -> None:
            nonlocal last_edit, last_body
            if body == last_body and not force:
                return
            now = asyncio.get_running_loop().time()
            # Discord: ~5 edits / 5s; stay well under that
            # Terminal markers may sit under the model stamp line.
            is_terminal = (
                body.startswith("✅")
                or body.startswith("❌")
                or "\n✅" in body
                or "\n❌" in body
            )
            if not force and now - last_edit < 1.2 and not is_terminal:
                return
            try:
                await status_msg.edit(content=body[:1900])
                last_edit = now
                last_body = body
            except discord.HTTPException:
                logger.debug("status edit failed", exc_info=True)

        def _sync_progress_status() -> None:
            """Push the full sequential intermediate trail into the status view."""
            status_view.set_progress_lines(progress.progress_lines())

        async def on_update(update: SessionUpdate) -> None:
            now = asyncio.get_running_loop().time()
            if update.kind == "tool_call":
                progress.on_tool()
                _sync_progress_status()
                status_view.on_tool_call(
                    tool_call_id=update.tool_call_id,
                    title=update.tool_title,
                    kind=update.tool_kind,
                    status=update.tool_status,
                    now=now,
                )
            elif update.kind == "tool_call_update":
                # tool_call_update also counts as tool activity so pre-tool
                # narrations don't get stuck in the "current" buffer forever
                # if the agent only emitted update events (rare).
                if update.tool_status and update.tool_status.lower() in {
                    "in_progress",
                    "pending",
                    "running",
                }:
                    progress.on_tool()
                    _sync_progress_status()
                status_view.on_tool_update(
                    tool_call_id=update.tool_call_id,
                    title=update.tool_title,
                    kind=update.tool_kind,
                    status=update.tool_status,
                    now=now,
                )
            elif update.kind == "agent_message_chunk" and update.text:
                progress.on_agent_text(update.text, message_id=update.message_id)
                _sync_progress_status()
                await _edit_status(status_view.render(now=now))
                return
            elif update.kind == "heartbeat":
                elapsed = int(now - started)
                await _edit_status(
                    status_view.render(
                        elapsed_s=elapsed, heartbeat=True, now=now
                    ),
                    force=True,
                )
                return
            else:
                # thoughts / other — don't thrash the status line
                return

            await _edit_status(status_view.render(now=now))

        try:
            # Don't hold typing for the whole turn (can last minutes); pulse via heartbeat.
            result = await self.sessions.run_turn(
                thread.id,
                prompt,
                channel_id=thread.parent_id,
                on_update=on_update,
            )
        except Exception as exc:
            logger.exception("Turn failed in thread %s", thread.id)
            # Restart mid-turn closes the HTTP session — don't cascade that into
            # another unhandled error in the exception path.
            end = asyncio.get_running_loop().time()
            fail_body = status_view.render_done(
                stop_reason=str(exc),
                elapsed_s=end - started,
                now=end,
                ok=False,
            )
            # Prefer structured timeline; fall back to plain error if empty-ish.
            if "❌" not in fail_body:
                fail_body = _with_model_stamp(f"❌ {exc}")[:1900]
            try:
                await status_msg.edit(content=fail_body[:1900])
            except Exception:
                try:
                    await thread.send(fail_body[:1900])
                except Exception:
                    logger.debug(
                        "could not report turn failure to Discord (session closed?)",
                        exc_info=True,
                    )
            return

        end = asyncio.get_running_loop().time()
        done_body = status_view.render_done(
            stop_reason=result.stop_reason,
            elapsed_s=end - started,
            usage_used=result.usage_used,
            usage_size=result.usage_size,
            now=end,
            ok=True,
        )
        try:
            await status_msg.edit(content=done_body[:1900])
        except discord.HTTPException:
            pass

        # Prefer progress-aware formatting (quoted intermediate + clean final).
        # Fall back to broker answer_text if the buffer somehow stayed empty.
        assembled = progress.format_answer(model_label=model_label)
        answer = normalize_answer(assembled or result.answer_text)
        # If we fell back to raw answer_text, still stamp the model.
        if answer and model_label and not answer.lstrip().startswith("> *Model:"):
            answer = f"{model_stamp}\n\n{answer}"
        # Always strip control lines, even when we're not actively asking for
        # them this turn — models can keep emitting DISCORD_THREAD_RENAME /
        # DISCORD_THREAD_TAG / DISCORD_MODEL_SET out of habit from earlier
        # turns in the same session, and those must never leak into what
        # the user sees.
        new_title: str | None = None
        new_tag: str | None = None
        model_dir: ModelSetDirective | None = None
        if answer:
            answer, new_title, new_tag = extract_thread_directives(
                answer, available_tags=available_tags or None
            )
            answer, model_dir = extract_model_set_directive(answer)

        if ask_meta:
            applied_title: str | None = None
            applied_tag: str | None = None

            if need_title and new_title:
                applied_title = await self._apply_thread_rename(thread, new_title)

            if need_tag:
                tag_candidate = new_tag
                if not tag_candidate:
                    # Prefer model title + user text for keyword fallback
                    tag_candidate = infer_tag(
                        f"{new_title or ''} {user_text_for_title}",
                        available_tags,
                    )
                if tag_candidate:
                    applied_tag = await self._apply_thread_tag(thread, tag_candidate)

            # Missed title and/or tag → count attempt; fallback after 3
            def _title_success(name: str | None) -> bool:
                return bool(name) and not is_provisional_title(name)

            title_ok = (not need_title) or _title_success(applied_title)
            tag_ok = (not need_tag) or bool(applied_tag)
            if title_ok and tag_ok:
                self._rename_attempts.pop(thread.id, None)
            else:
                attempts = self._rename_attempts.get(thread.id, 0) + 1
                self._rename_attempts[thread.id] = attempts
                if attempts >= 3:
                    if need_title and not _title_success(applied_title):
                        fallback = fallback_title_from_prompt(user_text_for_title)
                        if not fallback or is_provisional_title(fallback):
                            # Force a non-provisional stub so we stop re-prompting
                            fallback = "Untitled topic"
                        applied_title = await self._apply_thread_rename(
                            thread, fallback
                        )
                        if applied_title:
                            logger.info(
                                "Thread %s rename fallback after %s attempts → %r",
                                thread.id,
                                attempts,
                                applied_title,
                            )
                    if need_tag and not applied_tag and available_tags:
                        fb_tag = infer_tag(user_text_for_title, available_tags)
                        if not fb_tag:
                            # Last resort: Quick ask if present, else first tag
                            lower = {t.lower(): t for t in available_tags}
                            fb_tag = lower.get("quick ask") or available_tags[0]
                        applied_tag = await self._apply_thread_tag(thread, fb_tag)
                        if applied_tag:
                            logger.info(
                                "Thread %s tag fallback after %s attempts → %r",
                                thread.id,
                                attempts,
                                applied_tag,
                            )
                    # After forced fallbacks, stop re-prompting this process
                    self._rename_attempts[thread.id] = 3

            meta = format_rename_status_suffix(
                done_body, applied_title=applied_title, applied_tag=applied_tag
            )
            if meta:
                done_body = meta
                try:
                    await status_msg.edit(content=_with_model_stamp(done_body)[:1900])
                except discord.HTTPException:
                    pass

        switch_msg: str | None = None
        if model_dir is not None:
            switch_msg = await self._apply_chat_model_set(thread, model_dir)
            if switch_msg.startswith("✅"):
                done_body = (
                    f"{done_body} · model → {model_dir.scope} "
                    f"{_directive_model_label(switch_msg, model_dir)}"
                )
                try:
                    await status_msg.edit(content=_with_model_stamp(done_body)[:1900])
                except discord.HTTPException:
                    pass

        if not answer:
            empty = (
                "_Cancelled._"
                if result.stop_reason == "cancelled"
                else "_No text response._"
            )
            if switch_msg and switch_msg.startswith("✅"):
                empty = switch_msg
            await thread.send(_with_model_stamp(empty)[:1900])
            if switch_msg and switch_msg.startswith("❌"):
                await thread.send(switch_msg[:1900])
            return

        for chunk in chunk_message(answer):
            await thread.send(chunk)
        if switch_msg and switch_msg.startswith("❌"):
            await thread.send(switch_msg[:1900])

    # ── Slash handlers ────────────────────────────────────────────

    async def _slash_stop(self, interaction: discord.Interaction) -> None:
        if not await self._gate(interaction):
            return
        thread = await self._require_thread(interaction)
        if thread is None:
            return
        ok = await self.sessions.cancel(thread.id)
        await interaction.response.send_message(
            "⏹ Cancelled." if ok else "Nothing to cancel."
        )

    async def _slash_new(self, interaction: discord.Interaction) -> None:
        if not await self._gate(interaction):
            return
        thread = await self._require_thread(interaction)
        if thread is None:
            return
        await interaction.response.defer()
        sid = await self.sessions.new_session(
            thread.id, channel_id=thread.parent_id
        )
        # Allow rename/tag prompt again on the next user message after /new
        await self.sessions.store.clear_meta(thread.id)
        self._rename_attempts.pop(thread.id, None)
        await interaction.followup.send(f"🔄 New session `{sid}`.")

    async def _slash_status(self, interaction: discord.Interaction) -> None:
        if not await self._gate(interaction):
            return
        thread = interaction.channel if isinstance(interaction.channel, discord.Thread) else None
        if thread is None:
            st = {
                "session_id": None,
                "cwd": str(self.config.grok_cwd),
                "model": self.config.grok_model,
                "busy": False,
                "agent_running": self.sessions.broker.is_running,
            }
        else:
            st = await self.sessions.status(thread.id)
        await interaction.response.send_message(self._format_status(st))

    async def _slash_help(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(self._help_text(), ephemeral=True)

    async def _slash_restart(self, interaction: discord.Interaction) -> None:
        if not await self._gate(interaction):
            return
        thread = (
            interaction.channel
            if isinstance(interaction.channel, discord.Thread)
            else None
        )
        msg = await self._request_restart(
            thread=thread,
            user_id=int(interaction.user.id),
            reason="slash_restart",
        )
        await interaction.response.send_message(msg)

    async def _slash_mcps(
        self, interaction: discord.Interaction, *, server: str = ""
    ) -> None:
        if not await self._gate(interaction):
            return
        await interaction.response.defer(thinking=True)
        report = await mcp_doctor_report(
            self.config.grok_command,
            server=server.strip() or None,
        )
        # Discord 2000 limit; chunk if needed
        chunks = chunk_message(report.text)
        if not chunks:
            await interaction.followup.send("_No MCP report._")
            return
        await interaction.followup.send(chunks[0])
        for extra in chunks[1:]:
            await interaction.followup.send(extra)

    async def _reply_mcp_status(self, reply, *, server: str = "") -> None:
        # Text-command path: reply may be message.reply (needs awaitable content).
        await reply("🔌 Checking MCP servers…")
        report = await mcp_doctor_report(
            self.config.grok_command,
            server=server.strip() or None,
        )
        # Prefer thread follow-up over reply chain when possible
        for chunk in chunk_message(report.text) or ["_No MCP report._"]:
            await reply(chunk)

    async def _model_autocomplete(
        self, current: str
    ) -> list[app_commands.Choice[str]]:
        try:
            catalog = await fetch_catalog(self.config.grok_command)
        except Exception:
            logger.exception("model autocomplete catalog failed")
            return []
        ids = filter_for_autocomplete(catalog, current)
        # Choice name/value max 100 chars
        return [
            app_commands.Choice(
                name=(f"★ {mid}" if mid == catalog.default_id else mid)[:100],
                value=mid[:100],
            )
            for mid in ids
        ]

    async def _slash_model(
        self,
        interaction: discord.Interaction,
        *,
        name: str = "",
        effort: str = "",
        scope: str = "thread",
    ) -> None:
        if not await self._gate(interaction):
            return
        name = (name or "").strip()
        effort_opt = (effort or "").strip()
        if not name:
            await interaction.response.defer(thinking=True)
            text = await self._model_list_text()
            chunks = chunk_message(text) or ["_No models._"]
            await interaction.followup.send(chunks[0])
            for extra in chunks[1:]:
                await interaction.followup.send(extra)
            return

        thread = await self._require_thread(interaction)
        if thread is None:
            return
        await interaction.response.defer(thinking=True)
        model_id, from_name = parse_model_and_effort(name)
        level = normalize_effort(effort_opt) or from_name
        if effort_opt and level is None:
            await interaction.followup.send(
                f"❌ Unknown effort `{effort_opt}`. "
                f"Use one of: {', '.join(EFFORT_SLASH_CHOICES)}."
            )
            return
        result = await self._switch_model(
            thread.id,
            model_id,
            effort=level,
            scope=scope,
            channel_id=thread.parent_id,
        )
        await interaction.followup.send(result)

    async def _slash_effort(
        self, interaction: discord.Interaction, *, level: str = ""
    ) -> None:
        if not await self._gate(interaction):
            return
        thread = await self._require_thread(interaction)
        if thread is None:
            return
        await interaction.response.defer(thinking=True)
        result = await self._set_effort(thread.id, level)
        await interaction.followup.send(result)

    async def _reply_model_command(
        self,
        thread: discord.Thread,
        arg: str,
        *,
        reply,
        author: discord.abc.User | None = None,
    ) -> None:
        del author
        arg = (arg or "").strip()
        if not arg:
            await reply("📋 Loading model catalog…")
            text = await self._model_list_text()
            for chunk in chunk_message(text) or ["_No models._"]:
                await reply(chunk)
            return
        model_id, effort, scope = self._parse_model_scope(arg)
        if not model_id:
            await reply("❌ Usage: `/model <id> [effort] [thread|channel|harness]`")
            return
        result = await self._switch_model(
            thread.id,
            model_id,
            effort=effort,
            scope=scope,
            channel_id=thread.parent_id,
        )
        await reply(result)

    @staticmethod
    def _parse_model_scope(arg: str) -> tuple[str, str | None, str]:
        parsed = parse_model_set_payload(arg)
        if parsed is None:
            return "", None, "thread"
        return parsed.query, parsed.effort, parsed.scope

    async def _reply_effort_command(
        self,
        thread: discord.Thread,
        arg: str,
        *,
        reply,
    ) -> None:
        result = await self._set_effort(thread.id, arg)
        await reply(result)

    async def _switch_model(
        self,
        thread_id: int,
        model_id: str,
        *,
        effort: str | None = None,
        scope: str = "thread",
        channel_id: int | None = None,
    ) -> str:
        """Validate ``model_id`` and switch via ``session/set_model``.

        Optional ``effort`` is sent as ``reasoningEffort`` on the same RPC
        (CLI-equivalent of ``/model <id> <effort>``).
        """
        try:
            catalog = await fetch_catalog(self.config.grok_command)
        except Exception:
            logger.exception("fetch model catalog failed for /model switch")
            catalog = None

        if catalog is not None and catalog.models and model_id not in catalog.ids:
            resolved, candidates = resolve_model_id(catalog, model_id)
            if resolved:
                model_id = resolved
            elif candidates:
                listed = ", ".join(f"`{c}`" for c in candidates[:8])
                extra = " …" if len(candidates) > 8 else ""
                return (
                    f"❌ `{model_id}` matches more than one model: {listed}{extra}. "
                    "Name one id."
                )
            else:
                return (
                    f"❌ Unknown model `{model_id}`. Run `/model` with no id to list "
                    "valid ids."
                )

        if effort is not None and effort not in EFFORT_LEVEL_SET:
            return (
                f"❌ Unknown effort `{effort}`. "
                f"Use one of: {', '.join(EFFORT_SLASH_CHOICES)}."
            )

        try:
            switch = await self.sessions.switch_model(
                thread_id,
                model_id,
                effort=effort,
                scope=scope,
                channel_id=channel_id,
            )
        except ValueError as exc:
            return f"❌ {exc}"
        except AcpError as exc:
            logger.warning(
                "session/set_model failed for %s effort=%s: %s",
                model_id,
                effort,
                exc,
            )
            return f"❌ Could not switch to `{model_id}`: {exc}"
        line = f"✅ Set `{scope}` model to `{switch.model_id}`"
        if effort:
            line += f" · effort `{effort}`"
        line += "."
        if switch.active_model and switch.active_model != switch.model_id:
            line += (
                f"\nThis thread keeps its thread override `{switch.active_model}`."
            )
        if switch.compaction == "compacted":
            line += (
                "\nCompacted this thread's history first — Grok rejects "
                "another provider's reasoning blocks on replay."
            )
        elif switch.compaction == "failed":
            line += (
                "\n⚠️ Could not compact this thread's history first. If the "
                "next turn fails with `Invalid params`, run `/compact` or "
                "`/new`."
            )
        return line

    async def _apply_chat_model_set(
        self, thread: discord.Thread, directive: ModelSetDirective
    ) -> str:
        """Apply a chat-emitted ``DISCORD_MODEL_SET`` after the current turn."""
        return await self._switch_model(
            thread.id,
            directive.query,
            effort=directive.effort,
            scope=directive.scope,
            channel_id=thread.parent_id,
        )

    async def _set_effort(self, thread_id: int, level: str) -> str:
        """Show or set reasoning effort for this thread (gateway-owned RPC)."""
        level = (level or "").strip()
        if not level:
            try:
                st = await self.sessions.status(thread_id)
            except Exception as exc:
                return f"❌ Could not read session status: {exc}"
            mid = st.get("model") or "default"
            eff = st.get("effort")
            eff_s = (
                f"`{eff}`"
                if eff
                else "_(not set; uses `[models].default_reasoning_effort`)_"
            )
            return (
                f"**model** `{mid}`\n"
                f"**effort** {eff_s}\n"
                f"Set with `/effort high` or `/model <id> high`."
            )

        normalized = normalize_effort(level)
        if normalized is None:
            return (
                f"❌ Unknown effort `{level}`. "
                f"Use one of: {', '.join(EFFORT_SLASH_CHOICES)}."
            )
        try:
            model_id, effort = await self.sessions.set_effort(
                thread_id, normalized
            )
        except AcpError as exc:
            logger.warning("set_effort failed: %s", exc)
            return f"❌ Could not set effort `{normalized}`: {exc}"
        return f"✅ Effort `{effort}` on `{model_id}`."

    async def _model_list_text(self, *, query: str | None = None) -> str:
        try:
            catalog = await fetch_catalog(self.config.grok_command)
        except Exception as exc:
            logger.exception("fetch model catalog failed")
            return f"❌ Failed to run `grok models`: {exc}"
        if not catalog.models:
            raw = (catalog.raw or "")[:1500]
            return (
                "❌ Could not parse any models from `grok models`.\n"
                f"```\n{raw or '(empty)'}\n```"
            )
        return format_catalog(catalog, query=query)

    async def _model_for_thread(self, thread_id: int) -> str:
        """Resolve the model id that will answer this turn.

        Prefer the thread store after ``ensure_session`` has synced it to the
        live ACP session, then ``GROK_MODEL``, then the CLI catalog default.
        """
        try:
            st = await self.sessions.status(thread_id)
            mid = st.get("model")
            if mid:
                return str(mid)
        except Exception:
            logger.debug("status lookup for model stamp failed", exc_info=True)

        if self.config.grok_model:
            return self.config.grok_model

        try:
            catalog = await fetch_catalog(self.config.grok_command)
            if catalog.default_id:
                return catalog.default_id
        except Exception:
            logger.debug("catalog lookup for model stamp failed", exc_info=True)

        return "grok-4.5"

    async def _slash_passthrough(
        self,
        interaction: discord.Interaction,
        cmd_name: str,
        *,
        arg: str = "",
    ) -> None:
        if not await self._gate(interaction):
            return
        thread = await self._require_thread(interaction)
        if thread is None:
            return
        prompt = resolve_passthrough_prompt(cmd_name, arg)
        if prompt is None:
            await interaction.response.send_message(
                f"Unknown passthrough `/{cmd_name}`.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"↗ `{prompt}`")
        await self._run_prompt(
            thread, prompt, author=interaction.user, passthrough=True
        )

    async def _gate(self, interaction: discord.Interaction) -> bool:
        if not self._allowed(interaction.user.id):
            await interaction.response.send_message("Not allowed.", ephemeral=True)
            return False
        return True

    async def _require_thread(
        self, interaction: discord.Interaction
    ) -> discord.Thread | None:
        ch = interaction.channel
        if isinstance(ch, discord.Thread):
            return ch
        await interaction.response.send_message("Use this in a thread.", ephemeral=True)
        return None

    @staticmethod
    def _format_status(st: dict[str, object]) -> str:
        effort = st.get("effort")
        effort_s = f"`{effort}`" if effort else "—"
        return (
            f"**session** `{st.get('session_id') or '—'}`\n"
            f"**cwd** `{st.get('cwd')}`\n"
            f"**model** `{st.get('model') or 'default'}`\n"
            f"**effort** {effort_s}\n"
            f"**busy** {st.get('busy')} · **agent** {st.get('agent_running')}"
        )

    def _help_text(self) -> str:
        return help_text(home_channel_ids=self.config.discord_channel_ids)
