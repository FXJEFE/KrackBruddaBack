"""Feature store: one row per symbol/time, used by paper mode and the live shadow log."""
import json
import sqlite3

from features.garch import forecast, regime, size_multiplier, stop_distance
from features.lagged import feature_matrix
from features.ohlcv import connect as ohlc_db, load_bars, fill_gaps_forward
from signals.config import data_dir


def connect(data=None):
    db = sqlite3.connect(data_dir(data) / "features.sqlite")
    db.row_factory = sqlite3.Row
    db.execute(
        """create table if not exists features(
            symbol text, timeframe text, ts real, payload text,
            primary key(symbol, timeframe, ts)
        )"""
    )
    db.commit()
    return db


def build_row(symbol, bars, timeframe="5m", sentiment=None, whale=None, data=None, now=None):
    if not bars:
        return None
    rows = feature_matrix(bars, sentiment, whale)
    last = rows[-1]
    rets = []
    for a, b in zip(bars, bars[1:]):
        if a["close"]:
            rets.append(b["close"] / a["close"] - 1.0)
    fit = forecast(symbol, timeframe, rets, data=data, now=now)
    vols = []
    cache_hist = [fit.get("vol")] if fit.get("vol") else []
    last["garch_vol"] = fit.get("vol")
    last["garch_method"] = fit.get("method")
    last["garch_regime"] = regime(fit.get("vol"), cache_hist + rets[-20:])
    last["garch_size_mult"] = size_multiplier(fit.get("vol"))
    last["garch_stop"] = stop_distance(bars[-1]["close"], fit.get("vol"))
    last["symbol"] = symbol
    last["timeframe"] = timeframe
    return last


def save_row(row, data=None):
    if not row:
        return
    db = connect(data)
    db.execute(
        "insert or replace into features values(?,?,?,?)",
        (row["symbol"], row["timeframe"], row["ts"], json.dumps(row)),
    )
    db.commit()
    db.close()


def load_latest(symbol, timeframe="5m", data=None):
    db = connect(data)
    row = db.execute(
        "select payload from features where symbol=? and timeframe=? order by ts desc limit 1",
        (symbol, timeframe),
    ).fetchone()
    db.close()
    return json.loads(row["payload"]) if row else None


def load_series(symbol, timeframe="5m", data=None):
    db = connect(data)
    rows = db.execute(
        "select payload from features where symbol=? and timeframe=? order by ts",
        (symbol, timeframe),
    ).fetchall()
    db.close()
    return [json.loads(r["payload"]) for r in rows]


def from_cache(symbol, timeframe="5m", venue="spot", data=None, sentiment=None, whale=None, now=None):
    db = ohlc_db(data)
    bars = fill_gaps_forward(load_bars(db, symbol, venue, timeframe), timeframe)
    db.close()
    row = build_row(symbol, bars, timeframe, sentiment, whale, data=data, now=now)
    save_row(row, data)
    return row
