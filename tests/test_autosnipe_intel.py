"""AutoSnipe parser, Kraken mapping, and the scoring flag. Uses a recorded trending fixture."""
import json, os, sys, tempfile, unittest
from pathlib import Path

os.environ["INTEL"] = "0"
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
