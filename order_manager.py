"""
Order lifecycle management.
Opens trades (limit buy → OCO), closes trades (market sell or simulated),
tracks session statistics, and handles DRY RUN simulation.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from binance import AsyncClient
from loguru import logger

import config
import exchange
import gui_bridge
from logger import log_trade, print_buy, print_sell
from risk_guard import RiskGuard


@dataclass
class OpenTrade:
    trade_id:       str
    symbol:         str
    quantity:       float
    entry_price:    float
    entry_time:     datetime
    tp_price:       float = 0.0
    sl_price:       float = 0.0
    entry_order_id: Optional[int] = None
    oco_list_id:    Optional[int] = None
    oco_tp_id:      Optional[int] = None
    oco_sl_id:      Optional[int] = None
    status:         str = "open"   # open | closing | closed
    exit_price:     float = 0.0
    net_pnl:        float = 0.0


class OrderManager:
    """Manages the full lifecycle of every trade in the session."""

    def __init__(self, client: Optional[AsyncClient], risk_guard: RiskGuard) -> None:
        self._client = client
        self._risk   = risk_guard
        self._trades: dict[str, OpenTrade] = {}
        self._stats: dict = {
            "total":       0,
            "wins":        0,
            "total_pnl":   0.0,
            "best_trade":  0.0,
            "worst_trade": 0.0,
        }

    # ── Trade entry ───────────────────────────────────────────────────────────

    async def open_trade(self, ask_price: float) -> Optional[str]:
        """
        Attempt to open a new position.
        Returns trade_id on success, None if blocked or order failed.
        """
        trade_size = self._risk.current_trade_size
        allowed, reason = self._risk.can_open_trade(trade_size)
        if not allowed:
            logger.debug(f"Trade blocked: {reason}")
            return None

        if config.DRY_RUN:
            return self._open_dry_run(ask_price, trade_size)
        return await self._open_live(ask_price, trade_size)

    def _open_dry_run(self, ask_price: float, trade_size: float) -> str:
        """Simulate an immediate fill at the current ask price."""
        qty      = round(trade_size / ask_price, 8)
        tp_price = round(ask_price * (1 + config.TAKE_PROFIT_PCT / 100), 8)
        sl_price = round(ask_price * (1 - config.STOP_LOSS_PCT  / 100), 8)

        trade = OpenTrade(
            trade_id    = str(uuid.uuid4())[:8],
            symbol      = config.SYMBOL,
            quantity    = qty,
            entry_price = ask_price,
            entry_time  = datetime.now(),
            tp_price    = tp_price,
            sl_price    = sl_price,
        )
        self._trades[trade.trade_id] = trade
        self._risk.on_trade_opened(trade_size)
        print_buy(config.SYMBOL, qty, ask_price, tp_price, sl_price, dry_run=True)
        gui_bridge.push("trade_opened",
            trade_id=trade.trade_id, symbol=trade.symbol,
            quantity=trade.quantity, entry_price=trade.entry_price,
            tp_price=trade.tp_price, sl_price=trade.sl_price,
            entry_time=trade.entry_time.isoformat(),
        )
        return trade.trade_id

    async def _open_live(self, ask_price: float, trade_size: float) -> Optional[str]:
        """Place a real limit buy on the SPOT account and wait for fill."""
        try:
            qty = await exchange.validate_qty(
                self._client, config.SYMBOL, trade_size, ask_price
            )
        except ValueError as exc:
            logger.error(f"Lot-size validation failed: {exc}")
            return None

        order = await exchange.place_limit_buy(
            self._client, config.SYMBOL, qty, ask_price
        )
        if order is None:
            return None

        order_id = int(order["orderId"])

        # Wait up to ORDER_FILL_TIMEOUT seconds for the limit buy to fill
        for _ in range(config.ORDER_FILL_TIMEOUT):
            await asyncio.sleep(1)
            status = await exchange.get_order_status(
                self._client, config.SYMBOL, order_id
            )
            if status == "FILLED":
                filled_qty   = float(order.get("executedQty", qty))
                quote_qty    = float(order.get("cummulativeQuoteQty", 0))
                filled_price = round(quote_qty / filled_qty, 8) if filled_qty > 0 else ask_price
                tp_price     = round(filled_price * (1 + config.TAKE_PROFIT_PCT / 100), 8)
                sl_price     = round(filled_price * (1 - config.STOP_LOSS_PCT  / 100), 8)

                trade = OpenTrade(
                    trade_id       = str(uuid.uuid4())[:8],
                    symbol         = config.SYMBOL,
                    quantity       = filled_qty,
                    entry_price    = filled_price,
                    entry_time     = datetime.now(),
                    entry_order_id = order_id,
                    tp_price       = tp_price,
                    sl_price       = sl_price,
                )

                # Immediately place OCO
                oco = await exchange.place_oco_sell(
                    self._client, config.SYMBOL, filled_qty, tp_price, sl_price
                )
                if oco:
                    trade.oco_list_id = int(oco.get("orderListId", 0))
                    orders = oco.get("orderReports", [])
                    for o in orders:
                        if o.get("type") == "LIMIT_MAKER":
                            trade.oco_tp_id = int(o["orderId"])
                        elif o.get("type") == "STOP_LOSS_LIMIT":
                            trade.oco_sl_id = int(o["orderId"])

                self._trades[trade.trade_id] = trade
                self._risk.on_trade_opened(filled_price * filled_qty)
                print_buy(
                    config.SYMBOL, filled_qty, filled_price, tp_price, sl_price,
                    dry_run=False,
                )
                gui_bridge.push("trade_opened",
                    trade_id=trade.trade_id, symbol=trade.symbol,
                    quantity=filled_qty, entry_price=filled_price,
                    tp_price=tp_price, sl_price=sl_price,
                    entry_time=trade.entry_time.isoformat(),
                )
                return trade.trade_id

            if status in ("CANCELED", "EXPIRED", "REJECTED"):
                logger.info(f"Buy order {order_id} ended with status {status} — skipping signal.")
                return None

        # Timeout: cancel the unfilled order
        logger.warning(
            f"Buy order {order_id} not filled within {config.ORDER_FILL_TIMEOUT}s — cancelling."
        )
        await exchange.cancel_order(self._client, config.SYMBOL, order_id)
        return None

    # ── Trade exit ────────────────────────────────────────────────────────────

    async def close_trade(
        self,
        trade_id: str,
        current_price: float,
        reason: str,
    ) -> None:
        """
        Force-close a trade at current_price.
        In DRY RUN: records close immediately.
        In LIVE mode: cancels OCO then places MARKET SELL.
        """
        trade = self._trades.get(trade_id)
        if trade is None or trade.status != "open":
            return

        trade.status = "closing"

        if config.DRY_RUN:
            await self._record_close(trade, current_price, reason)
            return

        # Cancel OCO before placing market sell
        if trade.oco_list_id:
            await exchange.cancel_oco(self._client, config.SYMBOL, trade.oco_list_id)

        sell_order = await exchange.place_market_sell(
            self._client, config.SYMBOL, trade.quantity
        )
        if sell_order is None:
            trade.status = "open"   # revert so we retry next tick
            return

        quote_qty  = float(sell_order.get("cummulativeQuoteQty", 0))
        filled_qty = float(sell_order.get("executedQty", trade.quantity))
        exit_price = round(quote_qty / filled_qty, 8) if filled_qty > 0 else current_price
        await self._record_close(trade, exit_price, reason)

    async def _record_close(
        self, trade: OpenTrade, exit_price: float, reason: str
    ) -> None:
        gross_pnl = round((exit_price - trade.entry_price) * trade.quantity, 6)
        fee_buy   = round(trade.quantity * trade.entry_price * config.FEE_RATE, 6)
        fee_sell  = round(trade.quantity * exit_price        * config.FEE_RATE, 6)
        fee_total = round(fee_buy + fee_sell, 6)
        net_pnl   = round(gross_pnl - fee_total, 6)
        hold_secs = (datetime.now() - trade.entry_time).total_seconds()

        trade.status     = "closed"
        trade.exit_price = exit_price
        trade.net_pnl    = net_pnl

        # Update risk guard (release deployed capital)
        self._risk.on_trade_closed(trade.entry_price * trade.quantity, net_pnl)

        # Update session stats
        self._stats["total"] += 1
        if net_pnl > 0:
            self._stats["wins"] += 1
        self._stats["total_pnl"] = round(self._stats["total_pnl"] + net_pnl, 6)
        self._stats["best_trade"]  = max(self._stats["best_trade"],  net_pnl)
        self._stats["worst_trade"] = min(self._stats["worst_trade"], net_pnl)

        print_sell(
            config.SYMBOL,
            trade.quantity,
            trade.entry_price,
            exit_price,
            net_pnl,
            reason,
            hold_secs,
            dry_run=config.DRY_RUN,
        )
        gui_bridge.push("trade_closed",
            trade_id=trade.trade_id,
            entry_price=trade.entry_price,
            exit_price=exit_price,
            net_pnl=net_pnl,
            gross_pnl=gross_pnl,
            fee_total=fee_total,
            reason=reason,
            hold_secs=hold_secs,
        )
        gui_bridge.push("session", **self._stats)

        log_trade({
            "timestamp":             datetime.now().isoformat(),
            "pair":                  trade.symbol,
            "action":                "SELL",
            "quantity":              round(trade.quantity, 8),
            "entry_price":           round(trade.entry_price, 6),
            "exit_price":            round(exit_price, 6),
            "gross_pnl":             gross_pnl,
            "fee_usdt":              fee_total,
            "net_pnl":               net_pnl,
            "reason":                reason,
            "hold_duration_seconds": int(hold_secs),
        })

    # ── Tick-level exit checks ────────────────────────────────────────────────

    async def check_exits(
        self,
        current_price: float,
        ema_crossed_down: bool,
        rsi: float,
    ) -> None:
        """
        Evaluate exit conditions for every open trade on each price tick.
        Called both on candle close and on each bookTicker update.
        """
        now = datetime.now()
        for trade_id, trade in list(self._trades.items()):
            if trade.status != "open":
                continue

            age_minutes = (now - trade.entry_time).total_seconds() / 60

            # DRY RUN: simulate TP and SL hits
            if config.DRY_RUN:
                if current_price >= trade.tp_price:
                    await self.close_trade(trade_id, trade.tp_price, "TP")
                    continue
                if current_price <= trade.sl_price:
                    await self.close_trade(trade_id, trade.sl_price, "SL")
                    continue

            # Time-based exit (applies in both modes)
            if age_minutes >= config.MAX_HOLD_MINUTES:
                reason = (
                    "time_exit_profit" if current_price > trade.entry_price
                    else "time_exit_loss"
                )
                await self.close_trade(trade_id, current_price, reason)
                continue

            # EMA death-cross — trend has reversed
            if ema_crossed_down:
                await self.close_trade(trade_id, current_price, "ema_reversal")
                continue

            # RSI overbought spike — take the profit now
            if rsi > config.RSI_SELL_LEVEL:
                await self.close_trade(trade_id, current_price, "rsi_overbought")
                continue

    def on_oco_filled(self, order_id: int, exit_price: float) -> None:
        """
        Called by the userDataStream handler when an OCO leg is reported filled.
        Determines TP vs SL from which order_id matched.
        """
        for trade_id, trade in self._trades.items():
            if trade.status != "open":
                continue
            if trade.oco_tp_id == order_id:
                asyncio.create_task(self._record_close(trade, exit_price, "TP"))
                break
            if trade.oco_sl_id == order_id:
                asyncio.create_task(self._record_close(trade, exit_price, "SL"))
                break

    # ── Properties ────────────────────────────────────────────────────────────

    @property
    def open_trades(self) -> list[OpenTrade]:
        return [t for t in self._trades.values() if t.status == "open"]

    @property
    def session_stats(self) -> dict:
        return dict(self._stats)
