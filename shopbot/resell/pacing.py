"""Conservative request pacing for Telegram account-maintenance workflows.

This is deliberately a reliability guard, not an attempt to bypass Telegram
limits. It spaces out state-changing requests and lets FloodWait errors reach
the caller unchanged.
"""

from __future__ import annotations

import asyncio
import random
import time


DEFAULT_ACTION_INTERVAL_SECONDS = 0.35
DEFAULT_ACTION_JITTER_SECONDS = 0.20


class TelegramActionPacer:
    """Serialize sensitive API actions with a small human-like interval."""

    def __init__(
        self,
        minimum_interval_seconds: float = DEFAULT_ACTION_INTERVAL_SECONDS,
        jitter_seconds: float = DEFAULT_ACTION_JITTER_SECONDS,
    ) -> None:
        self.minimum_interval_seconds = max(0.0, float(minimum_interval_seconds))
        self.jitter_seconds = max(0.0, float(jitter_seconds))
        self._last_action_at = 0.0
        self._lock = asyncio.Lock()

    async def wait_turn(self, action: str) -> None:
        """Wait until a conservative slot is available for ``action``.

        ``action`` is retained only to make call sites self-documenting.
        """
        del action
        async with self._lock:
            interval = self.minimum_interval_seconds
            if self.jitter_seconds:
                interval += random.uniform(0.0, self.jitter_seconds)
            remaining = interval - (time.monotonic() - self._last_action_at)
            if remaining > 0:
                await asyncio.sleep(remaining)
            self._last_action_at = time.monotonic()

    async def pause(self, label: str = "pause", minimum: float | None = None, jitter: float | None = None) -> None:
        """Add a small explicit pause before non-serialized read/verify steps."""
        del label
        base = self.minimum_interval_seconds if minimum is None else max(0.0, float(minimum))
        extra = self.jitter_seconds if jitter is None else max(0.0, float(jitter))
        delay = base + (random.uniform(0.0, extra) if extra else 0.0)
        if delay > 0:
            await asyncio.sleep(delay)
