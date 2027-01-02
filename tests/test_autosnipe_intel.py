"""AutoSnipe parser, Kraken mapping, and the scoring flag. Uses a recorded trending fixture."""
import json, os, sys, tempfile, unittest
from pathlib import Path

os.environ["INTEL"] = "0"
os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
os.environ["ML"] = "0"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kraken_cli_bot"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autosnipe_intel as intel
from test_meme_sniper import Fake, UP, bars, T0, m

FIX = json.loads((ROOT / "tests" / "fixtures" / "autosnipe_trending_top_24h.json").read_text())
PAIRS = {c + "/USD": {"status": "online"} for c in "BTC PEPE WIF DOGE USELESS FARTCOIN PUMP RAY WOJAK".split()}


class Parser(unittest.TestCase):
    def setUp(s):
        s.snap = intel.parse_pairs(FIX)

    def test_reads_every_recorded_token(s):
        s.assertEqual(len(s.snap["tokens"]), 8)
        s.assertEqual(s.snap["room"], "top_24h")
        s.assertEqual(s.snap["sol_price"], 58.85)

    def test_rank_follows_autosnipe_index(s):
        ranks = [t["rank_index"] for t in s.snap["tokens"]]
        s.assertEqual(ranks, sorted(ranks))
        s.assertEqual([t["rank"] for t in s.snap["tokens"]], list(range(1, 9)))
        s.assertEqual(s.snap["tokens"][0]["symbol"], "DADDY")

    def test_captures_useful_fields(s):
        t = next(x for x in s.snap["tokens"] if x["symbol"] == "FARTCOIN")
        for k in ("name", "chain", "token_address", "pair_address", "price", "volume", "liquidity", "market_cap",
                  "holders", "age_seconds", "rank", "has_social", "mint_authority", "freeze_authority", "lp_burn",
                  "chain_scam", "momentum", "buys", "sells"):
            s.assertIn(k, t)
        s.assertEqual(t["chain"], "solana")
        s.assertTrue(t["token_address"])
        s.assertGreater(t["price"], 0)
        s.assertGreater(t["holders"], 0)
        s.assertIsNotNone(t["market_cap"])
        s.assertEqual(t["symbol"], "FARTCOIN")  # recorded symbol had a trailing space

    def test_safety_and_social_flags(s):
        d = next(x for x in s.snap["tokens"] if x["symbol"] == "DINAR")
        s.assertEqual(d["mint_authority"], 1)
        s.assertEqual(d["freeze_authority"], 1)
        daddy = next(x for x in s.snap["tokens"] if x["symbol"] == "DADDY")
        s.assertTrue(daddy["has_social"])
        s.assertTrue(daddy["twitter"] or daddy["telegram"])


class Mapping(unittest.TestCase):
    def test_only_kraken_usd_pairs_are_listed(s):
        mapped = intel.map_to_kraken(intel.parse_pairs(FIX)["tokens"], PAIRS)
        listed = sorted(t["symbol"] for t in mapped if t["kraken_listed"])
        s.assertEqual(listed, ["FARTCOIN", "PUMP", "RAY", "USELESS", "WOJAK"])
        s.assertTrue(all(t["kraken_pair"].endswith("/USD") for t in mapped if t["kraken_listed"]))
        s.assertIsNone(next(t["kraken_pair"] for t in mapped if t["symbol"] == "DADDY"))

    def test_doge_alias(s):
        bases = intel.kraken_usd_bases({"XDG/USD": {"status": "online"}, "XBT/USD": {"status": "online"}})
        s.assertEqual(bases, {"DOGE", "BTC"})

    def test_offline_pair_is_left_out(s):
        mapped = intel.map_to_kraken([{"symbol": "PEPE"}], {"PEPE/USD": {"status": "offline"}})
        s.assertFalse(mapped[0]["kraken_listed"])


class FakeIntel:
    def __init__(s, snap): s.snap, s.n = snap, 0
    def __call__(s, force=False):
        s.n += 1
        return s.snap, None


class WatchAndScore(unittest.TestCase):
    def setUp(s):
        s.t = T0 + 5
        s.f = Fake(coins=("BTC", "PEPE", "WIF", "DOGE", "FARTCOIN", "USELESS"))
        s.d = tempfile.TemporaryDirectory(); s.out = []
        snap = intel.parse_pairs(FIX)
        snap["fetched_at"] = s.t
        for tok in snap["tokens"]:
            tok["last_updated"] = s.t * 1000
        snap["tokens"] = intel.map_to_kraken(snap["tokens"], {c + "/USD": {"status": "online"} for c in s.f.coins})
        s.snap = snap
        s.old = m.KILL; m.KILL = Path(s.d.name) / "none"

    def tearDown(s):
        s.bot.db.close(); s.d.cleanup(); m.KILL = s.old

    def make(s, **rules):
        s.bot = m.Sniper(s.f, lambda: s.t, lambda c: None, 0, s.d.name, lambda *a: s.out.append(" ".join(map(str, a))),
                         rules=dict(intel=1, **rules), intel_load=FakeIntel(s.snap))
        s.bot.pairs(); return s.bot

    def hot(s, c="PEPE"):
        s.f.b[c] = bars(last=UP, end=s.t // 300 * 300); s.f.px[c] = 1.02

    def test_trending_kraken_coins_join_the_watch_list(s):
        bot = s.make()
        coins = bot.coins()
        s.assertIn("FARTCOIN", coins)
        s.assertIn("USELESS", coins)
        s.assertNotIn("DADDY", coins)
        s.assertIn("PEPE", coins)

    def test_stale_intel_leaves_the_watch_list(s):
        bot = s.make(intel_ttl=10)
        s.assertIn("USELESS", bot.coins())
        s.t += 30
        bot.load_intel()
        s.assertNotIn("USELESS", bot.coins())

    def test_score_flag_off_ignores_trending_filter(s):
        bot = s.make(intel_score=0, intel_filter=1)
        s.hot("PEPE"); bot.step()
        s.assertEqual([t["coin"] for t in bot.open()], ["PEPE"])

    def test_filter_flag_skips_coins_that_are_not_trending(s):
        bot = s.make(intel_score=1, intel_filter=1)
        s.hot("PEPE"); bot.step()
        s.assertEqual(bot.open(), [])
        s.assertTrue(any("trending" in x for x in s.out))

    def test_filter_flag_allows_a_trending_kraken_coin(s):
        bot = s.make(intel_score=1, intel_filter=1)
        s.hot("FARTCOIN"); bot.step()
        s.assertEqual([t["coin"] for t in bot.open()], ["FARTCOIN"])
        row = bot.db.execute("select intel from trades").fetchone()
        saved = json.loads(row["intel"])
        s.assertEqual(saved["symbol"], "FARTCOIN")
        s.assertTrue(saved["kraken_pair"].endswith("/USD"))
        s.assertIn("rank", saved)
        s.assertIn("snapshot_age_sec", saved)

    def test_boost_lowers_the_volume_bar_for_a_top_trend(s):
        bot = s.make(intel_score=1, intel_filter=0)
        weak = dict(UP, volume=2800.)  # 2.8x, below the normal 3.0x rule
        s.f.b["FARTCOIN"] = bars(last=weak, end=s.t // 300 * 300); s.f.px["FARTCOIN"] = 1.02
        s.f.b["PEPE"] = bars(last=weak, end=s.t // 300 * 300); s.f.px["PEPE"] = 1.02
        bot.step()
        opened = [t["coin"] for t in bot.open()]
        s.assertIn("FARTCOIN", opened)
        s.assertNotIn("PEPE", opened)

    def test_intel_failure_does_not_stop_the_bot(s):
        def boom(force=False): raise RuntimeError("down")
        s.bot = m.Sniper(s.f, lambda: s.t, lambda c: None, 0, s.d.name, lambda *a: s.out.append(" ".join(map(str, a))),
                         rules={"intel": 1}, intel_load=boom)
        s.bot.pairs(); s.hot(); s.bot.step()
        s.assertEqual([t["coin"] for t in s.bot.open()], ["PEPE"])


class Freshness(unittest.TestCase):
    def test_stale_rows_are_dropped(s):
        now = 1_800_000_000
        snap = {"fetched_at": now, "tokens": [
            {"symbol": "OLD", "last_updated": (now - 20_000) * 1000},
            {"symbol": "NEW", "last_updated": (now - 60) * 1000},
        ]}
        out = intel.apply_freshness(snap, now, max_age=14400)
        s.assertEqual([t["symbol"] for t in out["tokens"]], ["NEW"])
        s.assertEqual(out["dropped"], 1)
        s.assertFalse(out["missing"])

    def test_future_timestamps_are_rejected(s):
        now = 1_800_000_000
        snap = {"fetched_at": now, "tokens": [
            {"symbol": "FUTURE", "last_updated": (now + 120) * 1000},
            {"symbol": "OK", "last_updated": (now + 30) * 1000},
        ]}
        out = intel.apply_freshness(snap, now, max_age=14400)
        s.assertEqual([t["symbol"] for t in out["tokens"]], ["OK"])

    def test_missing_last_updated_uses_snapshot_time(s):
        now = 1_800_000_000
        snap = {"fetched_at": now - 100, "tokens": [{"symbol": "NOS"}]}
        out = intel.apply_freshness(snap, now, max_age=14400)
        s.assertEqual(out["fresh"], 1)
        old = {"fetched_at": now - 20_000, "tokens": [{"symbol": "NOS"}]}
        s.assertTrue(intel.apply_freshness(old, now, max_age=14400)["missing"])

    def test_empty_after_filter_is_missing_not_a_signal(s):
        now = 1_800_000_000
        snap = intel.parse_pairs(FIX)
        snap["fetched_at"] = now
        out = intel.apply_freshness(snap, now, max_age=14400)
        s.assertTrue(out["missing"])
        s.assertEqual(out["tokens"], [])

    def test_stale_snapshot_does_not_change_paper_watch_or_score(s):
        t = T0 + 5
        f = Fake(coins=("BTC", "PEPE", "WIF", "DOGE", "FARTCOIN", "USELESS"))
        d = tempfile.TemporaryDirectory(); out = []
        snap = intel.parse_pairs(FIX); snap["fetched_at"] = t
        snap["tokens"] = intel.map_to_kraken(snap["tokens"], {c + "/USD": {"status": "online"} for c in f.coins})
        bot = m.Sniper(f, lambda: t, lambda c: None, 0, d.name, lambda *a: out.append(" ".join(map(str, a))),
                       rules={"intel": 1, "intel_score": 1, "intel_filter": 1}, intel_load=FakeIntel(snap))
        old = m.KILL; m.KILL = Path(d.name) / "none"
        try:
            bot.pairs()
            s.assertIsNone(bot.intel)
            s.assertNotIn("USELESS", bot.coins())
            s.assertTrue(any("missing or stale" in x for x in out))
            f.b["PEPE"] = bars(last=UP, end=t // 300 * 300); f.px["PEPE"] = 1.02
            bot.step()
            s.assertEqual([x["coin"] for x in bot.open()], ["PEPE"])  # filter did not treat missing intel as a veto
        finally:
            bot.db.close(); d.cleanup(); m.KILL = old


class LiveIsolation(unittest.TestCase):
    def test_intel_live_flag_is_hard_false(s):
        s.assertFalse(intel.INTEL_LIVE_ENABLED)
        os.environ["INTEL_LIVE_ENABLED"] = "1"
        try: s.assertFalse(intel.INTEL_LIVE_ENABLED)
        finally: del os.environ["INTEL_LIVE_ENABLED"]

    def test_live_mode_does_not_add_intel_coins_or_score(s):
        t = T0 + 5
        f = Fake(coins=("BTC", "PEPE", "WIF", "DOGE", "USELESS"))
        d = tempfile.TemporaryDirectory(); out = []
        snap = intel.parse_pairs(FIX); snap["fetched_at"] = t
        for tok in snap["tokens"]: tok["last_updated"] = t * 1000
        snap["tokens"] = intel.map_to_kraken(snap["tokens"], {c + "/USD": {"status": "online"} for c in f.coins})
        old_mode = os.environ.get("TRADE_MODE"); os.environ["TRADE_MODE"] = "live"
        bot = m.Sniper(f, lambda: t, lambda c: None, 0, d.name, lambda *a: out.append(" ".join(map(str, a))),
                       rules={"intel": 1, "intel_score": 1, "intel_filter": 1}, intel_load=FakeIntel(snap))
        old = m.KILL; m.KILL = Path(d.name) / "none"
        try:
            bot.pairs()
            s.assertIsNone(bot.intel)
            s.assertNotIn("USELESS", bot.coins())
            f.b["PEPE"] = bars(last=UP, end=t // 300 * 300); f.px["PEPE"] = 1.02
            bot.step()
            s.assertEqual([x["coin"] for x in bot.open()], ["PEPE"])
        finally:
            bot.db.close(); d.cleanup(); m.KILL = old
            if old_mode is None: os.environ.pop("TRADE_MODE", None)
            else: os.environ["TRADE_MODE"] = old_mode

    def test_both_mode_live_leg_ignores_intel_watch_list(s):
        import memecoin_manager as mm
        t = T0 + 5
        f = Fake(coins=("BTC", "PEPE", "WIF", "DOGE", "USELESS"))
        d = tempfile.TemporaryDirectory()
        snap = intel.parse_pairs(FIX); snap["fetched_at"] = t
        for tok in snap["tokens"]: tok["last_updated"] = t * 1000
        snap["tokens"] = intel.map_to_kraken(snap["tokens"], {c + "/USD": {"status": "online"} for c in f.coins})
        old_mode = os.environ.get("TRADE_MODE"); os.environ["TRADE_MODE"] = "both"
        mgr = mm.Manager(f, now=lambda: t, check=lambda c: None, rest=0, data=d.name, say=lambda *a: None,
                         rules={"intel": 1}, intel_load=FakeIntel(snap))
        old = m.KILL; m.KILL = Path(d.name) / "none"
        try:
            mgr.pairs()
            s.assertIn("USELESS", mgr.coins())
            s.assertNotIn("USELESS", mgr.live_coins())
        finally:
            mgr.db.close(); d.cleanup(); m.KILL = old
            if old_mode is None: os.environ.pop("TRADE_MODE", None)
            else: os.environ["TRADE_MODE"] = old_mode


class CacheAndSoftFail(unittest.TestCase):
    def test_refresh_uses_cache_inside_the_rate_limit(s):
        with tempfile.TemporaryDirectory() as d:
            snap = intel.parse_pairs(FIX)
            snap["fetched_at"] = 1_800_000_000
            intel.save_cache(snap, d)
            calls = []
            def fetch(url, data=None, method=None, timeout=20, accept="*/*"):
                calls.append(url); raise AssertionError("should not fetch")
            got, err = intel.refresh(d, force=False, now=lambda: 1_800_000_010, fetch=fetch)
            s.assertEqual(got["tokens"][0]["symbol"], snap["tokens"][0]["symbol"])
            s.assertEqual(calls, [])

    def test_failed_fetch_returns_cache(s):
        with tempfile.TemporaryDirectory() as d:
            snap = intel.parse_pairs(FIX, fetched_at=1)
            intel.save_cache(snap, d)
            def fetch(*a, **k): raise OSError("offline")
            got, err = intel.refresh(d, force=True, now=lambda: 10_000, fetch=fetch)
            s.assertIsNotNone(got)
            s.assertIn("unavailable", err)


if __name__ == "__main__":
    unittest.main()
