"""
Risk enforcement: MAX_BUDGET, MAX_OPEN_TRADES, DAILY_LOSS_LIMIT.
All checks are in one place and cannot be bypassed by other modules.
"""
from __future__ import annotations

from datetime import date

from loguru import logger

import config


class RiskGuard:
    """Stateful risk controller — one instance shared across the bot."""

    def __init__(self) -> None:
        self._deployed_usdt: float = 0.0      # USDT currently in open positions
        self._daily_pnl: float     = 0.0      # cumulative net P&L for today (USDT)
        self._trade_day: date      = date.today()
        self._open_count: int      = 0
        self._halted: bool         = False
        self._current_trade_size: float = config.TRADE_SIZE_USDT

    # ── State updates (called by OrderManager) ────────────────────────────────

    def on_trade_opened(self, usdt_used: float) -> None:
        self._deployed_usdt = round(self._deployed_usdt + usdt_used, 6)
        self._open_count   += 1

    def on_trade_closed(self, usdt_deployed: float, net_pnl: float) -> None:
        """
        usdt_deployed: the USDT that was locked in this trade (entry_price × quantity).
        net_pnl:       realised net P&L after fees.
        """
        self._deployed_usdt = max(0.0, round(self._deployed_usdt - usdt_deployed, 6))
        self._open_count    = max(0, self._open_count - 1)
        self._check_day_rollover()
        self._daily_pnl = round(self._daily_pnl + net_pnl, 6)
        self._update_trade_size()
        self._check_daily_loss()

    # ── Pre-trade check ───────────────────────────────────────────────────────

    def can_open_trade(self, trade_size_usdt: float) -> tuple[bool, str]:
        """
        Returns (allowed, reason_string).
        Call this before every order attempt.
        """
        if self._halted:
            return False, "trading_halted_daily_loss"

        if self._open_count >= config.MAX_OPEN_TRADES:
            return False, f"max_open_trades_reached ({config.MAX_OPEN_TRADES})"

        if self._deployed_usdt + trade_size_usdt > config.MAX_BUDGET_USDT:
            return False, (
                f"budget_cap: deployed={self._deployed_usdt:.2f} "
                f"+ new={trade_size_usdt:.2f} > MAX={config.MAX_BUDGET_USDT:.2f}"
            )

        return True, ""

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _check_daily_loss(self) -> None:
        loss_limit_usdt = config.MAX_BUDGET_USDT * config.DAILY_LOSS_LIMIT / 100
        if self._daily_pnl < -loss_limit_usdt:
            self._halted = True
            logger.warning(
                f"⛔ DAILY LOSS LIMIT HIT: P&L={self._daily_pnl:.4f} USDT "
                f"(limit=−{loss_limit_usdt:.4f}). All trading halted until tomorrow."
            )

    def _check_day_rollover(self) -> None:
        today = date.today()
        if today != self._trade_day:
            self._trade_day = today
            self._daily_pnl = 0.0
            self._halted    = False
            logger.info("New trading day — daily P&L reset, trading resumed.")

    def _update_trade_size(self) -> None:
        """
        Compound profits: slightly increase per-trade USDT when we're ahead.
        Never exceeds MAX_BUDGET_USDT / MAX_OPEN_TRADES.
        Reverts to base size on losses.
        """
        cap = config.MAX_BUDGET_USDT / config.MAX_OPEN_TRADES
        if self._daily_pnl > 0:
            growth = 1 + self._daily_pnl / config.MAX_BUDGET_USDT
            self._current_trade_size = round(
                min(config.TRADE_SIZE_USDT * growth, cap), 6
            )
        else:
            self._current_trade_size = config.TRADE_SIZE_USDT

    # ── Read-only properties ──────────────────────────────────────────────────

    @property
    def deployed_usdt(self) -> float:
        return self._deployed_usdt

    @property
    def daily_pnl(self) -> float:
        return self._daily_pnl

    @property
    def open_count(self) -> int:
        return self._open_count

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def current_trade_size(self) -> float:
        return self._current_trade_size
