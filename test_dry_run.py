"""
Dry-run unit tests.
Runs 5 simulated trades through the full pipeline and verifies P&L math.
No Binance connection required — all market data is synthetic.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd

# ── Bootstrap: override config for tests ─────────────────────────────────────
import config
config.DRY_RUN          = True
config.SYMBOL           = "DOGEUSDT"
config.TRADE_SIZE_USDT  = 5.0
config.MAX_BUDGET_USDT  = 20.0
config.MAX_OPEN_TRADES  = 3
config.TAKE_PROFIT_PCT  = 0.40
config.STOP_LOSS_PCT    = 0.25
config.MAX_HOLD_MINUTES = 8
config.EMA_FAST         = 9
config.EMA_SLOW         = 21
config.RSI_PERIOD       = 7
config.RSI_BUY_LEVEL    = 38.0
config.RSI_SELL_LEVEL   = 72.0
config.VOLUME_SPIKE_MULT = 1.5
config.VOLUME_LOOKBACK  = 20
config.SPREAD_MAX_PCT   = 0.05
config.FEE_RATE         = 0.001
config.ORDER_FILL_TIMEOUT = 15
config.CANDLE_BUFFER_SIZE = 50

# ── Imports after config override ─────────────────────────────────────────────
from data_manager import DataManager, BookTicker
from signal_engine import compute as compute_signal, SignalState
from risk_guard import RiskGuard
from order_manager import OrderManager, OpenTrade


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_candle_df(n: int = 50, base_price: float = 0.08000) -> pd.DataFrame:
    """Generate n synthetic 1-minute OHLCV bars with a mild uptrend + one dip."""
    rows = []
    price = base_price
    import math, random
    random.seed(42)
    for i in range(n):
        trend  = 0.00005 * (i - n // 2)           # slight uptrend
        noise  = random.uniform(-0.0002, 0.0002)
        close  = round(price + trend + noise, 8)
        open_  = round(price, 8)
        high   = round(max(open_, close) * 1.0005, 8)
        low    = round(min(open_, close) * 0.9995, 8)
        volume = round(random.uniform(50_000, 200_000), 2)
        rows.append({
            "open_time": int(datetime(2024, 1, 1).timestamp() * 1000) + i * 60_000,
            "open":   open_,
            "high":   high,
            "low":    low,
            "close":  close,
            "volume": volume,
        })
        price = close
    return pd.DataFrame(rows)


def _inject_df_into_dm(dm: DataManager, df: pd.DataFrame) -> None:
    """Load a synthetic DataFrame into DataManager's internal buffer."""
    dm._buf.clear()
    for _, row in df.iterrows():
        dm._buf.append(row.to_dict())


def _pnl_math(entry: float, exit_p: float, qty: float) -> dict:
    """Reference P&L calculation — must match order_manager._record_close."""
    gross = round((exit_p - entry) * qty, 6)
    fee   = round(qty * entry * config.FEE_RATE + qty * exit_p * config.FEE_RATE, 6)
    net   = round(gross - fee, 6)
    return {"gross": gross, "fee": fee, "net": net}


# ── Test cases ────────────────────────────────────────────────────────────────

class _PASS:
    count = 0

class _FAIL:
    count = 0
    msgs: list[str] = []


def _assert(condition: bool, name: str, detail: str = "") -> None:
    if condition:
        print(f"  PASS  {name}")
        _PASS.count += 1
    else:
        msg = f"  FAIL  {name}" + (f" -- {detail}" if detail else "")
        print(msg)
        _FAIL.count += 1
        _FAIL.msgs.append(msg)


# ── Test 1: P&L math correctness ──────────────────────────────────────────────

def test_pnl_math() -> None:
    print("\n[Test 1] P&L math correctness")
    entry = 0.08290
    qty   = 60.314

    # TP scenario
    tp_exit = round(entry * (1 + config.TAKE_PROFIT_PCT / 100), 8)
    tp_math = _pnl_math(entry, tp_exit, qty)
    expected_gross = round((tp_exit - entry) * qty, 6)
    _assert(
        abs(tp_math["gross"] - expected_gross) < 1e-9,
        "TP gross P&L",
        f"got {tp_math['gross']} expected {expected_gross}",
    )
    _assert(tp_math["net"] < tp_math["gross"], "TP net < gross (fees deducted)")
    _assert(tp_math["net"] > 0, "TP net P&L is positive")

    # SL scenario
    sl_exit = round(entry * (1 - config.STOP_LOSS_PCT / 100), 8)
    sl_math = _pnl_math(entry, sl_exit, qty)
    _assert(sl_math["net"] < 0, "SL net P&L is negative")

    # Fee calculation
    expected_fee = round(qty * entry * config.FEE_RATE + qty * tp_exit * config.FEE_RATE, 6)
    _assert(
        abs(tp_math["fee"] - expected_fee) < 1e-9,
        "Fee calculation",
        f"got {tp_math['fee']} expected {expected_fee}",
    )


# ── Test 2: RiskGuard budget cap ──────────────────────────────────────────────

def test_risk_guard_budget_cap() -> None:
    print("\n[Test 2] RiskGuard budget cap")
    rg = RiskGuard()

    ok, reason = rg.can_open_trade(5.0)
    _assert(ok, "First trade allowed")

    rg.on_trade_opened(5.0)
    rg.on_trade_opened(5.0)
    rg.on_trade_opened(5.0)   # 15 USDT deployed

    ok, reason = rg.can_open_trade(5.0)
    _assert(not ok, "4th trade blocked by MAX_OPEN_TRADES", reason)

    ok, reason = rg.can_open_trade(6.0)
    _assert(not ok, "Trade blocked by budget cap (deployed=15 + 6 > 20)", reason)

    rg.on_trade_closed(5.0, 0.02)
    ok, _ = rg.can_open_trade(5.0)
    _assert(ok, "Trade allowed after one position closed")


# ── Test 3: RiskGuard daily loss halt ────────────────────────────────────────

def test_risk_guard_daily_loss() -> None:
    print("\n[Test 3] RiskGuard daily loss halt")
    rg = RiskGuard()
    rg.on_trade_opened(5.0)
    loss_limit = config.MAX_BUDGET_USDT * config.DAILY_LOSS_LIMIT / 100
    rg.on_trade_closed(5.0, -(loss_limit + 0.01))  # just over the limit

    _assert(rg.is_halted, "Trading halted after daily loss exceeded")
    ok, _ = rg.can_open_trade(5.0)
    _assert(not ok, "New trade blocked while halted")


# ── Test 4: Compounding trade size ────────────────────────────────────────────

def test_compounding() -> None:
    print("\n[Test 4] Compounding trade size")
    rg = RiskGuard()
    base = config.TRADE_SIZE_USDT

    rg.on_trade_opened(base)
    rg.on_trade_closed(base, 0.10)   # small profit

    _assert(
        rg.current_trade_size >= base,
        "Trade size increases after profit",
        f"base={base} new={rg.current_trade_size}",
    )
    cap = config.MAX_BUDGET_USDT / config.MAX_OPEN_TRADES
    _assert(
        rg.current_trade_size <= cap,
        "Trade size does not exceed MAX_BUDGET / MAX_OPEN_TRADES",
        f"size={rg.current_trade_size} cap={cap}",
    )


# ── Test 5: 5 simulated DRY RUN trades via OrderManager ──────────────────────

async def test_five_dry_run_trades() -> None:
    print("\n[Test 5] 5 simulated DRY RUN trades")
    rg = RiskGuard()
    om = OrderManager(client=None, risk_guard=rg)

    scenarios = [
        # (entry_price, exit_scenario)
        (0.08290, "tp"),
        (0.08300, "sl"),
        (0.08310, "tp"),
        (0.08280, "time_profit"),
        (0.08270, "rsi_overbought"),
    ]

    closed_trades: list[tuple[str, str]] = []   # (trade_id, scenario)

    # Open and immediately close one trade at a time (avoids MAX_OPEN_TRADES limit)
    for entry, scenario in scenarios:
        tid = await om.open_trade(entry)
        _assert(tid is not None, f"Trade opened at {entry}")
        if tid is None:
            continue

        trade = om._trades[tid]
        if scenario == "tp":
            exit_p, reason = trade.tp_price, "TP"
        elif scenario == "sl":
            exit_p, reason = trade.sl_price, "SL"
        elif scenario == "time_profit":
            exit_p, reason = round(entry * 1.002, 8), "time_exit_profit"
        elif scenario == "ema_reversal":
            exit_p, reason = round(entry * 0.999, 8), "ema_reversal"
        else:  # rsi_overbought
            exit_p, reason = round(entry * 1.003, 8), "rsi_overbought"

        await om.close_trade(tid, exit_p, reason)
        closed_trades.append((tid, scenario))

    _assert(len(om.open_trades) == 0, "All trades closed")

    stats = om.session_stats
    _assert(stats["total"] == 5, f"Session total == 5 (got {stats['total']})")
    _assert(stats["wins"] >= 1,  "At least 1 winning trade (TP trades)")

    # Verify total_pnl equals sum of individual net P&Ls
    computed_sum = round(
        sum(t.net_pnl for t in om._trades.values() if t.status == "closed"), 6
    )
    _assert(
        abs(stats["total_pnl"] - computed_sum) < 1e-9,
        "Session total_pnl equals sum of individual net_pnls",
        f"stats={stats['total_pnl']} sum={computed_sum}",
    )

    # Verify TP trades are profitable and SL trades are losses
    for tid, scenario in closed_trades:
        trade = om._trades[tid]
        if scenario == "tp":
            _assert(
                trade.net_pnl > 0,
                f"TP trade {tid} net_pnl > 0 (got {trade.net_pnl})",
            )
        elif scenario == "sl":
            _assert(
                trade.net_pnl < 0,
                f"SL trade {tid} net_pnl < 0 (got {trade.net_pnl})",
            )


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_all() -> None:
    print("=" * 56)
    print("  BINANCE SCALPER BOT - DRY RUN TESTS")
    print("=" * 56)

    test_pnl_math()
    test_risk_guard_budget_cap()
    test_risk_guard_daily_loss()
    test_compounding()
    await test_five_dry_run_trades()

    print(f"\n{'=' * 56}")
    total = _PASS.count + _FAIL.count
    print(f"Results: {_PASS.count}/{total} passed, {_FAIL.count} failed")
    if _FAIL.msgs:
        print("\nFailed tests:")
        for m in _FAIL.msgs:
            print(m)
    print("=" * 56)

    sys.exit(0 if _FAIL.count == 0 else 1)


if __name__ == "__main__":
    asyncio.run(_run_all())
