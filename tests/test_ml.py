"""Leakage, fold-scoped scaling, gating, and abstain. Uses synthetic bars."""
import os, sys, tempfile, unittest
from pathlib import Path

import numpy as np

os.environ["ML"] = "0"
os.environ["ML_OPTUNA_TRIALS"] = "2"
os.environ["ML_FOLDS"] = "3"
os.environ["ML_MIN_TRAIN"] = "30"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kraken_cli_bot"))

from features.lagged import feature_matrix
from ml.cv import walk_forward
from ml.decide import decide
from ml.ensemble import decide_row
from ml.labels import triple_barrier
from ml.models import ScaledModel, make_baseline
from ml.train import build_dataset, train_symbol
from sklearn.linear_model import LogisticRegression


def synth(n=120, start=1_800_000_000):
    bars, px = [], 1.0
    rng = np.random.default_rng(3)
    for i in range(n):
        px *= 1.0 + float(rng.normal(0.001, 0.01))
        bars.append({"ts": start + i * 300, "open": px, "high": px * 1.01, "low": px * 0.99, "close": px, "volume": 1000 + i})
    return bars


class LabelsAndCV(unittest.TestCase):
    def test_triple_barrier_uses_later_bars_only(self):
        bars = synth(20)
        bars[5]["close"] = 1.0
        bars[6]["high"] = 1.2
        bars[6]["low"] = 0.99
        label, ret, held = triple_barrier(bars, 5, vol=0.05, tp_k=1.0, sl_k=1.0, max_bars=4)
        self.assertEqual(label, 1)
        self.assertGreater(ret, 0)

    def test_walk_forward_is_ordered_and_purged(self):
        splits = walk_forward(100, n_folds=3, embargo=5, purge=5, min_train=40)
        self.assertTrue(splits)
        for train, test in splits:
            self.assertLess(max(train), min(test))
            self.assertTrue(all(i + 5 < min(test) for i in train))
            self.assertEqual(train, sorted(train))
            self.assertEqual(test, sorted(test))


class ScalingAndGate(unittest.TestCase):
    def test_scaler_fits_on_train_fold_only(self):
        bars = synth(80)
        rows = feature_matrix(bars)
        model = make_baseline()
        train, test = rows[:40], rows[40:]
        model.fit(train, [i % 2 for i in range(40)], fold_id=0)
        mean_train = model.scaler_mean().copy()
        # Transforming test rows must not refit the scaler.
        model.predict_proba(test)
        self.assertTrue(np.allclose(mean_train, model.scaler_mean()))
        other = make_baseline()
        other.fit(test, [i % 2 for i in range(len(test))], fold_id=1)
        self.assertFalse(np.allclose(mean_train, other.scaler_mean()))

    def test_abstain_unless_ensemble_and_members_clear_floors(self):
        low = decide_row(0.80, {"baseline": 0.65, "xgboost": 0.90})
        self.assertFalse(low["take"])
        mid = decide_row(0.76, {"baseline": 0.80})
        self.assertFalse(mid["take"])
        ok = decide_row(0.80, {"baseline": 0.75, "xgboost": 0.78})
        self.assertTrue(ok["take"])
        veto = decide_row(0.90, {"baseline": 0.90}, risk_off=True)
        self.assertFalse(veto["take"])
        stale = decide_row(0.90, {"baseline": 0.90}, stale=True)
        self.assertFalse(stale["take"])
        hot = decide_row(0.90, {"baseline": 0.90}, high_vol=True)
        self.assertFalse(hot["take"])

    def test_decide_abstains_without_bundle_and_live_stays_closed(self):
        with tempfile.TemporaryDirectory() as d:
            out = decide({"rsi": 50, "garch_regime": "mid"}, fused={"missing": False, "risk_off": False}, data=d)
            self.assertFalse(out["take"])
            self.assertFalse(out.get("live_may_open"))


class TrainSmoke(unittest.TestCase):
    def test_train_on_synthetic_bars_and_persist_scaler(self):
        bars = synth(140)
        with tempfile.TemporaryDirectory() as d:
            os.environ["ML_TUNE"] = "0"
            bundle = train_symbol("PEPE", data=d, bars=bars, tune=False)
            self.assertIn("baseline", bundle["models"])
            self.assertTrue(bundle["models"]["baseline"].scaler_mean() is not None)
            self.assertIn("ensemble", bundle)
            self.assertIn("abstain", bundle["ensemble"])
            pred = decide(feature_matrix(bars)[-1], fused={"missing": False, "risk_off": False}, bundle=bundle, data=d)
            self.assertIn("take", pred)
            self.assertFalse(pred.get("live_may_open"))


if __name__ == "__main__":
    unittest.main()
