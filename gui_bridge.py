"""
Thread-safe event bridge between the async bot (background thread)
and the tkinter GUI (main thread).

Bot  →  push(event_type, **data)
GUI  ←  get_events()  (polled every 300 ms via root.after)
"""
from __future__ import annotations

import queue
from typing import Any

_q: queue.Queue = queue.Queue(maxsize=1000)


def push(event_type: str, **data: Any) -> None:
    """Push an event from any thread. Silently drops if queue is full."""
    try:
        _q.put_nowait({"type": event_type, **data})
    except queue.Full:
        pass


def get_events(max_items: int = 100) -> list[dict]:
    """Drain up to max_items events (called only from the GUI/main thread)."""
    events: list[dict] = []
    for _ in range(max_items):
        try:
            events.append(_q.get_nowait())
        except queue.Empty:
            break
    return events


def clear() -> None:
    """Flush all pending events — call before starting a new bot session."""
    while not _q.empty():
        try:
            _q.get_nowait()
        except queue.Empty:
            break
