"""In-process async condition broker and lifecycle tracker for live SSE streams."""

import asyncio
from collections import defaultdict
from collections.abc import Coroutine
from typing import Any
from uuid import UUID


class RunStreamBroker:
    """Coordinates live SSE wakeups and ensures clean background task shutdown."""

    def __init__(self) -> None:
        self._conditions: dict[UUID, asyncio.Condition] = defaultdict(asyncio.Condition)
        self._tasks: set[asyncio.Task[None]] = set()
        self.outbox_lock = asyncio.Lock()

    def spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Launch a tracked background task cleaned up automatically on completion."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def notify(self, run_id: UUID) -> None:
        """Wake all SSE subscribers awaiting updates for run_id."""
        cond = self._conditions[run_id]
        async with cond:
            cond.notify_all()

    async def wait_for_update(self, run_id: UUID, *, wait_seconds: float = 15.0) -> bool:
        """Wait for a new event notification on run_id or return False on timeout."""
        cond = self._conditions[run_id]
        async with cond:
            try:
                async with asyncio.timeout(wait_seconds):
                    await cond.wait()
                return True
            except TimeoutError:
                return False

    def cleanup_run(self, run_id: UUID) -> None:
        """Remove condition entry once no longer needed."""
        self._conditions.pop(run_id, None)

    async def shutdown(self) -> None:
        """Cancel and await any remaining in-flight background chat tasks."""
        if not self._tasks:
            return
        pending = list(self._tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        self._conditions.clear()
