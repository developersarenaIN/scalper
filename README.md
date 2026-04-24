# Binance Spot Scalper Bot

A Python trading bot for Binance Spot scalping. It watches live Binance market data, calculates short-term signals, opens small USDT positions, and exits using take-profit, stop-loss, time, EMA, or RSI rules.

The project includes both:

- A terminal bot: `python trader.py`
- A Tkinter desktop GUI: `python gui.py`

By default the bot runs in `DRY_RUN` mode, which means it uses live market data but does not place real Binance orders.

> Trading is risky. This project is educational software, not financial advice. Test in dry-run mode first and only trade money you can afford to lose.

## Features

- Binance Spot WebSocket market data
- Paper-trading mode enabled by default
- Optional live Spot trading mode
- Real-time GUI dashboard
- Pair scanner for liquid USDT markets
- EMA, RSI, volume, spread, and candle filters
- Take-profit and stop-loss exits
- Time-based exits
- Daily loss guard
- Trade size and open-position limits
- CSV trade history in `trades.csv`
- Rotating debug log in `scalper.log`
- Dry-run test script with synthetic market data

## How It Works

The bot listens to Binance 1-minute candle and book ticker streams for the configured symbol. On each closed candle it calculates:

- EMA fast and slow trend
- RSI
- Volume spike ratio
- Candle direction
- Bid/ask spread
- Risk and budget availability

A buy signal is created only when all configured entry conditions are true. Open trades are monitored on live ticks and closed when an exit condition is reached.

## Default Strategy

Current defaults from `config.py`:

| Setting | Default | Meaning |
|---|---:|---|
| `SYMBOL` | `DOGEUSDT` | Trading pair |
| `MAX_BUDGET_USDT` | `10.0` | Maximum deployed USDT |
| `TRADE_SIZE_USDT` | `5.0` | Base USDT per trade |
| `MAX_OPEN_TRADES` | `1` | Maximum simultaneous open trades |
| `TAKE_PROFIT_PCT` | `0.55` | Take-profit target |
| `STOP_LOSS_PCT` | `0.20` | Stop-loss level |
| `MAX_HOLD_MINUTES` | `8` | Force exit after this many minutes |
| `CANDLE_INTERVAL` | `1m` | Binance candle interval |
| `EMA_FAST` | `9` | Fast EMA period |
| `EMA_SLOW` | `21` | Slow EMA period |
| `RSI_PERIOD` | `7` | RSI period |
| `RSI_BUY_LEVEL` | `35.0` | RSI oversold threshold |
| `RSI_SELL_LEVEL` | `72.0` | RSI overbought exit threshold |
| `VOLUME_SPIKE_MULT` | `1.8` | Required volume spike multiplier |
| `SPREAD_MAX_PCT` | `0.03` | Maximum allowed spread percent |
| `DAILY_LOSS_LIMIT` | `5.0` | Daily loss limit as percent of budget |
| `DRY_RUN` | `True` | Paper trading mode |
| `FEE_RATE` | `0.001` | Binance fee estimate per side |

## Entry Conditions

The signal engine currently checks these conditions before buying:

1. Price dipped at least `0.15%` from the previous close.
2. `EMA_FAST` is above `EMA_SLOW`.
3. RSI is at or below `RSI_BUY_LEVEL`.
4. Volume is at or above `VOLUME_SPIKE_MULT` times recent average volume.
5. Current candle is bullish.
6. Spread is below `SPREAD_MAX_PCT`.
7. Risk guard allows another open trade.
8. Budget cap is not exceeded.

## Exit Conditions

Open trades can close because of:

| Reason | Description |
|---|---|
| `TP` | Price reaches take-profit |
| `SL` | Price reaches stop-loss |
| `time_exit_profit` | Max hold time reached while trade is profitable |
| `time_exit_loss` | Max hold time reached while trade is not profitable |
| `ema_reversal` | Fast EMA crosses below slow EMA |
| `rsi_overbought` | RSI moves above the configured sell level |
| `session_end` | Bot shuts down and closes open trades |

## Requirements

- Python 3.10 or newer
- Binance account if using live trading
- Internet connection for Binance market data

Python packages are listed in `requirements.txt`:

```txt
python-binance
pandas
python-dotenv
loguru
aiohttp
```

## Installation

Clone the repository and install dependencies:

```bash
git clone <your-repo-url>
cd scalper
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

On macOS or Linux, activate the virtual environment with:

```bash
source .venv/bin/activate
```

## Environment Setup

Copy the example environment file:

```bash
copy .env.example .env
```

On macOS or Linux:

```bash
cp .env.example .env
```

Then edit `.env`:

```env
API_KEY=your_binance_api_key_here
API_SECRET=your_binance_api_secret_here
```

In `DRY_RUN=True`, the bot can use public market data without real order placement. For live trading, real Binance API credentials are required.

## Binance API Key Setup

If you want to use live trading:

1. Log in to Binance.
2. Go to API Management.
3. Create an API key.
4. Enable reading.
5. Enable Spot trading only if you intend to trade live.
6. Do not enable withdrawals.
7. Restrict the API key to your IP address.
8. Store the key and secret in `.env`.

Never commit `.env` to GitHub.

## Running In Dry-Run Mode

Dry-run mode is enabled by default:

```python
DRY_RUN: bool = True
```

Run the terminal bot:

```bash
python trader.py
```

Or run the GUI:

```bash
python gui.py
```

The GUI includes:

- Start and stop controls
- Dry-run toggle before starting
- Live price and spread
- Indicator values
- Signal condition status
- Open trade table
- Session stats
- Trade history
- Log panel

## Going Live

Only do this after testing dry-run results.

1. Add real Binance API credentials to `.env`.
2. Open `config.py`.
3. Set:

```python
DRY_RUN = False
```

4. Keep the starting budget small:

```python
MAX_BUDGET_USDT = 10.0
TRADE_SIZE_USDT = 5.0
MAX_OPEN_TRADES = 1
```

5. Run:

```bash
python trader.py
```

Or:

```bash
python gui.py
```

Monitor the first trades manually in Binance and compare them against `trades.csv`.

## Running Tests

Run the dry-run test script:

```bash
python test_dry_run.py
```

The test script uses synthetic market data and does not require Binance API calls. It checks:

- P&L math
- Fees
- Budget cap
- Daily loss halt
- Trade-size compounding
- Simulated dry-run trade lifecycle

## Trade History

Completed trades are appended to `trades.csv`.

Columns:

| Column | Meaning |
|---|---|
| `timestamp` | Trade close timestamp |
| `pair` | Binance symbol |
| `action` | Trade action, currently `SELL` for completed records |
| `quantity` | Asset quantity |
| `entry_price` | Entry price |
| `exit_price` | Exit price |
| `gross_pnl` | Profit or loss before fees |
| `fee_usdt` | Estimated total fees |
| `net_pnl` | Profit or loss after fees |
| `reason` | Exit reason |
| `hold_duration_seconds` | Holding time |

Quick analysis example:

```python
import pandas as pd

df = pd.read_csv("trades.csv")
print(df["net_pnl"].describe())
print("Win rate:", (df["net_pnl"] > 0).mean())
print("Total P&L:", df["net_pnl"].sum())
```

## Project Structure

```text
scalper/
|-- config.py          # Strategy, risk, mode, and API settings
|-- data_manager.py    # Rolling candle buffer and book ticker state
|-- exchange.py        # Binance API helpers and pair scanner
|-- gui.py             # Tkinter desktop dashboard
|-- gui_bridge.py      # Queue bridge between bot thread and GUI
|-- logger.py          # Console logs, file logs, and trades.csv writer
|-- order_manager.py   # Trade open, close, OCO, and dry-run logic
|-- risk_guard.py      # Budget, open-trade, and daily-loss checks
|-- signal_engine.py   # EMA, RSI, volume, spread, and buy signal logic
|-- test_dry_run.py    # Offline dry-run tests
|-- trader.py          # Main async bot entry point
|-- requirements.txt   # Python dependencies
|-- .env.example       # Example API credential file
|-- trades.csv         # Trade history output
`-- scalper.log        # Runtime debug log
```

## Important Files

- Edit trading settings in `config.py`.
- Put Binance credentials in `.env`.
- Start the terminal bot with `trader.py`.
- Start the desktop app with `gui.py`.
- Review completed trades in `trades.csv`.
- Review debug logs in `scalper.log`.

## Safety Checklist

Before live trading:

- Keep `DRY_RUN=True` until you understand the bot behavior.
- Run dry-run mode for a meaningful period before using real money.
- Never enable withdrawals on the Binance API key.
- Use IP restrictions on the Binance API key.
- Start with the smallest budget and trade size.
- Watch the first live trades manually.
- Confirm your Binance account has enough USDT for the configured budget.
- Understand that stop-loss and take-profit behavior can differ in fast markets because of slippage, spread, and order fill timing.

## Notes

- This bot is built for Binance Spot, not Futures or Margin.
- The code estimates fees using `FEE_RATE` in `config.py`.
- Live mode places real Spot orders.
- Dry-run mode simulates fills and writes trade results locally.
- Market conditions change, so profitable dry-run results do not guarantee live profitability.
