"""Fuse per-source readings into SentimentScore and WhaleFlowScore.

Missing sources are left out. If every source is missing, the fused score is
None, not zero. A social spike plus whale distribution to exchanges sets risk-off.
"""
from signals.config import env_float, max_age_sec
from signals.freshness import apply
from signals.models import clip


def _avg(readings):
    rows = [r for r in readings if r and not r.missing and r.score is not None]
    if not rows:
        return None, 0.0, []
    wsum = sum(max(r.confidence, 0.05) for r in rows)
    score = sum(r.score * max(r.confidence, 0.05) for r in rows) / wsum
    conf = min(1.0, sum(r.confidence for r in rows) / max(len(readings), 1))
    return clip(score), conf, rows


def pump_dump(readings, social_z=None, inflow_usd=None):
    social_z = env_float("SIGNALS_PUMP_SOCIAL_Z", 2.0) if social_z is None else social_z
    inflow_usd = env_float("SIGNALS_PUMP_INFLOW_USD", 250000) if inflow_usd is None else inflow_usd
    spike = False
    distro = False
    reasons = []
    for r in readings:
        if not r or r.missing:
            continue
        z = (r.features or {}).get("mention_velocity_z")
        if z is not None and z >= social_z:
            spike = True
            reasons.append(f"{r.source} mention z {z:.2f}")
        inflow = (r.features or {}).get("exchange_inflow_usd")
        if inflow is not None and inflow >= inflow_usd:
            distro = True
            reasons.append(f"{r.source} exchange inflow {inflow:.0f}")
        sells = (r.features or {}).get("sells_h1")
        buys = (r.features or {}).get("buys_h1")
        if sells is not None and buys is not None and sells > buys * 1.8 and sells >= 30:
            distro = True
            reasons.append(f"{r.source} sell-side burst")
        shill = (r.features or {}).get("shill_ratio")
        if shill is not None and shill >= 0.6 and z is not None and z >= social_z:
            spike = True
            reasons.append(f"{r.source} shill spike")
    flag = bool(spike and distro)
    return flag, reasons if flag else []


def fuse(symbol, readings, now, max_age=None):
    max_age = max_age_sec() if max_age is None else max_age
    fresh = [apply(r, now, max_age) for r in readings if r]
    sent = [r for r in fresh if r.kind == "sentiment"]
    whale = [r for r in fresh if r.kind == "whale"]
    s_score, s_conf, s_used = _avg(sent)
    w_score, w_conf, w_used = _avg(whale)
    risk_off, reasons = pump_dump(fresh)
    missing = s_score is None and w_score is None
    stamps = [r.observed_at for r in fresh if r.observed_at]
    return {
        "symbol": symbol,
        "observed_at": max(stamps) if stamps else now,
        "sentiment": s_score,
        "sentiment_confidence": s_conf if s_score is not None else 0.0,
        "whale": w_score,
        "whale_confidence": w_conf if w_score is not None else 0.0,
        "confidence": 0.0 if missing else max(s_conf if s_score is not None else 0.0, w_conf if w_score is not None else 0.0),
        "risk_off": risk_off,
        "risk_reasons": reasons,
        "missing": missing,
        "sources": {r.source: r.as_dict() for r in fresh},
        "used_sentiment": [r.source for r in s_used],
        "used_whale": [r.source for r in w_used],
        "max_age_sec": max_age,
    }
