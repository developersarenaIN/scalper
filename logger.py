"""Loguru setup, live status printer, trade CSV writer, and session summary."""
from __future__ import annotations

import csv
import os
import sys
from datetime import datetime

from loguru import logger

TRADES_CSV = "trades.csv"
_CSV_HEADERS = [
    "timestamp", "pair", "action", "quantity", "entry_price", "exit_price",
    "gross_pnl", "fee_usdt", "net_pnl", "reason", "hold_duration_seconds",
]


def setup_logger() -> None:
    logger.remove()
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:HH:mm:ss}</green> | <level>{level:<8}</level> | {message}",
        colorize=True,
    )
    logger.add("scalper.log", level="DEBUG", rotation="10 MB", retention="7 days")
    _init_csv()


def _init_csv() -> None:
    if not os.path.exists(TRADES_CSV):
        with open(TRADES_CSV, "w", newline="") as fh:
            csv.DictWriter(fh, fieldnames=_CSV_HEADERS).writeheader()


def log_trade(row: dict) -> None:
    """Append a completed trade record to trades.csv."""
    with open(TRADES_CSV, "a", newline="") as fh:
        csv.DictWriter(fh, fieldnames=_CSV_HEADERS).writerow(
            {k: row.get(k, "") for k in _CSV_HEADERS}
        )


def print_status(
    symbol: str,
    price: float,
    ema_trend: str,
    rsi: float,
    vol_ratio: float,
    open_trades: int,
    max_trades: int,
    pnl: float,
) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = (
        f"\r[{ts}] {symbol} {price:.5f} | EMA {ema_trend} | "
        f"RSI {rsi:.1f} | Vol {vol_ratio:.1f}x | "
        f"Trades {open_trades}/{max_trades} | P&L: ${pnl:+.4f}   "
    )
    print(line, end="", flush=True)


def print_buy(
    symbol: str,
    qty: float,
    price: float,
    tp: float,
    sl: float,
    dry_run: bool = False,
) -> None:
    prefix = "[DRY RUN] " if dry_run else ""
    ts = datetime.now().strftime("%H:%M:%S")
    print(
        f"\n{prefix}>> BUY  {symbol} | {qty:.2f} units @ {price:.5f} "
        f"| TP: {tp:.5f} | SL: {sl:.5f} | {ts}"
    )


def print_sell(
    symbol: str,
    qty: float,
    entry: float,
    exit_p: float,
    net_pnl: float,
    reason: str,
    hold_secs: float,
    dry_run: bool = False,
) -> None:
    prefix = "[DRY RUN] " if dry_run else ""
    mins, secs = divmod(int(hold_secs), 60)
    print(
        f"\n{prefix}>> SELL {symbol} | {qty:.2f} units | "
        f"{entry:.5f} -> {exit_p:.5f} | ${net_pnl:+.4f} | "
        f"reason: {reason} | held: {mins}m{secs:02d}s"
    )


def print_session_summary(stats: dict) -> None:
    wins  = stats.get("wins", 0)
    total = stats.get("total", 0)
    win_rate = (wins / total * 100) if total > 0 else 0.0
    runtime_secs = stats.get("runtime_secs", 0)
    hours, rem = divmod(int(runtime_secs), 3600)
    mins = rem // 60
    print("\n")
    print("=" * 44)
    print("SESSION SUMMARY")
    print("=" * 44)
    print(f"Total trades   : {total}")
    print(f"Winning trades : {wins}")
    print(f"Win rate       : {win_rate:.1f}%")
    print(f"Total P&L      : ${stats.get('total_pnl', 0.0):+.4f}")
    print(f"Best trade     : ${stats.get('best_trade', 0.0):+.4f}")
    print(f"Worst trade    : ${stats.get('worst_trade', 0.0):+.4f}")
    print(f"Total runtime  : {hours}h {mins}m")
    print("=" * 44)
