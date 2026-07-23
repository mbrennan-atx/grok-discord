"""Discord bot: threads → Grok ACP sessions."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from grok_discord.acp import SessionUpdate
from grok_discord.discord_ui.chunker import chunk_message, normalize_answer

if TYPE_CHECKING:
    from grok_discord.config import Config
    from grok_discord.session_service import SessionService

logger = logging.getLogger(__name__)

_TEXT_COMMANDS = frozenset({"stop", "new", "clear", "status", "compact", "help"})
_TEXT_CMD_RE = re.compile(r"^/([a-zA-Z][\w-]*)(?:\s+(.*))?$", re.DOTALL)


class GrokDiscordBot(commands.Bot):
    def __init__(self, config: Config, sessions: SessionService) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        super().__init__(command_prefix="!", intents=intents)
        self.config = config
        self.sessions = sessions

    async def setup_hook(self) -> None:
        self.tree.add_command(
            app_commands.Command(
                name="stop",
                description="Cancel the in-flight Grok turn",
                callback=self._slash_stop,
            )
        )
        self.tree.add_command(
            app_commands.Command(
                name="new",
                description="Start a fresh Grok session in this thread",
                callback=self._slash_new,
            )
        )
        self.tree.add_command(
            app_commands.Command(
                name="status",
                description="Show Grok session status",
                callback=self._slash_status,
            )
        )
        self.tree.add_command(
            app_commands.Command(
                name="compact",
                description="Compact conversation context",
                callback=self._slash_compact,
            )
        )
        self.tree.add_command(
            app_commands.Command(
                name="help",
                description="How to use grok-discord",
                callback=self._slash_help,
            )
        )
        await self.tree.sync()
        logger.info("Slash commands synced")

    async def on_ready(self) -> None:
        assert self.user is not None
        logger.info("Logged in as %s (%s)", self.user, self.user.id)

    # ── Access ────────────────────────────────────────────────────

    def _allowed(self, user_id: int) -> bool:
        if not self.config.allow_user_ids:
            return True
        return user_id in self.config.allow_user_ids

    def _in_home_channel(self, channel: discord.abc.Messageable) -> bool:
        if isinstance(channel, discord.Thread):
            parent = channel.parent
            return parent is not None and parent.id == self.config.discord_channel_id
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            return channel.id == self.config.discord_channel_id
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
                name = (content.split("\n", 1)[0][:80] or "grok").strip() or "grok"
                channel = await message.create_thread(name=name)
            else:
                # Forum posts arrive as threads already
                return

        if self.config.text_slash:
            m = _TEXT_CMD_RE.match(content)
            if m and m.group(1).lower() in _TEXT_COMMANDS:
                await self._dispatch_command(
                    channel,
                    m.group(1).lower(),
                    (m.group(2) or "").strip(),
                    reply=message.reply,
                )
                return

        prompt = content
        if message.attachments:
            names = ", ".join(a.filename for a in message.attachments)
            prompt = f"{prompt}\n\n[Attachments not yet forwarded: {names}]".strip()

        await self._run_prompt(channel, prompt)

    async def _dispatch_command(
        self,
        thread: discord.Thread,
        cmd: str,
        arg: str,
        *,
        reply,
    ) -> None:
        if cmd == "stop":
            ok = await self.sessions.cancel(thread.id)
            await reply("⏹ Cancelled." if ok else "Nothing to cancel.")
            return
        if cmd in {"new", "clear"}:
            sid = await self.sessions.new_session(thread.id)
            await reply(f"🔄 New session `{sid}`.")
            return
        if cmd == "status":
            st = await self.sessions.status(thread.id)
            await reply(self._format_status(st))
            return
        if cmd == "compact":
            prompt = f"/compact {arg}".strip() if arg else "/compact"
            await self._run_prompt(thread, prompt)
            return
        if cmd == "help":
            await reply(self._help_text())
            return

    async def _run_prompt(self, thread: discord.Thread, prompt: str) -> None:
        if self.sessions.is_busy(thread.id):
            await thread.send("⏳ Already working in this thread. `/stop` to cancel.")
            return

        status_msg = await thread.send("⏳ Working…")
        tool_lines: list[str] = []
        last_edit = 0.0
        started = asyncio.get_running_loop().time()

        async def _edit_status(body: str) -> None:
            nonlocal last_edit
            now = asyncio.get_running_loop().time()
            # Discord: ~5 edits / 5s; stay well under that
            if now - last_edit < 1.2 and not body.startswith("✅") and not body.startswith("❌"):
                return
            try:
                await status_msg.edit(content=body[:1900])
                last_edit = now
            except discord.HTTPException:
                logger.debug("status edit failed", exc_info=True)

        async def on_update(update: SessionUpdate) -> None:
            if update.kind == "tool_call" and update.tool_title:
                tool_lines.append(f"• {update.tool_title}")
            elif update.kind == "tool_call_update" and update.tool_status:
                # annotate last matching tool line if possible
                if update.tool_title:
                    tool_lines.append(f"• {update.tool_title} ({update.tool_status})")
                elif tool_lines and update.tool_status in {"completed", "failed", "in_progress"}:
                    tool_lines[-1] = f"{tool_lines[-1]} → {update.tool_status}"
            elif update.kind == "heartbeat":
                elapsed = int(asyncio.get_running_loop().time() - started)
                body = f"⏳ Still working… ({elapsed}s)\n" + "\n".join(tool_lines[-8:])
                await _edit_status(body or f"⏳ Still working… ({elapsed}s)")
                return

            if tool_lines:
                body = "⏳ Working…\n" + "\n".join(tool_lines[-8:])
            else:
                body = "⏳ Working…"
            await _edit_status(body)

        try:
            # Don't hold typing for the whole turn (can last minutes); pulse via heartbeat.
            result = await self.sessions.run_turn(
                thread.id, prompt, on_update=on_update
            )
        except Exception as exc:
            logger.exception("Turn failed in thread %s", thread.id)
            try:
                await status_msg.edit(content=f"❌ {exc}")
            except discord.HTTPException:
                await thread.send(f"❌ {exc}")
            return

        meta = f"✅ Done · {result.stop_reason}"
        if result.tool_titles:
            meta += f" · {len(result.tool_titles)} tools"
        if result.usage_used is not None and result.usage_size:
            meta += f" · ctx {result.usage_used}/{result.usage_size}"
        try:
            await status_msg.edit(content=meta[:1900])
        except discord.HTTPException:
            pass

        answer = normalize_answer(result.answer_text)
        if not answer:
            await thread.send(
                "_Cancelled._" if result.stop_reason == "cancelled" else "_No text response._"
            )
            return

        for chunk in chunk_message(answer):
            await thread.send(chunk)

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
        sid = await self.sessions.new_session(thread.id)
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

    async def _slash_compact(self, interaction: discord.Interaction) -> None:
        if not await self._gate(interaction):
            return
        thread = await self._require_thread(interaction)
        if thread is None:
            return
        await interaction.response.send_message("🗜️ Compacting…")
        await self._run_prompt(thread, "/compact")

    async def _slash_help(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(self._help_text(), ephemeral=True)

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
        return (
            f"**session** `{st.get('session_id') or '—'}`\n"
            f"**cwd** `{st.get('cwd')}`\n"
            f"**model** `{st.get('model') or 'default'}`\n"
            f"**busy** {st.get('busy')} · **agent** {st.get('agent_running')}"
        )

    @staticmethod
    def _help_text() -> str:
        return (
            "**grok-discord** — Grok Build over ACP\n"
            "• Chat in a thread under the home channel\n"
            "• `/stop` — cancel turn\n"
            "• `/new` — fresh session\n"
            "• `/status` — session info\n"
            "• `/compact` — compact context\n"
            "• `/help` — this message"
        )
