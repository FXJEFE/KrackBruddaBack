"""Memecoin sniper. The rules and limits run against a stand-in; the last test uses the real kraken CLI when KRAKEN_BIN and SNIPER_MOCK are set."""
import os, re, sys, subprocess, tempfile, unittest
from pathlib import Path
os.environ["INTEL"] = "0"
os.environ["TRADE_MODE"] = "paper"
os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
os.environ["ML"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kraken_cli_bot")); import meme_sniper as m
T0 = 1_800_000_000 // 300 * 300.


def bars(n=60, p=1., last=None, end=T0, w=.01):
    b = [dict(time=end - 300 * (n - i), open=p, high=p * (1 + w), low=p * (1 - w), close=p * (1 + (.002 if i % 2 else -.002)), volume=1000.) for i in range(n)]
    if last: b[-1].update(last)
    return b
UP = dict(open=1.005, high=1.022, low=1.0, close=1.02, volume=5000.)


class Fake:
    """Behaves like the CLI's paper account."""
    def __init__(s, coins=("BTC", "PEPE", "WIF", "DOGE")):
        s.px, s.b, s.cash, s.have, s.n, s.calls, s.mode, s.coins, s.fill, s.spread, s.depth = {}, {}, 1000., {}, 0, [], "paper", list(coins), True, .001, 1e6
        for c in coins: s.px[c], s.b[c] = 1., bars()
    def __call__(s, *a):
        a = [str(x) for x in a]; s.calls.append(a); v = lambda c: s.px[c]
        if a[0] == "workspace": return {"workspaces": [{"name": m.WS, "mode": s.mode}]}
        if a[0] == "pairs": return {c + "/USD": dict(status="online", lot_decimals=8, pair_decimals=6, ordermin=1, costmin=.5) for c in s.coins}
        if a[0] == "ticker": return {{"DOGEUSD": "XDGUSD", "BTCUSD": "XXBTZUSD"}.get(c, c): dict(bid_price=v(c[:-3]) * (1 - s.spread / 2), ask_price=v(c[:-3]) * (1 + s.spread / 2), volume_24h=5e6, vwap_24h=1.) for c in a[1:]}
        if a[0] == "ohlc": return {"candles": s.b[a[1][:-3]]}
        if a[0] == "orderbook": c = a[1][:-3]; return {"asks": [dict(price=v(c) * 1.001, volume=s.depth)], "bids": [dict(price=v(c) * .999, volume=s.depth)]}
        if a[1] == "status": return {"current_value": s.cash + sum(q * v(c) for c, q in s.have.items())}
        if a[1] == "balance": return {"balances": {"USD": {"total": s.cash}, **{c: {"total": q} for c, q in s.have.items()}}}
        if a[1] == "cancel": return {}
        c, q, lim = a[2][:-3], float(a[3]), float(a[7]); s.n += 1
        if not s.fill: return dict(action="limit_order_placed", order_id="x")
        px = min(lim, v(c) * 1.0025) if a[1] == "buy" else max(lim, v(c) * .9975); fee = q * px * .004; k = 1 if a[1] == "buy" else -1
        s.cash -= k * q * px + fee; s.have[c] = s.have.get(c, 0) + k * q; return dict(action="limit_order_filled", order_id="x", price=px, volume=q, fee=fee)


class Base(unittest.TestCase):
    def setUp(s):
        s.t = T0 + 5; s.f = Fake(); s.d = tempfile.TemporaryDirectory(); s.out = []; s.cb = {}
        s.s = m.Sniper(s.f, lambda: s.t, lambda c: s.cb.get(c), 0, s.d.name, lambda *a: s.out.append(" ".join(map(str, a)))); s.s.pairs(); m.KILL = Path(s.d.name) / "none"
    def tearDown(s): s.s.db.close(); s.d.cleanup()
    def hot(s, c="PEPE"): s.f.b[c] = bars(last=UP, end=s.t // 300 * 300); s.f.px[c] = 1.02
    def orders(s): return [c for c in s.f.calls if c[:2] in (["paper", "buy"], ["paper", "sell"])]


class Rules(unittest.TestCase):
    def test_breakout(s): s.assertTrue(m.signal(bars(last=UP))[0])
    def test_reasons(s):
        for ch, why in (({}, "no breakout"), (dict(UP, volume=2000.), "volume only"), (dict(UP, high=1.09), "sold off"), (dict(UP, high=1.2, close=1.19), "ran too far")): s.assertIn(why, m.signal(bars(last=ch))[1])
    def test_small_move_cannot_pay_fees(s): s.assertIn("fees", m.signal(bars(w=.002, last=dict(open=1., high=1.0062, low=1., close=1.006, volume=9e3)))[1])
    def test_new_listing_needs_six_bars(s): s.assertFalse(m.signal(bars(5, last=UP), True)[0]); s.assertTrue(m.signal(bars(8, last=UP), True)[0]); s.assertFalse(m.signal(bars(8, last=UP))[0])
    def test_no_peeking(s):
        b = bars(130); b[50].update(UP); s.assertEqual(m.signal(b[:51]), m.signal([dict(x) for x in b][:51])); a = m.replay(b)
        b[-1].update(high=9., close=9.); s.assertEqual(a, m.replay(b[:-1])[:len(a)])
    def test_stopped_trade_costs_the_planned_risk(s):
        q = m.size(1000, 1., .97, .001, 7.5); loss = q * .03 + 2 * q * (m.RULES["fee"] + m.RULES["slip"]) + q * .001; s.assertLessEqual(loss, 7.5 + 1e-9); s.assertGreater(loss, 7.4)
    def test_share_cap(s): s.assertAlmostEqual(m.size(1000, 1., .999, 0, 1e6), 200)
    def test_replay_counts_a_tie_as_a_loss(s):
        b = bars(40); b[30].update(UP); b[31].update(open=1.02, high=1.2, low=.9, close=1.1); t = m.replay(b); s.assertEqual(t[0]["why"], "stop"); s.assertAlmostEqual(t[0]["r"], -1, delta=.03)


class Lock(unittest.TestCase):
    def test_only_paper(s):
        for a in (("order", "buy", "PEPEUSD", 1), ("futures", "order", "buy"), ("withdraw",), ("workspace", "delete"), ("paper", "reset"), ("balance",), ("paper", "buy", "PEPEUSD", 1), ("paper", "buy", "PEPEUSD", 1, "--type", "market"), ("paper", "sell", "PEPEUSD", 1, "--price", 2)):
            with s.assertRaisesRegex(m.CliError, "blocked"): m.kraken(*a)
    def test_keys_never_reach_the_cli(s):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "k"; f.write_text("#!/bin/sh\nenv | grep -c 'KRAKEN_API\\|KRAKEN_WORKSPACE' | sed 's/.*/{\"n\": &}/'\n"); f.chmod(0o755); old = m.CLI; m.CLI = str(f); os.environ.update(KRAKEN_API_KEY="x", KRAKEN_API_SECRET="x", KRAKEN_WORKSPACE="live")
            try: s.assertEqual(m.kraken("pairs"), {"n": 0})
            finally:
                m.CLI = old
                for k in ("KRAKEN_API_KEY", "KRAKEN_API_SECRET", "KRAKEN_WORKSPACE"): del os.environ[k]
    def test_an_order_is_never_sent_twice(s):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "k"; f.write_text(f"#!/bin/sh\necho x >> {d}/n\necho '{{\"error\":\"network\",\"message\":\"lost\"}}'\n"); f.chmod(0o755); old, z = m.CLI, m.time.sleep; m.CLI = str(f); m.time.sleep = lambda x: None
            try:
                with s.assertRaises(m.CliError): m.kraken("paper", "buy", "PEPEUSD", 1, "--type", "limit", "--price", 1)
                s.assertEqual((Path(d) / "n").read_text().count("x"), 1)
            finally: m.CLI, m.time.sleep = old, z
    def test_no_live_words_in_the_file(s): s.assertIsNone(re.search(r'"(order|withdraw|transfer|futures|market)"', Path(m.__file__).read_text()))


class Trading(Base):
    def test_buys_once_with_a_limit(s):
        s.hot(); s.s.step(); s.s.step(); o = s.orders(); s.assertEqual(len(o), 1); s.assertEqual(o[0][4:6], ["--type", "limit"]); t = s.s.open()[0]; s.assertLessEqual(t["risk"], 1000 * .0075 * 1.05)
    def test_stop_costs_about_one_r(s):
        s.hot(); s.s.step(); t = s.s.open()[0]; s.f.px["PEPE"] = t["stop"] * .9999; s.s.step(); x = s.s.db.execute("select * from trades").fetchone(); s.assertEqual(x["why"], "stop"); s.assertAlmostEqual(x["r"], -1, delta=.05); s.assertGreater(s.f.cash, 992)
    def test_target_and_time(s):
        s.hot(); s.s.step(); s.f.px["PEPE"] = s.s.open()[0]["target"] * 1.002; s.s.step(); s.t += 3 * 3600; s.hot(); s.s.step(); s.t += 5 * 3600; s.s.step(); s.assertEqual([x[0] for x in s.s.db.execute("select why from trades")], ["target", "time"]); s.assertGreater(s.s.db.execute("select r from trades").fetchone()[0], .5)
    def test_filters(s):
        for ch, why in ((dict(spread=.01), "spread"), (dict(depth=10), "thin")):
            for k, v in ch.items(): old = getattr(s.f, k); setattr(s.f, k, v)
            s.hot(); s.s.did = {}; s.s.step(); setattr(s.f, k, old); s.assertTrue(any(why in x for x in s.out), why)
        s.cb = {"PEPE": .9}; s.s.did = {}; s.s.step(); s.assertTrue(any("disagree" in x for x in s.out)); s.assertEqual(s.orders(), [])
    def test_bitcoin_falling(s): s.hot(); b = bars(); b[-1]["close"] = .9; s.f.b["BTC"] = b; s.s.step(); s.assertEqual(s.orders(), [])
    def test_stop_file_blocks_new_but_still_exits(s):
        s.hot(); s.s.step(); (Path(s.d.name) / "STOP").touch(); s.hot("WIF"); s.t += 300; s.f.px["PEPE"] = .5; s.s.step(); s.assertEqual([o[1] for o in s.orders()], ["buy", "sell"])
    def lose(s, n, ago=60, pnl=-7.5):
        for _ in range(n): s.s.db.execute("insert into trades(coin,kind,opened,closed,pnl,r,risk,why) values('X','breakout',0,?,?,-1,7.5,'stop')", (s.t - ago, pnl))
    def test_loss_streak(s):
        s.assertAlmostEqual(s.s.room(1000)[0], 7.5); s.lose(2); s.assertAlmostEqual(s.s.room(1000)[0], 3.75); s.lose(1); s.assertIn("resting", s.s.room(1000)[1]); s.t += 3700; s.assertAlmostEqual(s.s.room(1000)[0], 3.75)
    def test_day_never_plans_past_the_limit(s): s.s.room(1000); s.assertEqual(s.s.room(960)[1], "daily limit"); s.assertGreater(s.s.room(975)[0], 0)
    def test_three_open_at_most(s):
        s.f.coins += ["BONK", "MOG"]
        for c in ("PEPE", "WIF", "BONK", "MOG"): s.f.px[c] = 1.; s.hot(c)
        s.s.pairs(); s.s.step(); s.assertEqual(len(s.s.open()), 3)
    def test_new_listing(s):
        s.assertEqual(s.s.new, set()); s.f.coins.append("FROG"); s.f.px["FROG"] = 1.02; s.f.b["FROG"] = bars(8, last=UP); s.t += 1; s.s.pairs(); s.assertEqual(s.s.new, {"FROG"}); s.s.step(); s.assertEqual(s.s.open()[0]["kind"], "new listing"); s.t += 25 * 3600; s.s.pairs(); s.assertEqual(s.s.new, set())
    def test_doge_goes_by_another_name(s): s.hot("DOGE"); s.s.step(); s.assertEqual([t["coin"] for t in s.s.open()], ["DOGE"]); s.assertFalse(any("no price" in x for x in s.out))
    def test_unfilled_is_cancelled(s): s.f.fill = False; s.hot(); s.s.step(); s.assertIn(["paper", "cancel", "x"], s.f.calls); s.assertEqual(s.s.open(), [])
    def test_crash_recovery(s): s.f.have = {"PEPE": 50.}; s.s.tidy(); s.assertAlmostEqual(s.f.have["PEPE"], 0); s.f.have = {}; s.hot(); s.s.step(); s.f.have = {}; s.s.tidy(); s.assertEqual(s.s.open(), []); s.assertIsNone(s.s.report())
    def test_scan_places_nothing(s): s.hot(); s.assertEqual(s.s.step(act=False), 1); s.assertEqual(s.orders(), [])
    def test_refuses_a_live_workspace(s):
        s.f.mode = "live"
        with s.assertRaisesRegex(m.CliError, "not paper"): s.s.run(1)
    def test_report_is_honest(s): s.lose(5); s.assertEqual(s.s.report()["verdict"], "TOO EARLY"); s.lose(95); s.assertEqual(s.s.report()["verdict"], "FAILED")


@unittest.skipUnless(os.environ.get("KRAKEN_BIN") and os.environ.get("SNIPER_MOCK"), "needs the kraken CLI and the stand-in server")
class RealCli(unittest.TestCase):
    def test_whole_way(s):
        import json, ssl, urllib.request
        base = os.environ["KRAKEN_SPOT_URL"]; hit = lambda q: urllib.request.urlopen(f"{base}/0/public/set?{q}", context=ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])).read()
        with tempfile.TemporaryDirectory() as d:
            x = m.Sniper(rest=0, data=d, check=lambda c: None, rules={"cost_x": .3}); hit("PEPEUSD=1&XDGUSD=1"); x.setup(); x.tidy(); s.assertEqual(x.step(), 0)
            hit("PEPEUSD=1.012"); x.did = {}; x.step(); t = x.open(); s.assertEqual([k["coin"] for k in t], ["PEPE"]); hit("PEPEUSD=1.2"); x.step(); r = x.db.execute("select why, pnl from trades").fetchone(); s.assertEqual(r["why"], "target"); s.assertGreater(r["pnl"], 0)
            hit("XDGUSD=1.012"); x.did = {}; x.step(); s.assertEqual([k["coin"] for k in x.open()], ["DOGE"]); x.tidy(); s.assertEqual(len(x.open()), 1); hit("XDGUSD=0.9"); x.step(); s.assertEqual(x.db.execute("select why from trades where coin='DOGE'").fetchone()[0], "stop")
            hit("PEPEUSD=1&show=NEWMEMEUSD"); x.pairs(); s.assertIn("NEWMEME", x.new); s.assertEqual({k for k, v in m.kraken("paper", "balance")["balances"].items() if float(v["total"]) > 0}, {"USD"}); x.db.close()


if __name__ == "__main__": unittest.main()
