"""Run enabled collectors, fuse, journal, and cache."""
import os
import time

from signals import dexscreener, fourchan, kraken_flow, reddit, solana_whales, telegram, wallets, whale_alert, x_api
from signals.config import data_dir, env, signals_enabled
from signals.fusion import fuse
from signals.http_client import Budget, Http
from signals.journal import connect, mention_history, save_fused, save_price
from signals.universe import resolve


def _kol():
    raw = env("X_KOL_WATCHLIST")
    return [x.strip().lstrip("@") for x in raw.split(",") if x.strip()]


def collectors():
    return [
        ("x", x_api.collect),
        ("reddit", reddit.collect),
        ("fourchan", fourchan.collect),
        ("telegram", telegram.collect),
        ("dexscreener", dexscreener.collect),
        ("whale_alert", whale_alert.collect),
        ("solana", solana_whales.collect),
        ("wallets", wallets.collect),
    ]


def collect_symbol(symbol, data=None, http=None, now=None, price=None, fetch=None):
    now = time.time() if now is None else now
    data = data_dir(data)
    http = http or Http(fetch=fetch, budget=Budget(), min_interval=0.05)
    db = connect(data)
    info = resolve(symbol, data=data)
    readings = []
    hist_x = mention_history(db, info["symbol"], "x")
    hist_r = mention_history(db, info["symbol"], "reddit")
    hist_4 = mention_history(db, info["symbol"], "fourchan")
    readings.append(x_api.collect(info["symbol"], http, now=now, history=hist_x, kol=_kol()))
    readings.append(reddit.collect(info["symbol"], http, now=now, history=hist_r))
    readings.append(fourchan.collect(info["symbol"], http, now=now, history=hist_4))
    readings.append(telegram.collect(info["symbol"], http, now=now))
    readings.append(dexscreener.collect(info["symbol"], http, now=now, data=data))
    readings.append(whale_alert.collect(info["symbol"], http, now=now))
    readings.append(solana_whales.collect(info["symbol"], http, now=now, data=data))
    readings.append(wallets.collect(info["symbol"], http, now=now, data=data))
    readings.append(kraken_flow.collect_book(info["symbol"], http, now=now))
    readings.append(kraken_flow.collect_futures(info["symbol"], http, now=now))
    fused = fuse(info["symbol"], readings, now)
    fused["mint"] = info.get("mint")
    save_fused(db, fused, readings, now=now)
    if price is not None:
        save_price(db, info["symbol"], price, now=now)
    db.close()
    return fused


def scan_symbols(symbols, **kw):
    out = []
    for sym in symbols:
        try:
            out.append(collect_symbol(sym, **kw))
        except Exception as e:
            out.append({"symbol": sym, "missing": True, "error": str(e), "sentiment": None, "whale": None, "risk_off": False})
    return out


def paper_allowed():
    return signals_enabled() and os.environ.get("TRADE_MODE", "both") != "live"
