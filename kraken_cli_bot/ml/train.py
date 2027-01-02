#!/usr/bin/env python3
"""Train, evaluate, and predict. Paper/shadow only unless the validation gate passes."""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from features.lagged import feature_matrix
from features.ohlcv import connect as ohlc_db, fill_gaps_forward, load_bars
from ml.cv import walk_forward
from ml.decide import decide
from ml.ensemble import fit_calibrators, vote, weights_from_oos
from ml.metrics import trade_stats
from ml.models import load_bundle, save_bundle, zoo
from ml.tune import tune_model
from ml.labels import triple_barrier
from signals.config import DATA, data_dir
from signals.gate import validation_report


def _bars(symbol, data, timeframe="5m"):
    db = ohlc_db(data)
    bars = fill_gaps_forward(load_bars(db, symbol, "spot", timeframe), timeframe)
    db.close()
    return bars


def build_dataset(symbol, data=None, timeframe="5m", bars=None, sentiment=None, whale=None):
    data = data_dir(data or DATA)
    bars = bars if bars is not None else _bars(symbol, data, timeframe)
    rows = feature_matrix(bars, sentiment, whale)
    xs, ys, rets, idx = [], [], [], []
    for i, row in enumerate(rows):
        vol = row.get("roll_std") or 0.02
        label, ret, _ = triple_barrier(bars, i, vol)
        if label is None:
            continue
        xs.append(row); ys.append(label); rets.append(ret); idx.append(i)
    return bars, xs, ys, rets


def _oof(models, rows, y, rets):
    splits = walk_forward(len(rows))
    oof = {m.name: np.full(len(rows), np.nan) for m in models}
    for fold, (train_idx, test_idx) in enumerate(splits):
        train_rows = [rows[i] for i in train_idx]
        train_y = [y[i] for i in train_idx]
        test_rows = [rows[i] for i in test_idx]
        for proto in models:
            fresh = proto.__class__(**{}) if proto.name == "lstm" else None
            # Refit a clone by reconstructing from zoo with same name.
            clone = _clone(proto)
            if clone is None:
                continue
            clone.fit(train_rows, train_y, fold_id=fold)
            pred = clone.predict_proba(test_rows)
            for j, i in enumerate(test_idx):
                oof[proto.name][i] = pred[j]
    return oof, splits


def _clone(model):
    from ml.models import LSTMWrap, make_baseline, make_catboost, make_lgbm, make_xgb
    if model.name == "baseline":
        return make_baseline()
    if model.name == "xgboost":
        return make_xgb()
    if model.name == "lightgbm":
        return make_lgbm()
    if model.name == "catboost":
        return make_catboost()
    if model.name == "lstm":
        return LSTMWrap()
    return None


def train_symbol(symbol, data=None, timeframe="5m", bars=None, tune=True):
    data = data_dir(data or DATA)
    bars, rows, y, rets = build_dataset(symbol, data, timeframe, bars=bars)
    if len(rows) < 50:
        raise RuntimeError(f"need more labeled bars for {symbol}, have {len(rows)}")
    params = {}
    if tune:
        for name in ("xgboost", "lightgbm", "catboost"):
            params[name] = tune_model(name, rows, y, rets)
    models = zoo(params)
    oof, splits = _oof(models, rows, y, rets)
    stats = {}
    for name, p in oof.items():
        mask = np.isfinite(p)
        if mask.sum() < 5:
            continue
        take = p[mask] >= 0.70
        stats[name] = trade_stats(np.asarray(y)[mask], np.asarray(rets)[mask], take)
    weights, kept = weights_from_oos(stats)
    # Fit calibrators on OOF predictions.
    oof_kept = {n: oof[n][np.isfinite(oof[n])] for n in weights if n in oof}
    y_kept = {n: np.asarray(y)[np.isfinite(oof[n])] for n in weights if n in oof}
    calibrators = {}
    for n, p in oof_kept.items():
        from ml.calibrate import Calibrator
        calibrators[n] = Calibrator().fit(p, y_kept[n])
    fitted = {}
    for proto in models:
        if proto.name not in weights:
            continue
        clone = _clone(proto)
        clone.fit(rows, y, fold_id="full")
        fitted[proto.name] = clone
    # Ensemble OOS report
    member = {n: oof[n] for n in weights if n in oof}
    # Align
    mask = np.ones(len(rows), dtype=bool)
    for n in member:
        mask &= np.isfinite(member[n])
    ens_stats = {"n": 0, "taken": 0, "precision": None, "expectancy": None, "max_drawdown": 0.0, "abstain": 1.0}
    if mask.any() and weights:
        stacked = {n: member[n][mask] for n in member}
        ens, used = vote(stacked, weights)
        take = []
        for i in range(mask.sum()):
            d = decide_row_safe(ens[i], {n: used[n][i] for n in used})
            take.append(d)
        ens_stats = trade_stats(np.asarray(y)[mask], np.asarray(rets)[mask], take)
    paper = [{"r": rets[i], "signal_used": True} for i in range(len(rets))]
    base = [{"r": rets[i], "signal_used": True} for i in range(len(rets))]
    report = validation_report(paper, baseline=base)
    bundle = {
        "symbol": symbol, "models": fitted, "weights": weights, "calibrators": calibrators,
        "oos": stats, "ensemble": ens_stats, "baseline": stats.get("baseline"),
        "kept": list(kept), "params": params, "validation": report, "n": len(rows),
    }
    save_bundle(bundle, data)
    return bundle


def decide_row_safe(ens_p, member_p):
    from ml.ensemble import decide_row
    return decide_row(float(ens_p), {k: float(v) for k, v in member_p.items()})["take"]


def eval_bundle(data=None):
    bundle = load_bundle(data)
    if not bundle:
        return {"error": "no trained bundle"}
    return {
        "symbol": bundle.get("symbol"),
        "oos": bundle.get("oos"),
        "ensemble": bundle.get("ensemble"),
        "baseline": bundle.get("baseline"),
        "weights": bundle.get("weights"),
        "kept": bundle.get("kept"),
        "validation": bundle.get("validation"),
    }


def predict_symbol(symbol, data=None, row=None, fused=None):
    data = data_dir(data or DATA)
    if row is None:
        from features.store import load_latest
        row = load_latest(symbol, data=data)
    return decide(row, fused=fused, data=data)


def print_eval(report):
    print(json.dumps(report, indent=2, default=str))


def main(argv=None):
    argv = list(argv or sys.argv[1:])
    if not argv:
        print("use: ml train SYMBOL | ml eval | ml predict SYMBOL")
        return 1
    cmd = argv[0]
    if cmd == "train":
        if len(argv) < 2:
            print("use: ml train SYMBOL"); return 1
        bundle = train_symbol(argv[1].upper())
        print_eval(eval_bundle())
        return 0
    if cmd == "eval":
        print_eval(eval_bundle())
        return 0
    if cmd == "predict":
        if len(argv) < 2:
            print("use: ml predict SYMBOL"); return 1
        print_eval(predict_symbol(argv[1].upper()))
        return 0
    print("use: ml train SYMBOL | ml eval | ml predict SYMBOL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
