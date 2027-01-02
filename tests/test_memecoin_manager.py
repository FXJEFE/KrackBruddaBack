"""Memecoin-Manager: coin list, start and stop, closing by hand. Runs against the same stand-in as the sniper tests."""
import json, os, sys, tempfile, unittest
from pathlib import Path
os.environ["INTEL"] = "0"
os.environ["TRADE_MODE"] = "paper"
os.environ["SIGNALS"] = "0"
os.environ["FEATURES"] = "0"
os.environ["ML"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parent)); from test_meme_sniper import Fake, UP, bars, T0, m
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kraken_cli_bot"))
import memecoin_manager as mm


class Base(unittest.TestCase):
    def setUp(s):
        s.t = T0 + 5; s.f = Fake(); s.d = tempfile.TemporaryDirectory(); s.out = []; s.old = m.KILL; m.KILL = Path(s.d.name) / "none"; s.all = []
        s.u, s.b = s.make(), s.make(True); s.u.pairs(); s.b.pairs(); s.gone()     # u = your window, b = the bot
    def gone(s): (Path(s.d.name) / "alive.json").unlink(missing_ok=True)
    def make(s, bot=False): x = mm.Manager(s.f, bot=bot, now=lambda: s.t, check=lambda c: None, rest=0, data=s.d.name, say=lambda *a: s.out.append(" ".join(map(str, a)))); s.all.append(x); return x
    def tearDown(s): [x.db.close() for x in s.all]; s.d.cleanup(); m.KILL = s.old
    def hot(s, c="PEPE"): s.f.b[c] = bars(last=UP, end=s.t // 300 * 300); s.f.px[c] = 1.02
    def sells(s): return [c for c in s.f.calls if c[:2] == ["paper", "sell"]]
    def said(s, x): return any(x in o for o in s.out)


class Coins(Base):
    def test_remove_and_add_reach_the_bot(s):
        s.u.change("remove", ["pepe"]); s.assertNotIn("PEPE", s.b.coins()); s.hot(); s.b.step(); s.assertEqual(s.b.open(), [])
        s.u.change("add", ["PEPE"]); s.b.did = {}; s.b.step(); s.assertEqual([t["coin"] for t in s.b.open()], ["PEPE"])
    def test_a_coin_outside_the_standard_list(s): s.f.coins.append("FROG"); s.f.px["FROG"], s.f.b["FROG"] = 1., bars(); s.u.pairs(); s.u.change("add", ["FROG"]); s.assertEqual(s.u.coins().count("FROG"), 1)
    def test_refuses_unknown_and_stablecoins(s): s.u.change("add", ["USDT", "NOPE", "BTC"]); s.assertEqual(s.u.watch(), (set(), set()))
    def test_removed_coin_keeps_its_stop(s): s.hot(); s.b.step(); s.u.change("remove", ["PEPE"]); s.f.px["PEPE"] = .5; s.b.step(); s.assertEqual(s.b.open(), [])


class Running(Base):
    def test_sign_of_life(s): s.assertIsNone(s.u.running()); s.b.beat(); s.assertEqual(s.u.running(), os.getpid()); s.t += mm.ALIVE + 1; s.assertIsNone(s.u.running())
    def test_looking_is_not_a_sign_of_life(s): s.u.status(); s.assertIsNone(s.u.running())
    def test_no_second_bot(s):
        (Path(s.d.name) / "alive.json").write_text(json.dumps({"pid": -1, "t": s.t}))
        for go in (lambda: s.u.start(), lambda: s.b.work(1)):
            with s.assertRaisesRegex(m.CliError, "already running"): go()
    def test_stop_ends_the_loop_and_cleans_up(s):
        real = s.b.step
        def once(act=True): (Path(s.d.name) / "QUIT").touch(); return real(act)
        s.b.step = once
        with s.assertRaises(KeyboardInterrupt): s.b.work(1)
        s.assertIsNone(s.u.running()); s.assertFalse((Path(s.d.name) / "QUIT").exists())
    def test_refuses_a_live_workspace(s):
        s.f.mode = "live"
        for go in (s.u.start, s.u.status):
            with s.assertRaisesRegex(m.CliError, "not paper"): go()


class Hand(Base):
    def test_close_without_the_bot(s): s.hot(); s.b.step(); s.gone(); s.u.close("pepe"); s.assertEqual(len(s.sells()), 1); s.assertEqual(s.u.db.execute("select why from trades").fetchone()[0], "closed by hand"); s.assertEqual(s.u.db.execute("select count(*) from requests").fetchone()[0], 0)
    def test_the_bot_does_the_selling_when_it_runs(s): s.hot(); s.b.step(); s.b.beat(); s.u.close("all"); s.assertEqual(s.sells(), []); s.b.step(); s.b.step(); s.assertEqual(len(s.sells()), 1)
    def test_an_unfilled_close_is_tried_again(s): s.hot(); s.b.step(); s.gone(); s.f.fill = False; s.u.close("all"); s.assertEqual(len(s.u.open()), 1); s.f.fill = True; s.b.step(); s.assertEqual(s.b.open(), [])
    def test_a_request_never_hits_a_later_trade(s): s.u.close("PEPE"); s.hot(); s.b.step(); s.b.step(); s.assertEqual(len(s.b.open()), 1)
    def test_pause_blocks_buys_only(s): s.hot(); s.b.step(); s.u.pause(True); s.hot("WIF"); s.t += 300; s.f.px["PEPE"] = .5; s.b.step(); s.assertEqual(s.b.open(), []); s.assertEqual(len([c for c in s.f.calls if c[:2] == ["paper", "buy"]]), 1); s.u.pause(False); s.assertFalse(s.u.stopped())
    def test_scan_sells_nothing(s): s.hot(); s.b.step(); s.b.beat(); s.u.close("all"); s.u.step(act=False); s.assertEqual(s.sells(), [])
    def test_status_warns_when_nobody_watches(s): s.hot(); s.b.step(); s.gone(); s.u.status(); s.assertTrue(s.said("nobody is watching")); s.b.beat(); s.out.clear(); s.u.status(); s.assertFalse(s.said("nobody is watching"))
    def test_screens(s): s.hot(); s.b.step(); s.gone(); s.u.market(); s.u.close("all"); s.u.trades(5); s.u.history(5); s.assertTrue(s.said("PAPER SELL")); s.assertTrue(s.said(" R  closed by hand"))


if __name__ == "__main__": unittest.main()
