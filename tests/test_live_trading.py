"""Live trading helpers: signing, leverage clamps, order building, loss-limit halts. HTTP is mocked."""
import base64, os, sys, tempfile, unittest
from pathlib import Path

os.environ["INTEL"] = "0"
os.environ["TRADE_MODE"] = "paper"
os.environ["LIVE_DRY_RUN"] = "1"
os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
os.environ["ML"] = "0"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kraken_cli_bot"))
import kraken_live as live
import live_risk as risk
import live_trader as lt

# Documented Kraken spot signing example.
DOC_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
DOC_SIGN = "4/dpxb3iT4tp/ZCVEwSnEsLxx0bqyhLpdfOpc6fn7OR8+UClSV5n9E6aSS8MPtnRfp32bAb0nmbRn6H8ndwLUQ=="
FUT_SECRET = base64.b64encode(b"futures-test-secret-bytes-32!!").decode()


class Sign(unittest.TestCase):
    def test_spot_sign_matches_kraken_docs(s):
        payload = {"nonce": "1616492376594", "ordertype": "limit", "pair": "XBTUSD", "price": 37500, "type": "buy", "volume": 1.25}
        s.assertEqual(live.spot_sign("/0/private/AddOrder", payload, DOC_SECRET), DOC_SIGN)

    def test_futures_sign_is_stable_and_hides_nothing_by_itself(s):
        a = live.futures_sign("symbol=PF_XBTUSD", "1", "/api/v3/sendorder", FUT_SECRET)
        b = live.futures_sign("symbol=PF_XBTUSD", "1", "/api/v3/sendorder", FUT_SECRET)
        s.assertEqual(a, b)
        s.assertNotEqual(a, live.futures_sign("symbol=PF_ETHUSD", "1", "/api/v3/sendorder", FUT_SECRET))

    def test_redact_strips_keys_from_errors(s):
        os.environ["KRAKEN_API_KEY"] = "PUBLICKEY123"
        os.environ["KRAKEN_API_SECRET"] = "SECRETVALUE"
        try: s.assertNotIn("SECRETVALUE", live.redact("failed SECRETVALUE PUBLICKEY123"))
        finally:
            del os.environ["KRAKEN_API_KEY"]; del os.environ["KRAKEN_API_SECRET"]


class Leverage(unittest.TestCase):
    def test_futures_clamp_to_contract_and_global_cap(s):
        btc = {"marginLevels": [{"initialMargin": 0.01}]}   # 100x reported
        ray = {"marginLevels": [{"initialMargin": 0.05}]}   # 20x reported
        s.assertEqual(live.perp_max_leverage(btc, cap=50), 50)
        s.assertEqual(live.perp_max_leverage(ray, cap=50), 20)
        s.assertEqual(live.clamp_leverage(50, live.perp_max_leverage(ray), cap=50), 20)
        s.assertEqual(live.clamp_leverage(80, 50, cap=50), 50)

    def test_spot_margin_uses_pair_levels(s):
        s.assertEqual(live.clamp_leverage(50, [2, 3, 4, 5], cap=50), 5)
        s.assertEqual(live.clamp_leverage(3, [2, 3, 4, 5], cap=50), 3)
        s.assertEqual(live.clamp_leverage(2, [], cap=50), 1)

    def test_prefer_perp_when_leverage_requested(s):
        pairs = {"PEPEUSD": {"altname": "PEPEUSD", "wsname": "PEPE/USD", "status": "online", "leverage_buy": [2, 3, 4, 5]}}
        inst = [{"symbol": "PF_PEPEUSD", "tradeable": True, "isExpired": False, "marginLevels": [{"initialMargin": 0.02}]}]
        pick = live.map_product("PEPE", pairs, inst, leverage=10, prefer_perp=True)
        s.assertEqual(pick["product"], "perp")
        s.assertEqual(pick["max_leverage"], 50)
        spot = live.map_product("PEPE", pairs, inst, leverage=1, prefer_perp=True)
        s.assertEqual(spot["product"], "spot")

    def test_ava_is_not_mapped_to_avax_perp(s):
        inst = [{"symbol": "PF_AVAXUSD", "tradeable": True, "marginLevels": [{"initialMargin": 0.02}]}]
        s.assertIsNone(live.perp_for(inst, "AVA"))


class Orders(unittest.TestCase):
    def test_spot_order_validate_and_reduce_only(s):
        o = live.build_spot_order("PEPEUSD", "sell", 10, 1.2, leverage=3, validate=True, reduce_only=True)
        s.assertEqual(o["validate"], "true")
        s.assertEqual(o["reduce_only"], "true")
        s.assertEqual(o["leverage"], "3")
        s.assertEqual(o["ordertype"], "limit")

    def test_futures_order_reduce_only(s):
        o = live.build_futures_order("PF_PEPEUSD", "sell", 100, 0.01, reduce_only=True, leverage=5)
        s.assertEqual(o["reduceOnly"], "true")
        s.assertEqual(o["orderType"], "lmt")

    def test_cfd_is_unavailable(s):
        s.assertFalse(live.CFD_AVAILABLE)
        with s.assertRaisesRegex(live.LiveError, "does not offer CFDs"):
            live.cfd_order("PEPE", 1)

    def test_dry_run_spot_without_keys_does_not_send(s):
        calls = []
        def fetch(*a, **k):
            calls.append(a); raise AssertionError("should not send")
        client = live.KrakenLive(fetch=fetch, dry_run=True)
        out = client.add_spot(live.build_spot_order("PEPEUSD", "buy", 1, 1))
        s.assertFalse(out["sent"])
        s.assertEqual(calls, [])

    def test_mocked_validate_addorder(s):
        seen = {}
        def fetch(url, data=None, headers=None, method=None, timeout=20):
            seen["url"] = url; seen["data"] = data; seen["headers"] = headers
            return {"error": [], "result": {"descr": {"order": "validated"}}}
        os.environ["KRAKEN_API_KEY"] = "pub"
        os.environ["KRAKEN_API_SECRET"] = DOC_SECRET
        try:
            client = live.KrakenLive(fetch=fetch, dry_run=True, now=lambda: 1616492376.594)
            out = client.add_spot(live.build_spot_order("XBTUSD", "buy", 1.25, 37500))
            s.assertTrue(out["dry_run"])
            s.assertEqual(seen["data"]["validate"], "true")
            s.assertIn("API-Sign", seen["headers"])
            s.assertNotIn(DOC_SECRET, str(seen))
        finally:
            del os.environ["KRAKEN_API_KEY"]; del os.environ["KRAKEN_API_SECRET"]


class Risk(unittest.TestCase):
    def test_daily_and_peak_halts(s):
        s.assertIn("daily", risk.halt_reason(95, 100, 100, daily_limit=0.045, peak_limit=0.5))
        s.assertIn("peak", risk.halt_reason(89, 100, 100, daily_limit=0.5, peak_limit=0.10))
        s.assertIsNone(risk.halt_reason(99, 100, 100, daily_limit=0.045, peak_limit=0.10))
        s.assertIn("kill", risk.halt_reason(100, 100, 100, killed=True))

    def test_liquidation_and_margin_block(s):
        ok, why = risk.allow_open(1000, 1000, 1000, 1.0, 0.97, 50, 1000, min_liq=0.08)
        s.assertFalse(ok)
        s.assertTrue("liquidation" in why or "stop" in why)
        ok, why = risk.allow_open(1000, 1000, 1000, 1.0, 0.97, 2, 0)
        s.assertFalse(ok)
        s.assertIn("margin", why)

    def test_adaptive_size_shrinks_to_free_margin(s):
        qty, err = risk.adaptive_size(1000, 1.0, 0.97, 2, available_margin=5, risk=0.0075)
        s.assertIsNone(err)
        s.assertGreater(qty, 0)
        s.assertLessEqual(qty * 1.0 / 2, 5 + 1e-9)


class Journal(unittest.TestCase):
    def test_live_row_is_tagged(s):
        with tempfile.TemporaryDirectory() as d:
            class FakeClient:
                dry_run = True
                fetch = staticmethod(lambda *a, **k: {})
                def add_spot(self, order): return {"dry_run": True, "sent": False, "order": order}
                def add_futures(self, order): return {"dry_run": True, "sent": False, "order": order}
                def spot_balance(self): return {"ZUSD": "1000"}
            bot = lt.LiveTrader(d, say=lambda *a: None, client=FakeClient(), leverage=2)
            bot.pairs = {"PEPEUSD": {"altname": "PEPEUSD", "wsname": "PEPE/USD", "status": "online", "leverage_buy": [2, 3]}}
            bot.instruments = []
            bot.available_margin = lambda: 1000
            bot.place("PEPE", {"kind": "breakout", "ask": 1.0, "stop": 0.9, "target": 1.2, "gap": None, "intel": None})
            row = bot.db.execute("select mode, product, leverage from trades").fetchone()
            s.assertEqual(row["mode"], "live")
            s.assertEqual(row["product"], "margin")
            s.assertEqual(row["leverage"], 2)
            bot.db.close()


if __name__ == "__main__":
    unittest.main()
