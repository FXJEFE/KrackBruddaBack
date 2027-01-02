"""OHLCV gaps, lagged features, leakage, and GARCH/EWMA."""
import os, sys, tempfile, unittest
from pathlib import Path

os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kraken_cli_bot"))

from features.garch import ewma_vol, fit_garch, leverage_cap, size_multiplier
from features.lagged import assert_no_lookahead, feature_matrix
from features.ohlcv import fill_gaps_forward, gaps, parse_spot, refresh
from features.store import build_row


def bars(n=80, start=1_800_000_000, step=300, px=1.0):
    out = []
    p = px
    for i in range(n):
        p = p * (1.002 if i % 3 else 0.999)
        out.append({"ts": start + i * step, "open": p, "high": p * 1.01, "low": p * 0.99, "close": p, "volume": 1000 + i})
    return out


class CacheGaps(unittest.TestCase):
    def test_detects_and_fills_gaps(self):
        b = bars(6)
        holed = [b[0], b[1], b[4], b[5]]
        missing = gaps(holed, "5m")
        self.assertEqual(missing, [b[2]["ts"], b[3]["ts"]])
        filled = fill_gaps_forward(holed, "5m")
        self.assertEqual(len(filled), 6)
        self.assertTrue(filled[2].get("filled"))
        self.assertEqual(filled[2]["volume"], 0.0)

    def test_incremental_refresh_uses_mock_fetch(self):
        raw = {"result": {"PEPEUSD": [[1_800_000_000 + i * 300, 1, 1.1, 0.9, 1.0 + i * 0.001, 1, 100, 1] for i in range(10)], "last": 1}}
        def fetch(url, timeout=20):
            return raw
        with tempfile.TemporaryDirectory() as d:
            snap = refresh("PEPE", "5m", "spot", data=d, fetch=fetch, now=1_800_000_000 + 10 * 300 + 10)
            self.assertGreaterEqual(len(snap["raw"]), 9)
            snap2 = refresh("PEPE", "5m", "spot", data=d, fetch=fetch, now=1_800_000_000 + 10 * 300 + 10)
            self.assertEqual(len(snap2["raw"]), len(snap["raw"]))


class Leakage(unittest.TestCase):
    def test_future_mutation_does_not_change_past_features(self):
        b = bars(40)
        sent = [0.1] * 40
        whale = [-0.1] * 40
        self.assertTrue(assert_no_lookahead(b, sent, whale, mutate_from=25))
        rows = feature_matrix(b, sent, whale)
        # Row i uses sentiment from i-1, never from i.
        self.assertEqual(rows[10]["sentiment_lag1"], sent[9])
        self.assertNotEqual(rows[10]["sentiment_lag1"], 0.99)


class Garch(unittest.TestCase):
    def test_garch_or_ewma_on_synthetic_series(self):
        r = []
        vol = 0.01
        for i in range(300):
            shock = 0.02 if i % 17 == 0 else 0.004
            vol = 0.9 * vol + 0.1 * shock
            r.append(vol if i % 2 == 0 else -vol)
        fit = fit_garch(r, window=200)
        self.assertTrue(fit["ok"])
        self.assertGreater(fit["vol"], 0)
        self.assertIn(fit["method"], ("garch", "ewma"))
        self.assertGreater(ewma_vol(r), 0)

    def test_high_vol_only_reduces_size_and_leverage(self):
        self.assertLessEqual(size_multiplier(0.08, target=0.02), 1.0)
        self.assertLess(leverage_cap(10, 0.08, target=0.02), 10)
        self.assertEqual(size_multiplier(0.005, target=0.02), 1.0)

    def test_feature_row_includes_garch(self):
        with tempfile.TemporaryDirectory() as d:
            row = build_row("PEPE", bars(60), "5m", data=d, now=1_800_000_000)
            self.assertIn("garch_vol", row)
            self.assertIn("rsi", row)
            self.assertIn("sentiment_lag1", row)


if __name__ == "__main__":
    unittest.main()
