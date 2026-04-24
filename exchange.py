"""
Binance SPOT API wrapper.
Handles: balances, lot-size validation, limit/market/OCO orders, pair scanner.
All functions log errors and return None/False on failure — never raise to caller.
"""
from __future__ import annotations

import math
from typing import Optional

import aiohttp
from binance import AsyncClient
from binance.exceptions import BinanceAPIException
from loguru import logger

import config

# ── Lot-size filter cache (symbol → filter dict) ──────────────────────────────
_lot_cache: dict[str, dict] = {}


# ── Balance ───────────────────────────────────────────────────────────────────

async def get_balance(client: AsyncClient, asset: str = "USDT") -> float:
    """Return free balance for the given asset on the SPOT account."""
    try:
        info = await client.get_asset_balance(asset=asset)
        return round(float(info["free"]), 6)
    except BinanceAPIException as exc:
        logger.error(f"get_balance({asset}) error: {exc}")
        return 0.0


# ── Lot-size helpers ──────────────────────────────────────────────────────────

async def fetch_lot_filters(client: AsyncClient, symbol: str) -> dict:
    """Return cached LOT_SIZE and MIN_NOTIONAL filters for symbol."""
    if symbol in _lot_cache:
        return _lot_cache[symbol]

    info = await client.get_symbol_info(symbol)
    result: dict = {
        "min_qty":       0.0,
        "step_size":     0.0,
        "min_notional":  0.0,
        "price_prec":    8,
        "qty_prec":      8,
    }

    for f in info["filters"]:
        ft = f["filterType"]
        if ft == "LOT_SIZE":
            result["min_qty"]   = float(f["minQty"])
            result["step_size"] = float(f["stepSize"])
            step = float(f["stepSize"])
            if step > 0:
                result["qty_prec"] = max(0, round(-math.log10(step)))
        elif ft in ("MIN_NOTIONAL", "NOTIONAL"):
            result["min_notional"] = float(f.get("minNotional", f.get("minValue", 0)))
        elif ft == "PRICE_FILTER":
            tick = float(f.get("tickSize", 0))
            if tick > 0:
                result["price_prec"] = max(0, round(-math.log10(tick)))

    _lot_cache[symbol] = result
    return result


def _step_round(qty: float, step: float, prec: int) -> float:
    """Round quantity DOWN to the nearest step-size multiple."""
    if step == 0:
        return round(qty, prec)
    return round(math.floor(qty / step) * step, prec)


async def validate_qty(
    client: AsyncClient,
    symbol: str,
    usdt_amount: float,
    price: float,
) -> float:
    """
    Compute and validate order quantity for the given USDT spend at price.
    Returns a quantity that satisfies minQty, stepSize, and minNotional.
    Raises ValueError if it cannot be satisfied.
    """
    lot = await fetch_lot_filters(client, symbol)
    raw_qty = usdt_amount / price
    qty = _step_round(raw_qty, lot["step_size"], lot["qty_prec"])

    if qty < lot["min_qty"]:
        raise ValueError(
            f"Quantity {qty} is below minQty {lot['min_qty']} for {symbol}"
        )
    notional = qty * price
    if notional < lot["min_notional"]:
        raise ValueError(
            f"Notional {notional:.4f} USDT is below minNotional {lot['min_notional']} for {symbol}"
        )
    return qty


# ── Order placement ───────────────────────────────────────────────────────────

async def place_limit_buy(
    client: AsyncClient,
    symbol: str,
    qty: float,
    price: float,
) -> Optional[dict]:
    """Place a GTC LIMIT BUY on the SPOT account. Returns order dict or None."""
    lot = await fetch_lot_filters(client, symbol)
    price_str = f"{price:.{lot['price_prec']}f}"
    qty_str   = f"{qty:.{lot['qty_prec']}f}"
    try:
        order = await client.order_limit_buy(
            symbol=symbol,
            quantity=qty_str,
            price=price_str,
            timeInForce="GTC",
        )
        logger.debug(f"Limit buy placed orderId={order['orderId']} qty={qty_str} @ {price_str}")
        return order
    except BinanceAPIException as exc:
        logger.error(f"place_limit_buy error: {exc}")
        return None


async def place_market_sell(
    client: AsyncClient,
    symbol: str,
    qty: float,
) -> Optional[dict]:
    """Place an immediate MARKET SELL on the SPOT account. Returns order dict or None."""
    lot = await fetch_lot_filters(client, symbol)
    qty_str = f"{qty:.{lot['qty_prec']}f}"
    try:
        order = await client.order_market_sell(symbol=symbol, quantity=qty_str)
        logger.debug(f"Market sell placed orderId={order['orderId']}")
        return order
    except BinanceAPIException as exc:
        logger.error(f"place_market_sell error: {exc}")
        return None


async def place_oco_sell(
    client: AsyncClient,
    symbol: str,
    qty: float,
    tp_price: float,
    sl_price: float,
) -> Optional[dict]:
    """
    Place an OCO SELL order (take-profit limit + stop-loss stop-limit).
    Whichever side fills first cancels the other automatically.
    """
    lot = await fetch_lot_filters(client, symbol)
    pp  = lot["price_prec"]
    qp  = lot["qty_prec"]

    tp_str       = f"{tp_price:.{pp}f}"
    sl_str       = f"{sl_price:.{pp}f}"
    sl_limit_str = f"{sl_price * 0.999:.{pp}f}"  # limit slightly below stop trigger
    qty_str      = f"{qty:.{qp}f}"

    try:
        order = await client.order_oco_sell(
            symbol=symbol,
            quantity=qty_str,
            price=tp_str,
            stopPrice=sl_str,
            stopLimitPrice=sl_limit_str,
            stopLimitTimeInForce="GTC",
        )
        logger.debug(f"OCO placed orderListId={order.get('orderListId')}")
        return order
    except BinanceAPIException as exc:
        logger.error(f"place_oco_sell error: {exc}")
        return None


async def cancel_order(
    client: AsyncClient,
    symbol: str,
    order_id: int,
) -> bool:
    """Cancel a single order by orderId. Returns True on success."""
    try:
        await client.cancel_order(symbol=symbol, orderId=order_id)
        return True
    except BinanceAPIException as exc:
        logger.error(f"cancel_order {order_id} error: {exc}")
        return False


async def cancel_oco(
    client: AsyncClient,
    symbol: str,
    order_list_id: int,
) -> bool:
    """Cancel an OCO order list by orderListId. Returns True on success."""
    try:
        await client.cancel_order_list(symbol=symbol, orderListId=order_list_id)
        return True
    except BinanceAPIException as exc:
        logger.error(f"cancel_oco {order_list_id} error: {exc}")
        return False


async def get_order_status(
    client: AsyncClient,
    symbol: str,
    order_id: int,
) -> Optional[str]:
    """Return order status string (e.g. 'FILLED') or None on error."""
    try:
        order = await client.get_order(symbol=symbol, orderId=order_id)
        return order["status"]
    except BinanceAPIException as exc:
        logger.error(f"get_order_status {order_id} error: {exc}")
        return None


# ── Best-pair scanner ─────────────────────────────────────────────────────────

async def best_pair_scanner() -> list[dict]:
    """
    Fetch all USDT pairs from Binance 24-hr ticker and rank by scalpability score.
    Score = (price_change_pct × volume_usdt) / spread_pct
    Filters: 24h volume > $10M, price > $0.0001, |price change| > 1.5%.
    Returns top 5 dicts sorted by score descending.

    Recommended pairs for $5–20 budget:
      DOGEUSDT  — low unit price, huge volume, tight spreads, moves 2–5% daily
      SHIBUSDT  — very volatile micro moves, high-frequency scalp opportunities
      XRPUSDT   — consistent liquidity, predictable 0.3–0.8% micro swings
      SOLUSDT   — active momentum moves, good for fast entries
      BNBUSDT   — always liquid on Binance, lower fees when holding BNB
    """
    url = "https://api.binance.com/api/v3/ticker/24hr"
    results: list[dict] = []

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                tickers = await resp.json()

        for t in tickers:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT"):
                continue

            try:
                volume       = float(t["quoteVolume"])
                price        = float(t["lastPrice"])
                price_change = abs(float(t["priceChangePercent"]))
                bid          = float(t.get("bidPrice", 0))
                ask          = float(t.get("askPrice", 0))
            except (ValueError, KeyError, TypeError):
                continue

            if volume < 10_000_000 or price < 0.0001 or price_change < 1.5:
                continue
            if bid <= 0 or ask <= 0:
                continue

            spread = (ask - bid) / bid * 100
            if spread <= 0:
                continue

            score = (price_change * volume) / spread
            results.append({
                "symbol":           sym,
                "score":            round(score, 2),
                "volume_usdt":      round(volume, 0),
                "price_change_pct": round(price_change, 2),
                "spread_pct":       round(spread, 4),
            })

    except Exception as exc:
        logger.error(f"best_pair_scanner error: {exc}")
        return []

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:5]
