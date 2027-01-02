"""Whale Alert API. Enabled only when WHALE_ALERT_API_KEY is set."""
import time
import urllib.parse

from signals.config import env, env_int, redact
from signals.models import clip, missing, present

URL = "https://api.whale-alert.io/v1/transactions"


def enabled():
    return bool(env("WHALE_ALERT_API_KEY"))


def collect(symbol, http, now=None):
    now = time.time() if now is None else now
    if not enabled():
        return missing("whale_alert", "whale", symbol, error="WHALE_ALERT_API_KEY not set", enabled=False)
    start = int(now - env_int("WHALE_ALERT_LOOKBACK_SEC", 3600))
    q = urllib.parse.urlencode({
        "api_key": env("WHALE_ALERT_API_KEY"),
        "start": start,
        "currency": symbol.lower(),
        "min_value": env_int("WHALE_ALERT_MIN_USD", 500000),
    })
    try:
        payload = http.get_json(URL + "?" + q, host="api.whale-alert.io")
    except Exception as e:
        return missing("whale_alert", "whale", symbol, error=redact(e), observed_at=now)
    rows = payload.get("transactions") or []
    if payload.get("result") == "error":
        return missing("whale_alert", "whale", symbol, error=redact(payload.get("message") or "whale alert error"), observed_at=now)
    if not rows:
        return missing("whale_alert", "whale", symbol, error="no large transfers", observed_at=now)
    inflow = outflow = other = 0.0
    for tx in rows:
        usd = float(tx.get("amount_usd") or 0)
        src = ((tx.get("from") or {}).get("owner_type") or "")
        dst = ((tx.get("to") or {}).get("owner_type") or "")
        if dst == "exchange" and src != "exchange":
            inflow += usd
        elif src == "exchange" and dst != "exchange":
            outflow += usd
        else:
            other += usd
    total = inflow + outflow + other
    # Exchange inflow is distribution risk (negative). Outflow is accumulation (positive).
    score = clip((outflow - inflow) / total) if total else None
    features = {
        "count": len(rows), "exchange_inflow_usd": inflow, "exchange_outflow_usd": outflow,
        "other_usd": other, "min_usd": env_int("WHALE_ALERT_MIN_USD", 500000),
    }
    return present("whale_alert", "whale", symbol, score, now, confidence=min(1.0, 0.3 + 0.1 * len(rows)), features=features)
