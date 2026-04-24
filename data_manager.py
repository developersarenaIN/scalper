"""Maintains a rolling 50-bar OHLCV DataFrame updated live via WebSocket events."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional

import pandas as pd

import config


@dataclass
class BookTicker:
    bid: float = 0.0
    ask: float = 0.0

    @property
    def spread_pct(self) -> float:
        if self.bid == 0:
            return 999.0
        return (self.ask - self.bid) / self.bid * 100.0


class DataManager:
    """Stores rolling candle data and live book ticker / current bar state."""

    def __init__(self) -> None:
        self._buf: deque = deque(maxlen=config.CANDLE_BUFFER_SIZE)
        self.book: BookTicker = BookTicker()
        self._last_closed_time: int = 0
        self._current_bar: Optional[dict] = None  # in-progress (unclosed) bar

    # ── Candle handling ───────────────────────────────────────────────────────

    def on_kline(self, msg: dict) -> bool:
        """
        Process a kline WebSocket message.
        Returns True when a new bar has just closed (triggers signal computation).
        """
        k = msg.get("k", {})
        bar = {
            "open_time": int(k.get("t", 0)),
            "open":      float(k.get("o", 0)),
            "high":      float(k.get("h", 0)),
            "low":       float(k.get("l", 0)),
            "close":     float(k.get("c", 0)),
            "volume":    float(k.get("v", 0)),
        }
        is_closed = bool(k.get("x", False))
        self._current_bar = bar

        if is_closed and bar["open_time"] != self._last_closed_time:
            self._last_closed_time = bar["open_time"]
            self._buf.append(bar)
            return True
        return False

    def on_book_ticker(self, msg: dict) -> None:
        """Update best bid/ask from bookTicker stream message."""
        self.book.bid = float(msg.get("b", self.book.bid) or self.book.bid)
        self.book.ask = float(msg.get("a", self.book.ask) or self.book.ask)

    # ── Data accessors ────────────────────────────────────────────────────────

    def get_dataframe(self) -> pd.DataFrame:
        """Return a DataFrame copy of the rolling candle buffer."""
        if not self._buf:
            return pd.DataFrame()
        return pd.DataFrame(list(self._buf))

    @property
    def current_price(self) -> float:
        """Best ask price; falls back to last closed-bar close if book is empty."""
        if self.book.ask > 0:
            return self.book.ask
        if self._current_bar:
            return self._current_bar["close"]
        return 0.0

    @property
    def ready(self) -> bool:
        """True once we have enough bars to compute all indicators reliably."""
        return len(self._buf) >= config.EMA_SLOW + 5

    @property
    def bar_count(self) -> int:
        return len(self._buf)
