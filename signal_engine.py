"""
Computes EMA, RSI, volume ratio and evaluates the 8-condition buy signal.
Uses pure pandas — no external TA library required.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

import config
from data_manager import DataManager


@dataclass
class SignalState:
    ema_fast: float  = 0.0
    ema_slow: float  = 0.0
    rsi: float       = 50.0
    vol_ratio: float = 0.0
    ema_trend: str   = "—"
    buy_signal: bool = False

    # Individual condition flags (useful for debugging / dry-run logging)
    cond_price_dip:      bool = False
    cond_ema_up:         bool = False
    cond_rsi_oversold:   bool = False
    cond_vol_spike:      bool = False
    cond_bullish_candle: bool = False
    cond_tight_spread:   bool = False


def _ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average via pandas ewm (same formula as most platforms)."""
    return series.ewm(span=period, adjust=False).mean()


def _rsi(series: pd.Series, period: int) -> pd.Series:
    """Wilder-smoothed RSI (standard Binance / TradingView formula)."""
    delta = series.diff()
    gain  = delta.clip(lower=0)
    loss  = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    return 100 - (100 / (1 + rs))


def compute(dm: DataManager) -> SignalState:
    """Compute all indicators and return a populated SignalState."""
    state = SignalState()
    df = dm.get_dataframe()

    if len(df) < config.EMA_SLOW + 5:
        return state

    close  = df["close"].astype(float)
    volume = df["volume"].astype(float)

    # ── EMA ───────────────────────────────────────────────────────────────────
    ema_f_series = _ema(close, config.EMA_FAST)
    ema_s_series = _ema(close, config.EMA_SLOW)

    state.ema_fast = round(float(ema_f_series.iloc[-1]), 6)
    state.ema_slow = round(float(ema_s_series.iloc[-1]), 6)
    state.ema_trend = "UP" if state.ema_fast > state.ema_slow else "DN"

    # ── RSI ───────────────────────────────────────────────────────────────────
    rsi_series = _rsi(close, config.RSI_PERIOD)
    val = rsi_series.iloc[-1]
    if val == val:  # NaN guard
        state.rsi = round(float(val), 2)

    # ── Volume ratio ──────────────────────────────────────────────────────────
    lookback = min(config.VOLUME_LOOKBACK, len(volume) - 1)
    if lookback > 0:
        avg_vol  = float(volume.iloc[-lookback - 1 : -1].mean())
        last_vol = float(volume.iloc[-1])
        state.vol_ratio = round(last_vol / avg_vol, 2) if avg_vol > 0 else 0.0

    # ── Per-candle conditions ─────────────────────────────────────────────────
    if len(df) >= 2:
        prev_close = float(df["close"].iloc[-2])
        last_close = float(df["close"].iloc[-1])
        last_open  = float(df["open"].iloc[-1])

        # 1. Price dip: last close >= 0.15% below previous close
        if prev_close > 0:
            drop_pct = (prev_close - last_close) / prev_close * 100
            state.cond_price_dip = drop_pct >= 0.15

        # 2. EMA(9) above EMA(21) — micro uptrend
        state.cond_ema_up = state.ema_fast > state.ema_slow

        # 3. RSI dipped to/below BUY level — temporarily oversold
        state.cond_rsi_oversold = state.rsi <= config.RSI_BUY_LEVEL

        # 4. Volume spike — real move with buyers
        state.cond_vol_spike = state.vol_ratio >= config.VOLUME_SPIKE_MULT

        # 5. Bullish candle — reversal already starting
        state.cond_bullish_candle = last_close > last_open

        # 6. Tight spread — market is liquid
        state.cond_tight_spread = dm.book.spread_pct < config.SPREAD_MAX_PCT

        state.buy_signal = all([
            state.cond_price_dip,
            state.cond_ema_up,
            state.cond_rsi_oversold,
            state.cond_vol_spike,
            state.cond_bullish_candle,
            state.cond_tight_spread,
        ])

    return state


def check_ema_cross_down(dm: DataManager) -> bool:
    """True if EMA(fast) has just crossed BELOW EMA(slow) on the last bar close."""
    df = dm.get_dataframe()
    if len(df) < config.EMA_SLOW + 5:
        return False

    close    = df["close"].astype(float)
    ema_f    = _ema(close, config.EMA_FAST)
    ema_s    = _ema(close, config.EMA_SLOW)

    if len(ema_f) < 2:
        return False

    prev_above = float(ema_f.iloc[-2]) > float(ema_s.iloc[-2])
    now_below  = float(ema_f.iloc[-1]) <= float(ema_s.iloc[-1])
    return prev_above and now_below
