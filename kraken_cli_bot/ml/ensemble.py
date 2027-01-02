"""Soft-voting ensemble weighted by OOS results. Members that lose to baseline are dropped."""
import numpy as np

from ml.calibrate import Calibrator
from ml.metrics import beats_baseline, trade_stats
from signals.config import env_float


ENSEMBLE_MIN = 0.77
MEMBER_FLOOR = 0.70


def weights_from_oos(stats_by_name, baseline_name="baseline"):
    base = stats_by_name.get(baseline_name) or {}
    kept = {}
    for name, st in stats_by_name.items():
        if name == baseline_name:
            kept[name] = st
            continue
        if beats_baseline(st, base):
            kept[name] = st
    raw = {}
    for name, st in kept.items():
        raw[name] = max(0.01, (st.get("precision") or 0) + max(st.get("expectancy") or 0, 0))
    total = sum(raw.values()) or 1.0
    return {k: v / total for k, v in raw.items()}, kept


def vote(member_proba, weights):
    names = [n for n in weights if n in member_proba]
    if not names:
        return None, {}
    w = np.array([weights[n] for n in names], dtype=float)
    p = np.vstack([np.asarray(member_proba[n], dtype=float) for n in names])
    ens = (w[:, None] * p).sum(axis=0) / w.sum()
    return ens, {n: member_proba[n] for n in names}


def decide_row(ens_p, member_p, risk_off=False, stale=False, high_vol=False,
               ens_min=None, floor=None):
    ens_min = env_float("ML_ENSEMBLE_MIN", ENSEMBLE_MIN) if ens_min is None else ens_min
    floor = env_float("ML_MEMBER_FLOOR", MEMBER_FLOOR) if floor is None else floor
    if risk_off or stale or high_vol:
        return {"take": False, "reason": "risk-off veto", "confidence": ens_p}
    if ens_p is None:
        return {"take": False, "reason": "no ensemble score", "confidence": None}
    if ens_p < ens_min:
        return {"take": False, "reason": f"ensemble {ens_p:.3f} below {ens_min}", "confidence": ens_p}
    for name, p in (member_p or {}).items():
        if p < floor:
            return {"take": False, "reason": f"{name} {p:.3f} below floor {floor}", "confidence": ens_p}
    return {"take": True, "reason": "calibrated ensemble cleared the gate", "confidence": ens_p}


def fit_calibrators(oof_proba, y):
    cals = {}
    for name, p in oof_proba.items():
        cals[name] = Calibrator().fit(p, y)
    return cals
