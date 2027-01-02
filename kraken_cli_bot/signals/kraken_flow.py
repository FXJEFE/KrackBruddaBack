"""Kraken public order book, trades, futures funding, and open interest."""
import time

from signals.config import redact
from signals.models import clip, missing, present

SPOT_DEPTH = "https://api.kraken.com/0/public/Depth?pair={pair}&count=100"
SPOT_TRADES = "https://api.kraken.com/0/public/Trades?pair={pair}"
FUT_TICKERS = "https://futures.kraken.com/derivatives/api/v3/tickers"


def enabled():
    return True


def _pair(symbol):
    alias = {"DOGE": "XDG", "BTC": "XBT"}.get(symbol, symbol)
    return alias + "USD"


def collect_book(symbol, http, now=None, large_usd=5000):
    now = time.time() if now is None else now
    pair = _pair(symbol)
    try:
        depth = http.get_json(SPOT_DEPTH.format(pair=pair), host="api.kraken.com")
        trades = http.get_json(SPOT_TRADES.format(pair=pair), host="api.kraken.com")
    except Exception as e:
        return missing("kraken_book", "whale", symbol, error=redact(e), observed_at=now)
    if depth.get("error"):
        return missing("kraken_book", "whale", symbol, error=str(depth.get("error")), observed_at=now)
    book = next(iter((depth.get("result") or {}).values()), {})
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    bid_usd = sum(float(p) * float(v) for p, v, *_ in bids[:25])
    ask_usd = sum(float(p) * float(v) for p, v, *_ in asks[:25])
    denom = bid_usd + ask_usd
    imbalance = ((bid_usd - ask_usd) / denom) if denom else None
    prints = []
    trows = next((v for k, v in (trades.get("result") or {}).items() if k != "last"), [])
    for row in trows[-200:]:
        px, vol = float(row[0]), float(row[1])
        usd = px * vol
        side = row[3] if len(row) > 3 else ""
        if usd >= large_usd:
            prints.append({"usd": usd, "side": side, "price": px})
    buy_usd = sum(p["usd"] for p in prints if p["side"] == "b")
    sell_usd = sum(p["usd"] for p in prints if p["side"] == "s")
    print_flow = None
    if buy_usd + sell_usd > 0:
        print_flow = (buy_usd - sell_usd) / (buy_usd + sell_usd)
    parts = [x for x in (imbalance, print_flow) if x is not None]
    if not parts:
        return missing("kraken_book", "whale", symbol, error="empty book", observed_at=now)
    score = clip(sum(parts) / len(parts))
    features = {
        "bid_usd": bid_usd, "ask_usd": ask_usd, "imbalance": imbalance,
        "large_prints": len(prints), "large_buy_usd": buy_usd, "large_sell_usd": sell_usd,
        "print_flow": print_flow,
    }
    return present("kraken_book", "whale", symbol, score, now, confidence=0.55, features=features)


def collect_futures(symbol, http, now=None, prev_oi=None):
    now = time.time() if now is None else now
    want = {f"PF_{symbol}USD", f"PF_{ {'DOGE': 'DOGE', 'BTC': 'XBT'}.get(symbol, symbol) }USD"}
    try:
        payload = http.get_json(FUT_TICKERS, host="futures.kraken.com")
    except Exception as e:
        return missing("kraken_futures", "whale", symbol, error=redact(e), observed_at=now)
    tick = None
    for row in payload.get("tickers") or []:
        if row.get("symbol") in want or row.get("symbol") == f"PF_{symbol}USD":
            tick = row
            break
    if not tick:
        return missing("kraken_futures", "whale", symbol, error="no Kraken perp for symbol", observed_at=now)
    funding = tick.get("fundingRate")
    oi = tick.get("openInterest")
    try:
        funding = float(funding) if funding is not None else None
    except (TypeError, ValueError):
        funding = None
    try:
        oi = float(oi) if oi is not None else None
    except (TypeError, ValueError):
        oi = None
    oi_chg = None
    if oi is not None and prev_oi:
        oi_chg = (oi - prev_oi) / prev_oi if prev_oi else None
    parts = []
    # Positive funding = crowded longs (slightly negative for new longs). Rising OI with that is hotter.
    if funding is not None:
        parts.append(clip(-funding * 50))
    if oi_chg is not None:
        parts.append(clip(oi_chg))
    if not parts:
        return missing("kraken_futures", "whale", symbol, error="funding and OI missing", observed_at=now)
    features = {"funding_rate": funding, "open_interest": oi, "oi_change": oi_chg, "mark": tick.get("markPrice")}
    return present("kraken_futures", "whale", symbol, clip(sum(parts) / len(parts)), now, confidence=0.5, features=features)
