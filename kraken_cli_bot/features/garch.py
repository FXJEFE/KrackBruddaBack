"""Rolling GARCH(1,1) with EWMA fallback. Fits use only returns up to t."""
import json
import math
import time

import numpy as np

from signals.config import data_dir, env_float, env_int

try:
    from arch import arch_model
except Exception:
    arch_model = None


def ewma_vol(returns, lam=0.94):
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) == 0:
        return None
    var = float(r[0] ** 2)
    for x in r[1:]:
        var = lam * var + (1.0 - lam) * float(x ** 2)
    return math.sqrt(max(var, 0.0))


def fit_garch(returns, window=None):
    window = env_int("GARCH_WINDOW", 250) if window is None else int(window)
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 30:
        vol = ewma_vol(r)
        return {"vol": vol, "method": "ewma", "ok": vol is not None, "n": len(r)}
    sample = r[-window:]
    if arch_model is None:
        vol = ewma_vol(sample)
        return {"vol": vol, "method": "ewma", "ok": vol is not None, "n": len(sample)}
    try:
        res = arch_model(sample * 100.0, vol="Garch", p=1, q=1, mean="Zero", rescale=False).fit(disp="off", show_warning=False)
        fc = res.forecast(horizon=1, reindex=False)
        var = float(fc.variance.values[-1, 0])
        vol = math.sqrt(max(var, 0.0)) / 100.0
        if not math.isfinite(vol) or vol <= 0:
            raise ValueError("non-finite garch vol")
        return {
            "vol": vol, "method": "garch", "ok": True, "n": len(sample),
            "omega": float(res.params.get("omega", 0)),
            "alpha": float(res.params.get("alpha[1]", 0)),
            "beta": float(res.params.get("beta[1]", 0)),
        }
    except Exception:
        vol = ewma_vol(sample)
        return {"vol": vol, "method": "ewma", "ok": vol is not None, "n": len(sample)}


def cache_path(data=None):
    return data_dir(data) / "garch_fits.json"


def load_cache(data=None):
    try:
        return json.loads(cache_path(data).read_text())
    except (OSError, ValueError):
        return {}


def save_cache(cache, data=None):
    p = cache_path(data)
    p.write_text(json.dumps(cache))


def forecast(symbol, timeframe, returns, data=None, now=None, refit_bars=None):
    now = time.time() if now is None else now
    refit_bars = env_int("GARCH_REFIT_BARS", 12) if refit_bars is None else int(refit_bars)
    cache = load_cache(data)
    key = f"{symbol}:{timeframe}"
    prev = cache.get(key) or {}
    n = len([x for x in returns if x is not None and math.isfinite(x)])
    if prev and n - int(prev.get("n") or 0) < refit_bars and prev.get("vol"):
        return prev
    fit = fit_garch(returns)
    fit["fitted_at"] = now
    fit["n"] = n
    cache[key] = fit
    save_cache(cache, data)
    return fit


def regime(vol, history):
    hist = [float(x) for x in history if x]
    if vol is None or len(hist) < 5:
        return None
    mu = sum(hist) / len(hist)
    if mu <= 0:
        return None
    ratio = vol / mu
    if ratio >= env_float("GARCH_HIGH_REGIME", 1.5):
        return "high"
    if ratio <= env_float("GARCH_LOW_REGIME", 0.7):
        return "low"
    return "mid"


def size_multiplier(vol, target=None):
    target = env_float("GARCH_TARGET_VOL", 0.02) if target is None else target
    if vol is None or vol <= 0:
        return 1.0
    return max(0.1, min(1.0, target / vol))


def leverage_cap(requested, vol, target=None):
    return max(1.0, float(requested or 1) * size_multiplier(vol, target))


def stop_distance(price, vol, k=None):
    k = env_float("GARCH_STOP_K", 1.5) if k is None else k
    if price is None or vol is None:
        return None
    return abs(float(price) * float(k) * float(vol))
