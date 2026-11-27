"""Console log + live updates pushed to the UI (Server-Sent Events)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any

log = logging.getLogger("studio")


class EventBus:
    def __init__(self, keep: int = 300) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._history: deque[str] = deque(maxlen=keep)

    def subscribe(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=2000)
        for item in self._history:
            queue.put_nowait(item)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[str]) -> None:
        self._subscribers.discard(queue)

    def emit(self, kind: str, data: dict[str, Any], *, keep: bool = False) -> None:
        payload = json.dumps({"type": kind, **data}, ensure_ascii=False)
        if keep:
            self._history.append(payload)
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                self._subscribers.discard(queue)

    def log(self, tag: str, message: str, percent: float | None = None) -> None:
        """A console line: tag like QUÉT / TTS / RENDER / DONE / LỖI / BATCH."""
        log.info("[%s] %s", tag, message)
        self.emit(
            "log",
            {
                "time": time.strftime("%H:%M:%S"),
                "tag": tag,
                "message": message,
                "percent": None if percent is None else round(percent),
            },
            keep=True,
        )

    def status(self, message: str, percent: float | None = None, busy: bool = True) -> None:
        """The status bar under the box list."""
        self.emit(
            "status",
            {"message": message, "percent": None if percent is None else round(percent),
             "busy": busy},
        )

    def clear(self) -> None:
        self._history.clear()


bus = EventBus()
