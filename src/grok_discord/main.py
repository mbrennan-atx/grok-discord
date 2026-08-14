"""Entry point: ``grok-discord`` / ``python -m grok_discord.main``."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from logging.handlers import RotatingFileHandler

from grok_discord.acp import AcpBroker
from grok_discord.bot import GrokDiscordBot
from grok_discord.config import Config
from grok_discord.session_service import SessionService
from grok_discord.store import ThreadStore


def _setup_logging(log_file) -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_file, maxBytes=10_000_000, backupCount=5)
        fh.setFormatter(fmt)
        root.addHandler(fh)


async def _amain() -> None:
    config = Config.load()
    _setup_logging(config.log_file)
    log = logging.getLogger("grok_discord")

    store = ThreadStore(config.db_path)
    await store.open()

    broker = AcpBroker(
        command=config.grok_command,
        model=config.grok_model,
        always_approve=config.always_approve,
    )
    sessions = SessionService(
        broker,
        store,
        default_cwd=config.grok_cwd,
        default_model=config.grok_model,
        grok_command=config.grok_command,
        max_parallel_turns=config.max_parallel_turns,
        inject_channel_context=config.inject_channel_context,
    )

    bot = GrokDiscordBot(config, sessions)
    log.info(
        "Starting grok-discord cwd=%s channels=%s auto_rename=%s auto_tag=%s "
        "channel_context=%s answer_mode=%s",
        config.grok_cwd,
        sorted(config.discord_channel_ids),
        config.auto_rename_threads,
        config.auto_tag_threads,
        config.inject_channel_context,
        config.answer_mode,
    )

    # SIGTERM/SIGINT → bot.close() so ``finally`` stops the ACP broker the same
    # way an in-process /restart does (external scripts use SIGTERM, not restart).
    loop = asyncio.get_running_loop()
    closing = False

    def _on_signal(signame: str) -> None:
        nonlocal closing
        if closing:
            return
        closing = True
        log.info("Received %s — closing Discord client cleanly", signame)
        loop.create_task(bot.close(), name=f"signal-close-{signame}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _on_signal, sig.name)
        except NotImplementedError:
            # Windows / limited environments
            pass

    try:
        await bot.start(config.discord_token)
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.remove_signal_handler(sig)
            except (NotImplementedError, ValueError):
                pass
        await broker.stop()
        await store.close()
        log.info("Shutdown complete")


def main() -> None:
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
