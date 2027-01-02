"""Live gating. Signals stay off the live order path unless the flag and validation both pass.

Risk-off may always reduce or block live exposure. That is a safety control.
"""
import json
import os
import sqlite3

from signals.config import env_float, env_int, flag


def live_enabled():
    return flag("SIGNALS_LIVE_ENABLED", "0")


def validation_report(trades, baseline=None, min_trades=None, min_hit=None, min_expectancy=None):
    """trades: iterable of dicts with r (R multiple) and optional signal_used.

    The signal book is the subset with signal_used true. Baseline is all paper
    trades when baseline is omitted. The signal must beat baseline hit-rate and
    expectancy, and clear the minimum trade count.
    """
    min_trades = env_int("SIGNALS_VALIDATE_MIN_TRADES", 30) if min_trades is None else int(min_trades)
    min_hit = env_float("SIGNALS_VALIDATE_MIN_HIT", 0.52) if min_hit is None else float(min_hit)
    min_expectancy = env_float("SIGNALS_VALIDATE_MIN_EXPECTANCY", 0.0) if min_expectancy is None else float(min_expectancy)
    rows = list(trades or [])
    base = list(baseline) if baseline is not None else rows
    sig = [t for t in rows if t.get("signal_used")]
    def stats(xs):
        if not xs:
            return {"n": 0, "hit": None, "expectancy": None}
        rs = [float(t.get("r") or 0) for t in xs]
        return {"n": len(rs), "hit": sum(1 for x in rs if x > 0) / len(rs), "expectancy": sum(rs) / len(rs)}
    s, b = stats(sig), stats(base)
    reasons = []
    if s["n"] < min_trades:
        reasons.append(f"need {min_trades} signal trades, have {s['n']}")
    if s["hit"] is None or s["hit"] < min_hit:
        reasons.append(f"hit rate {s['hit']} below {min_hit}")
    if s["expectancy"] is None or s["expectancy"] < min_expectancy:
        reasons.append(f"expectancy {s['expectancy']} below {min_expectancy}")
    if b["hit"] is not None and s["hit"] is not None and s["hit"] < b["hit"]:
        reasons.append("hit rate does not beat baseline")
    if b["expectancy"] is not None and s["expectancy"] is not None and s["expectancy"] < b["expectancy"]:
        reasons.append("expectancy does not beat baseline")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "signal": s,
        "baseline": b,
        "min_trades": min_trades,
        "min_hit": min_hit,
        "min_expectancy": min_expectancy,
    }


def load_paper_trades(sqlite_path):
    try:
        db = sqlite3.connect(sqlite_path)
        db.row_factory = sqlite3.Row
        rows = db.execute("select * from trades where closed is not null and ifnull(mode,'paper')='paper'").fetchall()
        db.close()
    except sqlite3.Error:
        return []
    out = []
    for r in rows:
        intel = r["intel"] if "intel" in r.keys() else None
        used = False
        if intel:
            try:
                blob = json.loads(intel)
                used = bool(blob.get("signals") or blob.get("sentiment") is not None)
            except (TypeError, ValueError):
                used = False
        out.append({"r": r["r"], "signal_used": used, "coin": r["coin"]})
    return out


def live_decision(fused, report=None, risk_off_blocks=True):
    """Return how live may use the fused signal.

    Default: shadow only. Risk-off may block. Directional use needs the flag
    AND a passing validation report.
    """
    fused = fused or {}
    report = report or {"passed": False, "reasons": ["no validation report"]}
    risk_off = bool(fused.get("risk_off"))
    allowed = live_enabled() and bool(report.get("passed"))
    action = "shadow"
    reason = "SIGNALS_LIVE_ENABLED is off or validation has not passed"
    if risk_off and risk_off_blocks:
        action = "block"
        reason = "risk-off: " + "; ".join(fused.get("risk_reasons") or ["pump-dump"])
    elif allowed and not fused.get("missing"):
        action = "allow"
        reason = "live signals enabled and validation passed"
    return {
        "action": action,
        "reason": reason,
        "live_enabled": live_enabled(),
        "validation_passed": bool(report.get("passed")),
        "risk_off": risk_off,
        "may_increase_exposure": allowed and not risk_off,
        "may_reduce_exposure": True,
    }
