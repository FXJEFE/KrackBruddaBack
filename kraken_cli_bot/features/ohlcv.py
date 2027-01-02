"""Kraken public OHLCV cache in sqlite, with incremental updates and gap handling."""
import json
import sqlite3
import time
import urllib.request

from signals.config import UA, data_dir

SPOT = "https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}"
FUT = "https://futures.kraken.com/api/charts/v1/trade/{symbol}/{resolution}"
INTERVALS = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}
FUT_RES = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h"}


def connect(data=None):
    db = sqlite3.connect(data_dir(data) / "ohlcv.sqlite")
    db.row_factory = sqlite3.Row
    db.execute(
        """create table if not exists bars(
            symbol text, venue text, timeframe text, ts real,
            open real, high real, low real, close real, volume real,
            primary key(symbol, venue, timeframe, ts)
        )"""
    )
    db.commit()
    return db


def default_fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def pair_of(symbol):
    return {"DOGE": "XDG", "BTC": "XBT"}.get(symbol, symbol) + "USD"


def perp_of(symbol):
    return f"PF_{symbol}USD"


def parse_spot(payload):
    result = payload.get("result") or {}
    rows = next((v for k, v in result.items() if k != "last"), [])
    out = []
    for x in rows:
        out.append({
            "ts": float(x[0]), "open": float(x[1]), "high": float(x[2]), "low": float(x[3]),
            "close": float(x[4]), "volume": float(x[6]),
        })
    return out


def parse_futures(payload):
    candles = payload.get("candles") or payload.get("data") or []
    out = []
    for x in candles:
        if isinstance(x, dict):
            ts = float(x.get("time") or x.get("timestamp") or 0)
            if ts > 1e12:
                ts /= 1000.0
            out.append({
                "ts": ts, "open": float(x.get("open")), "high": float(x.get("high")),
                "low": float(x.get("low")), "close": float(x.get("close")),
                "volume": float(x.get("volume") or 0),
            })
        elif isinstance(x, (list, tuple)) and len(x) >= 6:
            ts = float(x[0])
            if ts > 1e12:
                ts /= 1000.0
            out.append({"ts": ts, "open": float(x[1]), "high": float(x[2]), "low": float(x[3]),
                        "close": float(x[4]), "volume": float(x[5])})
    return out


def upsert(db, symbol, venue, timeframe, bars):
    for b in bars:
        db.execute(
            "insert or replace into bars values(?,?,?,?,?,?,?,?,?)",
            (symbol, venue, timeframe, b["ts"], b["open"], b["high"], b["low"], b["close"], b["volume"]),
        )
    db.commit()


def load_bars(db, symbol, venue, timeframe):
    rows = db.execute(
        "select ts, open, high, low, close, volume from bars where symbol=? and venue=? and timeframe=? order by ts",
        (symbol, venue, timeframe),
    ).fetchall()
    return [dict(r) for r in rows]


def gaps(bars, timeframe):
    step = INTERVALS[timeframe] * 60
    missing = []
    for a, b in zip(bars, bars[1:]):
        dt = b["ts"] - a["ts"]
        if dt > step * 1.5:
            t = a["ts"] + step
            while t < b["ts"] - 1:
                missing.append(t)
                t += step
    return missing


def fill_gaps_forward(bars, timeframe):
    """Insert flat bars for missing stamps so indicators stay aligned. Volume is 0."""
    if not bars:
        return []
    step = INTERVALS[timeframe] * 60
    out = [bars[0]]
    for nxt in bars[1:]:
        prev = out[-1]
        t = prev["ts"] + step
        while t < nxt["ts"] - 1:
            out.append({"ts": t, "open": prev["close"], "high": prev["close"], "low": prev["close"],
                        "close": prev["close"], "volume": 0.0, "filled": True})
            t += step
        out.append(nxt)
    return out


def refresh(symbol, timeframe="5m", venue="spot", data=None, fetch=None, now=None):
    if timeframe not in INTERVALS:
        raise ValueError(f"unsupported timeframe {timeframe}")
    fetch = fetch or default_fetch
    now = time.time() if now is None else now
    db = connect(data)
    cached = load_bars(db, symbol, venue, timeframe)
    since = int(cached[-1]["ts"]) if cached else None
    if venue == "spot":
        url = SPOT.format(pair=pair_of(symbol), interval=INTERVALS[timeframe])
        if since:
            url += f"&since={since}"
        bars = parse_spot(fetch(url))
    else:
        url = FUT.format(symbol=perp_of(symbol), resolution=FUT_RES[timeframe])
        if since:
            url += f"?from={int(since)}"
        bars = parse_futures(fetch(url))
    # Drop the still-forming last bar.
    step = INTERVALS[timeframe] * 60
    bars = [b for b in bars if b["ts"] + step <= now]
    if bars:
        upsert(db, symbol, venue, timeframe, bars)
    stored = load_bars(db, symbol, venue, timeframe)
    missing = gaps(stored, timeframe)
    filled = fill_gaps_forward(stored, timeframe)
    db.close()
    return {"bars": filled, "raw": stored, "gaps": missing, "venue": venue, "timeframe": timeframe, "symbol": symbol}
