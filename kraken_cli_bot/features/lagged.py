"""Lagged feature rows. A row at index i uses bars and scores at or before i-1.

The current bar's close is excluded from predictors so a later label cannot leak.
"""
import math

import numpy as np

from features.indicators import atr, log_return, rsi, simple_return, sma, stdev, vwap
from signals.config import env_int


def _lag(series, i, lag):
    j = i - lag
    if j < 0 or j >= len(series):
        return None
    v = series[j]
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return None
    return float(v)


def feature_matrix(bars, sentiment=None, whale=None, n_lags=None):
    """Return list of dicts aligned to bars. Row i is known at the close of bar i-1."""
    n_lags = env_int("FEATURE_LAGS", 5) if n_lags is None else int(n_lags)
    close = [b["close"] for b in bars]
    high = [b["high"] for b in bars]
    low = [b["low"] for b in bars]
    vol = [b["volume"] for b in bars]
    rets = simple_return(close)
    logs = log_return(close)
    mu = sma(rets, 20)
    sd = stdev(rets, 20)
    rsi14 = rsi(close, 14)
    atr14 = atr(high, low, close, 14)
    vwap_s = vwap(high, low, close, vol)
    vol_mu = sma(vol, 20)
    vol_sd = stdev(vol, 20)
    sent = list(sentiment or [None] * len(bars))
    wh = list(whale or [None] * len(bars))
    rows = []
    for i, bar in enumerate(bars):
        row = {"ts": bar["ts"], "i": i, "close": bar["close"]}
        # Strict lag: predictors come from i-1 and earlier.
        src = i - 1
        for lag in range(1, n_lags + 1):
            row[f"ret_lag{lag}"] = _lag(rets, i, lag)
            row[f"logret_lag{lag}"] = _lag(logs, i, lag)
        row["roll_mean"] = _lag(mu, i, 1)
        row["roll_std"] = _lag(sd, i, 1)
        row["rsi"] = _lag(rsi14, i, 1)
        row["atr"] = _lag(atr14, i, 1)
        vz = None
        if src >= 0 and vol_sd[src] and math.isfinite(vol_sd[src]) and vol_sd[src] > 0:
            vz = (vol[src] - vol_mu[src]) / vol_sd[src]
        row["volume_z"] = None if vz is None or not math.isfinite(vz) else float(vz)
        row["range"] = None if src < 0 else (high[src] - low[src]) / close[src] if close[src] else None
        if src >= 0 and vwap_s[src] and math.isfinite(vwap_s[src]) and vwap_s[src]:
            row["vwap_dist"] = close[src] / float(vwap_s[src]) - 1.0
        else:
            row["vwap_dist"] = None
        row["sentiment_lag1"] = _lag(sent, i, 1)
        row["whale_lag1"] = _lag(wh, i, 1)
        row["sentiment_lag2"] = _lag(sent, i, 2)
        row["whale_lag2"] = _lag(wh, i, 2)
        rows.append(row)
    return rows


def assert_no_lookahead(bars, sentiment, whale, mutate_from):
    """Recompute after mutating the future. Rows before mutate_from must not change."""
    base = feature_matrix(bars, sentiment, whale)
    bars2 = [dict(b) for b in bars]
    sent2 = list(sentiment)
    whale2 = list(whale)
    for j in range(mutate_from, len(bars2)):
        bars2[j]["close"] *= 1.5
        bars2[j]["high"] *= 1.5
        bars2[j]["volume"] *= 3
        sent2[j] = 0.99
        whale2[j] = -0.99
    alt = feature_matrix(bars2, sent2, whale2)
    keys = [k for k in base[0] if k not in ("close",)]
    for i in range(mutate_from):
        for k in keys:
            a, b = base[i].get(k), alt[i].get(k)
            if a is None and b is None:
                continue
            if a != b:
                raise AssertionError(f"lookahead at i={i} key={k}: {a} vs {b}")
    return True
