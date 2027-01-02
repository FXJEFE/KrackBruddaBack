"""TA-Lib indicators with a pandas/numpy fallback. Values at i use bars[:i+1] only."""
import math

import numpy as np

try:
    import talib
except Exception:
    talib = None


def _arr(xs):
    return np.asarray(xs, dtype=float)


def sma(xs, n):
    x = _arr(xs)
    if talib is not None and len(x) >= n:
        return talib.SMA(x, timeperiod=n)
    out = np.full(len(x), np.nan)
    if n <= 0:
        return out
    c = np.cumsum(np.insert(x, 0, 0.0))
    for i in range(n - 1, len(x)):
        out[i] = (c[i + 1] - c[i + 1 - n]) / n
    return out


def stdev(xs, n):
    x = _arr(xs)
    if talib is not None and len(x) >= n:
        return talib.STDDEV(x, timeperiod=n, nbdev=1)
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = float(np.std(x[i - n + 1:i + 1]))
    return out


def rsi(close, n=14):
    x = _arr(close)
    if talib is not None and len(x) > n:
        return talib.RSI(x, timeperiod=n)
    out = np.full(len(x), np.nan)
    if len(x) <= n:
        return out
    delta = np.diff(x)
    gain = np.clip(delta, 0, None)
    loss = np.clip(-delta, 0, None)
    ag = gain[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n, len(delta)):
        ag = (ag * (n - 1) + gain[i]) / n
        al = (al * (n - 1) + loss[i]) / n
        out[i + 1] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def atr(high, low, close, n=14):
    h, l, c = _arr(high), _arr(low), _arr(close)
    if talib is not None and len(c) > n:
        return talib.ATR(h, l, c, timeperiod=n)
    out = np.full(len(c), np.nan)
    if len(c) < 2:
        return out
    tr = np.zeros(len(c))
    tr[0] = h[0] - l[0]
    for i in range(1, len(c)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    if len(c) <= n:
        return out
    out[n] = tr[1:n + 1].mean()
    for i in range(n + 1, len(c)):
        out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def vwap(high, low, close, volume):
    h, l, c, v = _arr(high), _arr(low), _arr(close), _arr(volume)
    tp = (h + l + c) / 3.0
    pv = np.cumsum(tp * v)
    vv = np.cumsum(v)
    out = np.full(len(c), np.nan)
    for i in range(len(c)):
        out[i] = pv[i] / vv[i] if vv[i] else c[i]
    return out


def log_return(close):
    c = _arr(close)
    out = np.full(len(c), np.nan)
    for i in range(1, len(c)):
        if c[i - 1] > 0 and c[i] > 0:
            out[i] = math.log(c[i] / c[i - 1])
    return out


def simple_return(close):
    c = _arr(close)
    out = np.full(len(c), np.nan)
    for i in range(1, len(c)):
        if c[i - 1]:
            out[i] = c[i] / c[i - 1] - 1.0
    return out
