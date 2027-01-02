"""Collectors, fusion, freshness, bot detection, pump-dump, and live gating. HTTP is mocked."""
import os, sys, tempfile, time, unittest
from pathlib import Path

os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
os.environ["ML"] = "0"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kraken_cli_bot"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes_http import FakeHttp
from signals import dexscreener, fourchan, kraken_flow, reddit, solana_whales, telegram, whale_alert, x_api
from signals.freshness import apply, is_fresh
from signals.fusion import fuse, pump_dump
from signals.gate import live_decision, validation_report
from signals.models import missing, present
from signals.textfeat import bot_shill_flags, lexicon_score, shill_ratio

NOW = 1_800_000_000.0


class TextAndBots(unittest.TestCase):
    def test_lexicon_and_emoji(self):
        self.assertGreater(lexicon_score("bullish breakout 🚀"), 0)
        self.assertLess(lexicon_score("rug dump 💀"), 0)

    def test_bot_detection_flags_duplicates_new_accounts_bursts_and_replies(self):
        posts = []
        for i in range(6):
            posts.append({"text": "BUY FARTCOIN NOW", "author": "bot1", "created_at": NOW + i,
                          "account_created": NOW - 86400, "is_reply": True})
        flags = bot_shill_flags(posts, NOW)
        self.assertGreaterEqual(flags["duplicate_text"], 3)
        self.assertGreaterEqual(flags["new_accounts"], 1)
        self.assertGreaterEqual(flags["burst_posting"], 1)
        self.assertGreaterEqual(flags["reply_spam"], 1)
        self.assertGreater(shill_ratio(flags), 0.4)


class Collectors(unittest.TestCase):
    def tearDown(self):
        for k in ("X_BEARER_TOKEN", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "TELEGRAM_BOT_TOKEN",
                  "TELEGRAM_CHANNEL_IDS", "WHALE_ALERT_API_KEY", "HELIUS_API_KEY", "BIRDEYE_API_KEY", "SOLANA_RPC_URL"):
            os.environ.pop(k, None)

    def test_x_disabled_without_token(self):
        r = x_api.collect("FARTCOIN", FakeHttp(), now=NOW)
        self.assertTrue(r.missing)
        self.assertFalse(r.enabled)
        self.assertIsNone(r.score)

    def test_x_search_features(self):
        os.environ["X_BEARER_TOKEN"] = "test-bearer"
        payload = {
            "data": [
                {"id": "1", "text": "FARTCOIN looking bullish 🚀", "author_id": "u1", "created_at": "2027-01-15T00:00:00.000Z",
                 "public_metrics": {"like_count": 10, "reply_count": 1, "retweet_count": 2}},
                {"id": "2", "text": "still holding FARTCOIN", "author_id": "u2", "created_at": "2027-01-15T00:01:00.000Z",
                 "public_metrics": {"like_count": 3, "reply_count": 0, "retweet_count": 0}},
            ],
            "includes": {"users": [
                {"id": "u1", "username": "kolguy", "created_at": "2020-01-01T00:00:00.000Z", "verified": True,
                 "public_metrics": {"followers_count": 50000}},
                {"id": "u2", "username": "normie", "created_at": "2024-01-01T00:00:00.000Z", "verified": False,
                 "public_metrics": {"followers_count": 200}},
            ]},
        }
        r = x_api.collect("FARTCOIN", FakeHttp({"search/recent": payload}), now=NOW, history=[1, 1, 2, 2], kol=["kolguy"])
        self.assertFalse(r.missing)
        self.assertIsNotNone(r.score)
        self.assertEqual(r.features["unique_authors"], 2)
        self.assertEqual(r.features["kol_hits"], 1)
        self.assertIn("mention_velocity_z", r.features)

    def test_reddit_needs_oauth_and_reads_posts(self):
        r = reddit.collect("PUMP", FakeHttp(), now=NOW)
        self.assertFalse(r.enabled)
        os.environ["REDDIT_CLIENT_ID"] = "id"
        os.environ["REDDIT_CLIENT_SECRET"] = "secret"
        http = FakeHttp({
            "access_token": {"access_token": "tok"},
            "/search": {"data": {"children": [{"data": {"title": "PUMP breakout", "selftext": "bullish", "author": "a",
                                                       "created_utc": NOW, "score": 12, "num_comments": 3}}]}},
        })
        got = reddit.collect("PUMP", http, now=NOW, subs=("memecoins",))
        self.assertFalse(got.missing)
        self.assertGreater(got.features["mention_count"], 0)

    def test_fourchan_catalog_and_thread(self):
        catalog = [{"page": 1, "threads": [{"no": 11, "sub": "FARTCOIN thread", "com": "buy fartcoin", "time": NOW}]}]
        thread = {"posts": [{"no": 11, "com": "op"}, {"no": 12, "com": "FARTCOIN mooning", "time": NOW, "id": "abc"}]}
        r = fourchan.collect("FARTCOIN", FakeHttp({"catalog.json": catalog, "thread/11.json": thread}), now=NOW)
        self.assertFalse(r.missing)
        self.assertGreaterEqual(r.features["mention_count"], 1)

    def test_telegram_stub_without_credentials(self):
        r = telegram.collect("RAY", FakeHttp(), now=NOW)
        self.assertTrue(r.missing)
        self.assertFalse(r.enabled)

    def test_telegram_reads_channel_posts_when_configured(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "tok"
        os.environ["TELEGRAM_CHANNEL_IDS"] = "memeboard"
        payload = {"ok": True, "result": [{"channel_post": {"text": "RAY looking strong", "date": NOW,
                                                            "chat": {"username": "memeboard", "id": -1}}}]}
        r = telegram.collect("RAY", FakeHttp({"getUpdates": payload}), now=NOW)
        self.assertFalse(r.missing)

    def test_dexscreener_public(self):
        payload = {"pairs": [{"pairAddress": "p", "dexId": "raydium", "liquidity": {"usd": 400000},
                              "volume": {"h1": 90000}, "priceChange": {"h1": 4.0},
                              "txns": {"h1": {"buys": 40, "sells": 10}},
                              "baseToken": {"symbol": "FARTCOIN", "address": "mint"}}]}
        r = dexscreener.collect("FARTCOIN", FakeHttp({"dexscreener.com": payload}), now=NOW)
        self.assertFalse(r.missing)
        self.assertGreater(r.score, 0)

    def test_whale_alert_needs_key(self):
        r = whale_alert.collect("FARTCOIN", FakeHttp(), now=NOW)
        self.assertFalse(r.enabled)
        os.environ["WHALE_ALERT_API_KEY"] = "k"
        payload = {"result": "success", "transactions": [
            {"amount_usd": 800000, "from": {"owner_type": "unknown"}, "to": {"owner_type": "exchange"}},
        ]}
        got = whale_alert.collect("FARTCOIN", FakeHttp({"whale-alert.io": payload}), now=NOW)
        self.assertFalse(got.missing)
        self.assertLess(got.score, 0)
        self.assertGreater(got.features["exchange_inflow_usd"], 0)

    def test_solana_disabled_without_rpc(self):
        r = solana_whales.collect("FARTCOIN", FakeHttp(), now=NOW)
        self.assertFalse(r.enabled)

    def test_kraken_book_and_futures(self):
        depth = {"error": [], "result": {"FARTCOINUSD": {"bids": [["1.0", "10000", 0]], "asks": [["1.01", "2000", 0]]}}}
        trades = {"error": [], "result": {"FARTCOINUSD": [["1.0", "8000", NOW, "b", "l", "", 1]], "last": "1"}}
        book = kraken_flow.collect_book("FARTCOIN", FakeHttp({"Depth": depth, "Trades": trades}), now=NOW, large_usd=1000)
        self.assertFalse(book.missing)
        self.assertGreater(book.features["imbalance"], 0)
        fut = {"tickers": [{"symbol": "PF_FARTCOINUSD", "fundingRate": 0.0002, "openInterest": 1000, "markPrice": 1.0}]}
        fr = kraken_flow.collect_futures("FARTCOIN", FakeHttp({"tickers": fut}), now=NOW, prev_oi=800)
        self.assertFalse(fr.missing)
        self.assertEqual(fr.features["open_interest"], 1000)


class FusionFreshGate(unittest.TestCase):
    def test_missing_is_not_zero(self):
        fused = fuse("PEPE", [missing("x", "sentiment", "PEPE"), missing("kraken_book", "whale", "PEPE")], NOW)
        self.assertTrue(fused["missing"])
        self.assertIsNone(fused["sentiment"])
        self.assertIsNone(fused["whale"])

    def test_fusion_weights_available_sources(self):
        a = present("x", "sentiment", "PEPE", 0.8, NOW, confidence=0.9)
        b = present("reddit", "sentiment", "PEPE", 0.2, NOW, confidence=0.3)
        c = present("kraken_book", "whale", "PEPE", -0.4, NOW, confidence=0.6)
        fused = fuse("PEPE", [a, b, c], NOW)
        self.assertFalse(fused["missing"])
        self.assertGreater(fused["sentiment"], 0.5)
        self.assertAlmostEqual(fused["whale"], -0.4)

    def test_stale_reading_becomes_missing(self):
        r = present("x", "sentiment", "PEPE", 0.5, NOW - 20_000, confidence=0.8)
        apply(r, NOW, max_age=14400)
        self.assertTrue(r.missing)
        self.assertIsNone(r.score)
        self.assertFalse(is_fresh(NOW + 120, NOW))

    def test_pump_dump_flag(self):
        social = present("x", "sentiment", "PEPE", 0.9, NOW, confidence=0.8,
                         features={"mention_velocity_z": 3.2, "shill_ratio": 0.7})
        whale = present("whale_alert", "whale", "PEPE", -0.8, NOW, confidence=0.7,
                        features={"exchange_inflow_usd": 900000})
        flag, reasons = pump_dump([social, whale])
        self.assertTrue(flag)
        self.assertTrue(reasons)
        fused = fuse("PEPE", [social, whale], NOW)
        self.assertTrue(fused["risk_off"])

    def test_live_gating_default_off_and_risk_off_blocks(self):
        os.environ.pop("SIGNALS_LIVE_ENABLED", None)
        fused = {"missing": False, "risk_off": False, "sentiment": 0.4}
        report = {"passed": True, "reasons": []}
        d = live_decision(fused, report)
        self.assertEqual(d["action"], "shadow")
        self.assertFalse(d["may_increase_exposure"])
        os.environ["SIGNALS_LIVE_ENABLED"] = "1"
        try:
            d2 = live_decision(fused, {"passed": False, "reasons": ["need trades"]})
            self.assertEqual(d2["action"], "shadow")
            d3 = live_decision(fused, report)
            self.assertEqual(d3["action"], "allow")
            d4 = live_decision({"risk_off": True, "risk_reasons": ["spike"], "missing": False}, report)
            self.assertEqual(d4["action"], "block")
        finally:
            os.environ.pop("SIGNALS_LIVE_ENABLED", None)

    def test_validation_requires_min_trades_and_beats_baseline(self):
        weak = [{"r": 0.1, "signal_used": True}] * 5
        base = [{"r": 0.2, "signal_used": False}] * 40
        bad = validation_report(weak, baseline=base, min_trades=30, min_hit=0.5, min_expectancy=0.0)
        self.assertFalse(bad["passed"])
        good_sig = [{"r": 0.4, "signal_used": True}] * 30
        good_base = [{"r": 0.1, "signal_used": False}] * 30
        ok = validation_report(good_sig, baseline=good_base, min_trades=30, min_hit=0.5, min_expectancy=0.0)
        self.assertTrue(ok["passed"])


class FuturesAlias(unittest.TestCase):
    def test_prefers_api_names_and_redacts_both(self):
        import kraken_live as live
        keys = ("KRAKEN_FUTURES_KEY", "KRAKEN_FUTURES_SECRET", "KRAKEN_FUTURES_API_KEY", "KRAKEN_FUTURES_API_SECRET")
        old = {k: os.environ.get(k) for k in keys}
        try:
            os.environ["KRAKEN_FUTURES_KEY"] = "legacy-key"
            os.environ["KRAKEN_FUTURES_SECRET"] = "legacy-secret"
            os.environ["KRAKEN_FUTURES_API_KEY"] = "api-key"
            os.environ["KRAKEN_FUTURES_API_SECRET"] = "api-secret"
            got = live.keys()
            self.assertEqual(got["fut_key"], "api-key")
            self.assertEqual(got["fut_secret"], "api-secret")
            red = live.redact("api-key api-secret legacy-key legacy-secret")
            self.assertNotIn("api-key", red)
            self.assertNotIn("legacy-secret", red)
            del os.environ["KRAKEN_FUTURES_API_KEY"]
            del os.environ["KRAKEN_FUTURES_API_SECRET"]
            got = live.keys()
            self.assertEqual(got["fut_key"], "legacy-key")
            self.assertEqual(got["fut_secret"], "legacy-secret")
        finally:
            for k, v in old.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
