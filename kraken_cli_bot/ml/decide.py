"""Load a trained bundle and score one feature row. Abstain by default."""
from ml.ensemble import decide_row, vote
from ml.models import load_bundle
from signals.config import flag


def ml_live_enabled():
    return flag("ML_LIVE_ENABLED", "0")


def decide(row, fused=None, bundle=None, data=None, validation=None):
    fused = fused or {}
    bundle = bundle if bundle is not None else load_bundle(data)
    stale = bool(fused.get("missing"))
    risk_off = bool(fused.get("risk_off"))
    high_vol = (row or {}).get("garch_regime") == "high"
    if not bundle or not row:
        out = decide_row(None, {}, risk_off=risk_off, stale=stale or row is None, high_vol=high_vol)
        out["mode"] = "abstain"
        return out
    member = {}
    for name, model in (bundle.get("models") or {}).items():
        p = float(model.predict_proba([row])[0])
        cal = (bundle.get("calibrators") or {}).get(name)
        if cal is not None:
            p = float(cal.transform([p])[0])
        member[name] = p
    ens, used = vote(member, bundle.get("weights") or {})
    ens_p = None if ens is None else float(ens[0])
    out = decide_row(ens_p, used, risk_off=risk_off, stale=stale, high_vol=high_vol)
    report = validation or bundle.get("validation") or {"passed": False}
    live_ok = ml_live_enabled() and bool(report.get("passed"))
    out["members"] = used
    out["live_may_open"] = bool(out["take"] and live_ok)
    out["paper_may_open"] = bool(out["take"])
    out["may_reduce_live"] = True
    if out["take"] and not live_ok:
        out["live_reason"] = "ML stays paper/shadow until ML_LIVE_ENABLED=1 and validation passes"
    return out
