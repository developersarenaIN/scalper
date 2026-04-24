"""
Main async event loop.
Connects four WebSocket streams, drives signal→order→log pipeline.
Entry point: asyncio.run(main())
"""
from __future__ import annotations

import asyncio
import signal
import sys
import time

from binance import AsyncClient, BinanceSocketManager
from loguru import logger

import config
import gui_bridge
from data_manager import DataManager
from exchange import best_pair_scanner
from logger import setup_logger, print_status, print_session_summary
from order_manager import OrderManager
from risk_guard import RiskGuard
from signal_engine import compute as compute_signal, check_ema_cross_down

# ── Shared bot state ──────────────────────────────────────────────────────────
_dm: DataManager  = DataManager()
_rg: RiskGuard    = RiskGuard()
_om: OrderManager = None          # type: ignore[assignment]  — set in main()
_running: bool    = True
_start_time: float = 0.0
_bot_loop: asyncio.AbstractEventLoop | None = None
_active_tasks: list[asyncio.Task] = []


def stop_from_gui() -> None:
    """Called from the GUI thread to gracefully stop the bot."""
    global _running
    _running = False
    if _bot_loop and _bot_loop.is_running():
        for t in _active_tasks:
            _bot_loop.call_soon_threadsafe(t.cancel)


# ── WebSocket stream tasks ────────────────────────────────────────────────────

async def _kline_task(bm: BinanceSocketManager) -> None:
    """1-minute candle stream — triggers signal computation and trade entry."""
    global _running
    while _running:
        try:
            async with bm.kline_socket(
                config.SYMBOL, interval=config.CANDLE_INTERVAL
            ) as stream:
                while _running:
                    msg = await stream.recv()
                    candle_closed = _dm.on_kline(msg)

                    if candle_closed and _dm.ready:
                        state        = compute_signal(_dm)
                        ema_cross_dn = check_ema_cross_down(_dm)

                        # Check exits on every closed candle
                        await _om.check_exits(
                            _dm.current_price, ema_cross_dn, state.rsi
                        )

                        # Entry: only when all 8 conditions met
                        if state.buy_signal and not _rg.is_halted:
                            await _om.open_trade(_dm.current_price)

                        print_status(
                            config.SYMBOL,
                            _dm.current_price,
                            state.ema_trend,
                            state.rsi,
                            state.vol_ratio,
                            _rg.open_count,
                            config.MAX_OPEN_TRADES,
                            _rg.daily_pnl,
                        )

                        # Push full tick state to GUI
                        gui_bridge.push("tick",
                            price=_dm.current_price,
                            spread_pct=_dm.book.spread_pct,
                            ema_fast=state.ema_fast,
                            ema_slow=state.ema_slow,
                            ema_trend=state.ema_trend,
                            rsi=state.rsi,
                            vol_ratio=state.vol_ratio,
                            open_trades=_rg.open_count,
                            max_open_trades=config.MAX_OPEN_TRADES,
                            daily_pnl=_rg.daily_pnl,
                            cond_price_dip=state.cond_price_dip,
                            cond_ema_up=state.cond_ema_up,
                            cond_rsi_oversold=state.cond_rsi_oversold,
                            cond_vol_spike=state.cond_vol_spike,
                            cond_bullish_candle=state.cond_bullish_candle,
                            cond_tight_spread=state.cond_tight_spread,
                            buy_signal=state.buy_signal,
                        )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning(f"Kline stream disconnected: {exc}. Reconnecting in 5s…")
            await asyncio.sleep(5)


async def _book_ticker_task(bm: BinanceSocketManager) -> None:
    """Best bid/ask stream — fast tick for spread checks and DRY RUN TP/SL simulation."""
    global _running
    while _running:
        try:
            async with bm.symbol_book_ticker_socket(config.SYMBOL) as stream:
                while _running:
                    msg = await stream.recv()
                    _dm.on_book_ticker(msg)
                    gui_bridge.push("price",
                        price=_dm.current_price,
                        spread_pct=_dm.book.spread_pct,
                    )

                    # Tick-level exit simulation (DRY RUN TP/SL and time exits)
                    if _dm.ready and _rg.open_count > 0:
                        state = compute_signal(_dm)
                        await _om.check_exits(
                            _dm.current_price,
                            False,        # EMA cross only on closed candles
                            state.rsi,
                        )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning(f"BookTicker stream disconnected: {exc}. Reconnecting in 5s…")
            await asyncio.sleep(5)


async def _user_stream_task(bm: BinanceSocketManager) -> None:
    """
    User data stream — receives real-time OCO fill confirmations.
    Skipped entirely in DRY RUN mode.
    """
    global _running
    if config.DRY_RUN:
        return

    while _running:
        try:
            async with bm.user_socket() as stream:
                while _running:
                    msg = await stream.recv()
                    etype = msg.get("e")

                    if etype == "executionReport":
                        status     = msg.get("X")      # order status
                        order_id   = int(msg.get("i", 0))
                        fill_price = float(msg.get("L", 0) or 0)

                        if status == "FILLED" and fill_price > 0:
                            _om.on_oco_filled(order_id, fill_price)

                    elif etype == "listStatus":
                        # OCO list fully settled (both legs resolved)
                        pass

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning(f"UserStream disconnected: {exc}. Reconnecting in 5s…")
            await asyncio.sleep(5)


# ── Session shutdown ──────────────────────────────────────────────────────────

async def _graceful_shutdown(tasks: list[asyncio.Task]) -> None:
    """Close all open positions and cancel stream tasks."""
    global _running
    _running = False
    logger.info("Shutdown initiated — closing all open trades…")

    for trade in list(_om.open_trades):
        await _om.close_trade(trade.trade_id, _dm.current_price, "session_end")

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    global _om, _start_time, _running, _bot_loop, _active_tasks

    setup_logger()
    # Redirect loguru INFO+ to GUI bridge so the log panel stays in sync
    logger.add(
        lambda msg: gui_bridge.push("log",
            level=msg.record["level"].name,
            text=msg.record["message"],
        ),
        level="INFO", format="{message}", colorize=False,
    )

    _bot_loop = asyncio.get_running_loop()
    _start_time = time.time()

    mode_label = "[DRY RUN]" if config.DRY_RUN else "[LIVE]"
    logger.info(f"Binance Scalper Bot {mode_label} | Symbol: {config.SYMBOL}")

    if not config.DRY_RUN and (not config.API_KEY or not config.API_SECRET):
        logger.error(
            "API_KEY or API_SECRET missing. "
            "Set them in .env or switch to DRY_RUN=True in config.py."
        )
        return

    # Create async Binance client
    # In DRY_RUN we still need market data; dummy keys work for public streams
    api_key    = config.API_KEY    or ("dryrun_key"    if config.DRY_RUN else "")
    api_secret = config.API_SECRET or ("dryrun_secret" if config.DRY_RUN else "")

    client = await AsyncClient.create(api_key, api_secret)
    bm     = BinanceSocketManager(client)
    _om    = OrderManager(client, _rg)

    # ── Pair scanner ──────────────────────────────────────────────────────────
    logger.info("Scanning best scalping pairs…")
    try:
        top_pairs = await best_pair_scanner()
        if top_pairs:
            logger.info("Top 5 scalping pairs:")
            for p in top_pairs:
                logger.info(
                    f"  {p['symbol']:12s} score={p['score']:>12,.0f} | "
                    f"vol={p['volume_usdt']:>14,.0f} USDT | "
                    f"Δ{p['price_change_pct']:.1f}% | "
                    f"spread={p['spread_pct']:.4f}%"
                )
    except Exception as exc:
        logger.warning(f"Pair scanner failed (non-fatal): {exc}")

    logger.info(f"Starting streams for {config.SYMBOL}…")

    # ── Launch stream tasks ───────────────────────────────────────────────────
    tasks = [
        asyncio.create_task(_kline_task(bm),       name="kline"),
        asyncio.create_task(_book_ticker_task(bm), name="book_ticker"),
        asyncio.create_task(_user_stream_task(bm), name="user_stream"),
    ]
    _active_tasks[:] = tasks

    # Register SIGINT/SIGTERM (best-effort; Windows has limited signal support)
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(
                sig, lambda: asyncio.create_task(_graceful_shutdown(tasks))
            )
        except (NotImplementedError, ValueError):
            pass  # Windows: SIGTERM not supported via add_signal_handler

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        if _running:
            await _graceful_shutdown(tasks)
        await client.close_connection()

        stats = _om.session_stats
        stats["runtime_secs"] = time.time() - _start_time
        print_session_summary(stats)
        gui_bridge.push("status", running=False)
        gui_bridge.push("session", **stats)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
