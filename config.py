"""All bot configuration — edit this file to tune the bot. No hardcoded values in logic files."""
import os
from dotenv import load_dotenv

load_dotenv()

# ── Trading pair ──────────────────────────────────────────────────────────────
# DOGEUSDT is best for $10 budgets:
#   • 15–30 signals per day (vs 2–5 for BTC)
#   • Tight spreads (<0.01%), huge volume ($300M+ daily)
#   • Moves 2–5% daily = frequent 0.5% micro-swings
SYMBOL: str = "DOGEUSDT"

# ── Budget & sizing ───────────────────────────────────────────────────────────
MAX_BUDGET_USDT: float = 10.0      # hard cap — never risk more than this
TRADE_SIZE_USDT: float = 5.0       # $5 per trade → 1 trade at a time safely
MAX_OPEN_TRADES: int   = 1         # 1 position at a time protects $10 capital

# ── Exit thresholds (tuned to beat fees at realistic win rates) ───────────────
#
#   Fee per trade (both sides): $5 × 0.1% × 2 = $0.010
#
#   TP trade:  gross +$0.0275  minus fees $0.010  =  net +$0.0175  ✅
#   SL trade:  gross  -$0.010  minus fees $0.010  =  net  -$0.020  ❌
#
#   Break-even win rate = 0.020 / (0.0175 + 0.020) = 53.3%
#   At 60% win rate → +$0.050/day → +15% monthly on $10 budget
#
TAKE_PROFIT_PCT: float = 0.55      # net +$0.0175 per win on $5 trade
STOP_LOSS_PCT: float   = 0.20      # net  -$0.020 per loss on $5 trade
MAX_HOLD_MINUTES: int  = 8         # DOGE bounces fast — 8 min is enough

# ── Candle settings ───────────────────────────────────────────────────────────
CANDLE_INTERVAL: str = "1m"

# ── Technical indicators ──────────────────────────────────────────────────────
EMA_FAST: int        = 9
EMA_SLOW: int        = 21
RSI_PERIOD: int      = 7
RSI_BUY_LEVEL: float  = 35.0      # stricter than default 38 → higher quality entries
RSI_SELL_LEVEL: float = 72.0      # exit immediately on overbought spike

# ── Volume filter ─────────────────────────────────────────────────────────────
VOLUME_SPIKE_MULT: float = 1.8    # raised from 1.5 → only trade strong-volume moves
VOLUME_LOOKBACK: int     = 20

# ── Spread filter ─────────────────────────────────────────────────────────────
SPREAD_MAX_PCT: float = 0.03      # DOGE spreads are <0.01% normally — skip if wider

# ── Risk management ───────────────────────────────────────────────────────────
DAILY_LOSS_LIMIT: float = 5.0     # halt if day loss > 5% of $10 = $0.50

# ── Mode ──────────────────────────────────────────────────────────────────────
DRY_RUN: bool = True              # True = paper trade only, no real orders placed

# ── API credentials (loaded from .env — never hardcoded here) ────────────────
API_KEY: str    = os.getenv("API_KEY", "")
API_SECRET: str = os.getenv("API_SECRET", "")

# ── Internal constants ────────────────────────────────────────────────────────
ORDER_FILL_TIMEOUT: int  = 15     # seconds to wait for limit buy to fill
CANDLE_BUFFER_SIZE: int  = 50     # rolling candle window size
FEE_RATE: float          = 0.001  # 0.1% Binance taker fee per side
