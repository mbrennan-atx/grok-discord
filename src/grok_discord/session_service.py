"""Thread-scoped Grok sessions on top of AcpBroker + ThreadStore."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from grok_discord.acp import AcpBroker, AcpError, SessionUpdate, TurnResult
from grok_discord.channel_context import session_meta_rules
from grok_discord.store import ThreadStore

logger = logging.getLogger(__name__)

UpdateCallback = Callable[[SessionUpdate], Awaitable[None]]


class SessionService:
    def __init__(
        self,
        broker: AcpBroker,
        store: ThreadStore,
        *,
        default_cwd: Path,
        default_model: str | None = None,
        max_parallel_turns: int = 4,
        inject_channel_context: bool = True,
    ) -> None:
        self.broker = broker
        self.store = store
        self.default_cwd = default_cwd
        self.default_model = default_model
        self.inject_channel_context = inject_channel_context
        self._global_sem = asyncio.Semaphore(max_parallel_turns)
        self._busy: set[int] = set()

    def is_busy(self, thread_id: int) -> bool:
        return thread_id in self._busy

    def _new_session_meta(self) -> dict | None:
        if not self.inject_channel_context:
            return None
        return session_meta_rules()

    async def ensure_session(self, thread_id: int, *, cwd: Path | None = None) -> str:
        await self.broker.start()
        record = await self.store.get(thread_id)
        work_cwd = Path(record.cwd) if record else (cwd or self.default_cwd)
        work_cwd = work_cwd.expanduser().resolve()

        if record is None:
            session_id = await self.broker.session_new(
                work_cwd, meta=self._new_session_meta()
            )
            await self.store.save(
                thread_id,
                session_id,
                str(work_cwd),
                model=self.default_model,
            )
            return session_id

        # Prefer resume; fall back to load; last resort new session
        caps = self.broker.capabilities
        try:
            if caps.resume:
                await self.broker.session_resume(record.session_id, work_cwd)
            elif caps.load_session:
                await self.broker.session_load(record.session_id, work_cwd)
            else:
                # Agent still has in-memory session if process never died
                pass
            return record.session_id
        except AcpError as exc:
            logger.warning(
                "Resume/load failed for thread %s session %s: %s — creating new",
                thread_id,
                record.session_id,
                exc,
            )
            session_id = await self.broker.session_new(
                work_cwd, meta=self._new_session_meta()
            )
            await self.store.save(
                thread_id,
                session_id,
                str(work_cwd),
                model=self.default_model,
            )
            return session_id

    async def run_turn(
        self,
        thread_id: int,
        prompt: str,
        *,
        on_update: UpdateCallback | None = None,
    ) -> TurnResult:
        if thread_id in self._busy:
            raise RuntimeError("This thread already has a turn in progress. Use /stop.")

        async with self._global_sem:
            self._busy.add(thread_id)
            try:
                session_id = await self.ensure_session(thread_id)
                return await self.broker.prompt_turn(
                    session_id, prompt, on_update=on_update
                )
            finally:
                self._busy.discard(thread_id)

    async def switch_model(
        self,
        thread_id: int,
        model_id: str,
        *,
        effort: str | None = None,
    ) -> str:
        """Switch this thread's live ACP session to ``model_id``.

        Optional ``effort`` is applied in the same ``session/set_model`` RPC
        (CLI-equivalent of ``/model <id> <effort>``). Persists model (and
        effort when set) on the thread store.
        """
        session_id = await self.ensure_session(thread_id)
        resolved = await self.broker.set_model(
            session_id, model_id, effort=effort
        )
        record = await self.store.get(thread_id)
        cwd = record.cwd if record else str(self.default_cwd)
        await self.store.save(
            thread_id, session_id, cwd, model=resolved, effort=effort
        )
        return resolved

    async def set_effort(self, thread_id: int, effort: str) -> tuple[str, str]:
        """Set reasoning effort on the current model for this thread.

        Re-issues ``session/set_model`` with the stored (or default) model id
        plus ``reasoningEffort`` — same wire path as TUI ``/effort``.
        Returns ``(model_id, effort)``.
        """
        session_id = await self.ensure_session(thread_id)
        record = await self.store.get(thread_id)
        model_id = (
            (record.model if record else None)
            or self.default_model
            or "grok-4.5"
        )
        resolved = await self.broker.set_model(
            session_id, model_id, effort=effort
        )
        cwd = record.cwd if record else str(self.default_cwd)
        await self.store.save(
            thread_id, session_id, cwd, model=resolved, effort=effort
        )
        return resolved, effort

    async def cancel(self, thread_id: int) -> bool:
        record = await self.store.get(thread_id)
        if record is None:
            return False
        await self.broker.cancel(record.session_id)
        return True

    async def new_session(self, thread_id: int, *, cwd: Path | None = None) -> str:
        """Close current ACP session (if any) and start fresh."""
        await self.broker.start()
        record = await self.store.get(thread_id)
        work_cwd = Path(record.cwd) if record else (cwd or self.default_cwd)
        work_cwd = work_cwd.expanduser().resolve()

        if record is not None:
            try:
                await self.broker.cancel(record.session_id)
            except AcpError:
                pass
            await self.broker.session_close(record.session_id)

        session_id = await self.broker.session_new(
            work_cwd, meta=self._new_session_meta()
        )
        await self.store.save(
            thread_id,
            session_id,
            str(work_cwd),
            model=self.default_model,
        )
        return session_id

    async def status(self, thread_id: int) -> dict[str, object]:
        record = await self.store.get(thread_id)
        return {
            "thread_id": thread_id,
            "session_id": record.session_id if record else None,
            "cwd": record.cwd if record else str(self.default_cwd),
            "model": (record.model if record else None) or self.default_model,
            "effort": record.effort if record else None,
            "busy": thread_id in self._busy,
            "agent_running": self.broker.is_running,
        }
