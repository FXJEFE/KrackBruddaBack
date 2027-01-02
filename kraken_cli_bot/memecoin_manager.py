#!/usr/bin/env python3
"""Memecoin-Manager: run the paper memecoin bot from the command line. PAPER ONLY, like the sniper it controls.

  python3 memecoin_manager.py setup            make the paper account (1,000 play dollars)
  python3 memecoin_manager.py start            start the bot in the background. Add --minutes 60 to stop by itself
  python3 memecoin_manager.py status           is it running, money, open trades, risk left today
  python3 memecoin_manager.py market           price, spread and volume for every coin on the list
  python3 memecoin_manager.py coins            show the list.  coins add MOODENG / coins remove TRUMP
  python3 memecoin_manager.py pause | resume   no new trades / new trades again. Open trades keep their stops
  python3 memecoin_manager.py close PEPE       sell one paper trade now.  close all
  python3 memecoin_manager.py trades | log     finished trades / what the bot has been doing
  python3 memecoin_manager.py report           results and verdict
  python3 memecoin_manager.py intel            AutoSnipe trending list and which coins Kraken lists
  python3 memecoin_manager.py intel refresh    fetch the trending list again
  python3 memecoin_manager.py products         map watched coins to spot, margin, or perpetual
  python3 memecoin_manager.py signals FARTCOIN sentiment and whale scores for one coin
  python3 memecoin_manager.py signals scan     scores for every watched coin
  python3 memecoin_manager.py signals eval     IC and hit rate of journaled signals and features
  python3 memecoin_manager.py ml train PEPE    train the loss-averse ensemble on cached bars
  python3 memecoin_manager.py ml eval          OOS precision, expectancy, drawdown, abstain rate
  python3 memecoin_manager.py ml predict PEPE  calibrated ensemble decision for one coin
  python3 memecoin_manager.py kill             halt paper and live trading at once
  python3 memecoin_manager.py stop             stop the bot. Open paper trades stay open, and their stops are NOT watched

Paper orders still go through meme_sniper.kraken(). Live orders use signed REST and stay dry-run until LIVE_DRY_RUN=0.
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

import meme_sniper as m
import autosnipe_intel as intel
import kraken_live as live
import live_trader as lt

ALIVE = 150     # seconds without a sign of life before the bot counts as stopped (one slow CLI call can take 96)


class Manager(m.Sniper):
    """The sniper, plus a coin list you can change, a sign of life, and requests from other windows."""

    def __init__(s, cli=m.kraken, bot=False, **kw):
        s.bot = bot
        super().__init__(cli=s.beating(cli) if bot else cli, **kw)
        s.db.execute("create table if not exists requests(coin primary key)"); s.db.commit()

    # ---------- is the bot running? ----------

    def file(s, name): return s.data / name

    def beating(s, cli):
        def call(*a):
            s.beat(); return cli(*a)
        return call

    def beat(s):
        tmp = s.file("alive.tmp"); tmp.write_text(json.dumps({"pid": os.getpid(), "t": s.now()})); os.replace(tmp, s.file("alive.json"))

    def running(s):
        """The bot's process number, or None. Goes by the sign of life, so it works the same on Mac, Windows and Linux."""
        try: a = json.loads(s.file("alive.json").read_text())
        except (OSError, ValueError): return None
        return a["pid"] if s.now() - a["t"] < ALIVE else None

    # ---------- the coin list ----------

    def watch(s):
        try: w = json.loads(s.file("coins.json").read_text())
        except FileNotFoundError: w = {}
        return set(w.get("add", [])), set(w.get("remove", []))

    def coins(s, use_intel=True):
        add, remove = s.watch()
        base = super().coins(use_intel=use_intel)
        return [c for c in base if c not in remove] + sorted(c for c in add - set(base) if c in s.info)

    def live_coins(s):
        """Live leg never sees AutoSnipe watch-list additions."""
        return s.coins(use_intel=False)

    def change(s, what, names):
        add, remove = s.watch()
        for c in (x.upper().removesuffix("/USD") for x in names):
            if what == "remove":
                if c not in s.coins(): s.say(f"{c} is not on the list"); continue
                add.discard(c); remove.add(c); s.say(f"{c} removed. An open trade in it is still watched")
            elif c in m.NOT_MEME: s.say(f"{c} is not a memecoin, left out")
            elif c not in s.info: s.say(f"Kraken has no {c}/USD pair, left out")
            else: remove.discard(c); add.add(c); s.say(f"{c} is on the list")
            s.file("coins.json").write_text(json.dumps({"add": sorted(add), "remove": sorted(remove)}))

    # ---------- the bot's own loop ----------

    def step(s, act=True):
        if s.bot and s.file("QUIT").exists(): s.note("-", "asked to stop"); raise KeyboardInterrupt
        if act: s.requests()
        return super().step(act)

    def requests(s):
        """Sell what another window asked for. Only one process ever places orders, so nothing is sold twice."""
        asked = {x[0] for x in s.db.execute("select coin from requests")}
        if not asked: return
        mine = [t for t in s.open() if t["coin"] in asked]; tick = s.tickers(sorted({t["coin"] for t in mine})) if mine else {}
        for t in mine:
            if t["coin"] in tick: s.sell(t, float(tick[t["coin"]]["bid_price"]), "closed by hand")
        left = {t["coin"] for t in s.open()}
        for c in asked - left: s.db.execute("delete from requests where coin=?", (c,))
        s.db.commit()

    def work(s, minutes):
        if s.running() not in (None, os.getpid()): raise m.CliError("the bot is already running")
        s.file("QUIT").unlink(missing_ok=True); s.beat()
        mode = os.environ.get("TRADE_MODE", "both")
        live_bot = lt.LiveTrader(s.data, s.say, s.now) if mode in ("live", "both") else None
        try:
            if mode == "live":
                end = s.now() + minutes * 60 if minutes else float("inf")
                s.pairs()
                while s.now() < end:
                    if s.file("QUIT").exists() or s.killed(): break
                    live_bot.step(s.live_coins()); s.beat(); time.sleep(15)
            else:
                if live_bot:
                    orig = s.step
                    def both(act=True):
                        n = orig(act)
                        if act: live_bot.step(s.live_coins())
                        return n
                    s.step = both
                s.run(minutes)
        finally: s.file("alive.json").unlink(missing_ok=True); s.file("QUIT").unlink(missing_ok=True)

    # ---------- what you type ----------

    def start(s, minutes=None, wait=20):
        if s.running(): raise m.CliError("the bot is already running")
        s.paper(); cmd = [sys.executable, str(Path(__file__).resolve()), "work", *(["--minutes", str(minutes)] if minutes else [])]
        how = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        with open(s.file("bot.log"), "a") as out:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=dict(os.environ, SNIPER_DATA=str(s.data), PYTHONUNBUFFERED="1"), **how)
        for _ in range(wait * 5):
            if s.running(): s.say(f"Bot started on paper (process {p.pid}). It stops when this computer sleeps or shuts down"); return
            if p.poll() is not None: break
            time.sleep(.2)
        raise m.CliError(f"the bot did not start. Look in {s.file('bot.log')}")

    def stop(s, wait=ALIVE):
        if not s.running(): s.say("The bot is not running"); return
        s.file("QUIT").touch(); s.say("Asking the bot to finish what it is doing")
        for _ in range(wait * 2):
            if not s.running(): break
            time.sleep(.5)
        else: raise m.CliError("the bot has not stopped yet. Try status in a minute")
        n = len(s.open()); s.say("Stopped" + (f". {n} paper trades are still open and nobody is watching their stops. Use: close all" if n else ""))

    def pause(s, on):
        if on: s.file("STOP").touch(); s.say("Paused. No new trades. Open trades keep their stops and targets"); return
        s.file("STOP").unlink(missing_ok=True); s.say("New trades are still blocked by the bridge's kill switch" if m.KILL.exists() else "New trades are allowed again")

    def close(s, coin):
        names = {t["coin"] for t in s.open()}; want = names if coin.lower() == "all" else names & {coin.upper()}
        if not want: s.say("No open trade to close"); return
        for c in want: s.db.execute("insert or ignore into requests values(?)", (c,))
        s.db.commit()
        if s.running(): s.say(f"The bot will sell {', '.join(sorted(want))} at its next look"); return
        s.paper(); s.pairs(); s.requests()

    def status(s):
        pid = s.running(); s.say(f"Bot      {'running (process ' + str(pid) + ')' if pid else 'not running'}, paper only" + (", PAUSED" if s.stopped() else ""))
        s.paper(); s.pairs(); eq = s.equity(); op = s.open(); tick = s.tickers(sorted({t["coin"] for t in op})) if op else {}
        risk, why = s.room(eq); start = s.db.execute("select equity from days where day=?", (s.day(),)).fetchone()[0]
        s.say(f"Money    {eq:,.2f} play dollars, {eq - start:+,.2f} today"); s.say(f"Coins    {len(s.coins())} watched")
        s.say("Next     " + (f"may risk ${risk:.2f} on a trade ({risk / eq:.2%})" + (", careful after losses" if why == "defensive" else "") if risk else f"no new trades: {why}"))
        if not op: s.say("Trades   none open")
        for t in op:
            v = tick.get(t["coin"])
            if not v: s.say(f"  {t['coin']:9} no price right now"); continue
            bid = float(v["bid_price"]); net = t["qty"] * bid * (1 - s.r["fee"] - s.r["slip"]) - t["cost"]
            s.say(f"  {t['coin']:9} bought {t['entry']:.6g}  now {bid:.6g}  stop {t['stop']:.6g}  target {t['target']:.6g}  {net:+.2f} dollars ({net / t['risk']:+.2f} R)")
        if op and not pid: s.say("WARNING  trades are open and the bot is not running, so nobody is watching the stops")

    def market(s):
        s.pairs(); c = s.coins(); tick = s.tickers(c); rows = []; s.say(f"{'coin':9} {'price':>12} {'vs 24h avg':>11} {'spread':>8} {'traded 24h':>13}")
        for x in c:
            if x not in tick: continue
            v = tick[x]; bid, ask, avg = float(v["bid_price"]), float(v["ask_price"]), float(v["vwap_24h"]); mid = (bid + ask) / 2
            rows.append((float(v["volume_24h"]) * avg, x, mid, mid / avg - 1 if avg else 0, (ask - bid) / mid if mid else 0))
        for usd, x, mid, move, spread in sorted(rows, reverse=True):
            bad = " too thin to trade" if usd < s.r["vol_usd_new" if x in s.new else "vol_usd"] else " spread too wide" if spread > s.r["spread"] else ""
            s.say(f"{x:9} {mid:12.6g} {move:+11.2%} {spread:8.2%} {usd:13,.0f}{bad}{'  NEW' if x in s.new else ''}")

    def trades(s, n):
        t = s.db.execute("select * from trades where closed is not null order by closed desc limit ?", (n,)).fetchall()
        if not t: s.say("No finished trades yet")
        for x in t: s.say(f"{time.strftime('%d %b %H:%M', time.localtime(x['closed']))}  {x['coin']:9} {x['pnl']:+8.2f} dollars  {x['r']:+.2f} R  {x['why']}")

    def history(s, n):
        for x in reversed(s.db.execute("select * from log order by t desc, rowid desc limit ?", (n,)).fetchall()): s.say(f"{time.strftime('%d %b %H:%M:%S', time.localtime(x['t']))}  {x['coin']:9} {x['what']}")

    def intel_pairs(s):
        try:
            s.pairs(); return {c + "/USD": v for c, v in s.info.items()}
        except m.CliError:
            return intel.public_pairs()

    def show_intel(s, refresh=False):
        snap, err = intel.refresh(s.data, force=refresh, say=s.say) if refresh else intel.snapshot(s.data, say=s.say)
        if err: s.say(err)
        if not snap:
            s.say("No trending intel yet. Try: intel refresh"); return
        pairs = s.intel_pairs()
        fresh = intel.apply_freshness(snap, s.now())
        mapped = intel.map_to_kraken(snap.get("tokens") or [], pairs)
        listed = [t for t in intel.map_to_kraken((fresh or {}).get("tokens") or [], pairs) if t.get("kraken_listed")]
        age = int(s.now() - (snap.get("fetched_at") or 0))
        s.say(f"AutoSnipe {snap.get('room')}  {len(mapped)} tokens  {fresh.get('fresh', 0) if fresh else 0} fresh  {len(listed)} fresh on Kraken USD  cache {age}s old  max age {intel.INTEL_MAX_AGE_SEC}s")
        if fresh and fresh.get("missing"):
            s.say("WARNING: no fresh AutoSnipe rows remain. Intel is missing data, not a sell signal.")
        s.say(f"{'#':>3} {'sym':10} {'kraken':10} {'age_s':>8} {'price':>12} {'vol':>10} {'liq':>10} {'holders':>8} {'mom5m':>7} flags")
        for t in mapped:
            flags = []
            ts = intel.observed_at(t, snap.get("fetched_at"))
            token_age = int(s.now() - ts) if ts is not None else -1
            if not intel.token_fresh(t, s.now(), snap.get("fetched_at")): flags.append("stale")
            if t.get("chain_scam") not in (0, None, -1): flags.append("scam")
            if t.get("mint_authority") not in (0, None): flags.append("mint")
            if t.get("freeze_authority") not in (0, None): flags.append("freeze")
            if t.get("has_social"): flags.append("social")
            kr = t.get("kraken_pair") or "-"
            s.say(f"{t.get('rank') or 0:3} {(t.get('symbol') or '-'):10} {kr:10} {token_age:8} {t.get('price') or 0:12.6g} {t.get('volume') or 0:10.4g} {t.get('liquidity') or 0:10.4g} {t.get('holders') or 0:8} {t.get('momentum') or 0:7.2f} {' '.join(flags)}")
        if listed: s.say("Kraken fresh: " + " ".join(t["symbol"] for t in listed))
        else: s.say("None of the fresh trending tokens have a Kraken USD pair")
        s.say("INTEL_LIVE_ENABLED is hard-false. Live trading ignores AutoSnipe intel.")
        s.show_products([t["symbol"] for t in mapped if t.get("symbol")])

    def show_products(s, coins=None):
        live.load_dotenv()
        try: pairs = live.asset_pairs()
        except Exception as e: s.say(f"AssetPairs unavailable: {live.redact(e)}"); pairs = {}
        try: instruments = live.futures_instruments()
        except Exception as e: s.say(f"futures instruments unavailable: {live.redact(e)}"); instruments = []
        try: names = coins or s.coins()
        except Exception: names = coins or list(m.COINS)
        s.say(f"{'coin':10} {'spot':12} {'margin':8} {'perp':16} {'perp max':8}")
        for coin in names:
            pick_spot = live.map_product(coin, pairs, instruments, leverage=1, prefer_perp=False)
            pick_perp = live.perp_for(instruments, coin)
            _, info = live.spot_pair_info(pairs, coin)
            margin = max(info.get("leverage_buy") or [0]) if info else 0
            s.say(f"{coin:10} {(pick_spot.get('symbol') or '-'):12} {margin or '-':8} {(pick_perp or {}).get('symbol') or '-':16} {(live.perp_max_leverage(pick_perp) if pick_perp else '-'):8}")
        s.say(live.CFD_NOTE)

    def kill(s):
        s.file("STOP").touch(); s.file("KILL_LIVE").touch()
        s.say("Kill switch on. Paper and live trading are halted.")

    def show_signals(s, rest):
        from signals.engine import collect_symbol, scan_symbols
        from signals.evaluate import eval_signals, print_report
        from signals.gate import live_decision, load_paper_trades, validation_report
        if rest == ["eval"]:
            print_report(eval_signals(s.data)); return
        if rest == ["scan"]:
            try: s.pairs(); names = s.coins()
            except Exception: names = list(m.COINS)
            rows = scan_symbols(names, data=s.data, now=s.now())
        elif len(rest) == 1:
            rows = [collect_symbol(rest[0].upper().removesuffix("/USD"), data=s.data, now=s.now())]
        else:
            raise m.CliError("use: signals SYMBOL, signals scan, or signals eval")
        report = validation_report(load_paper_trades(s.data / "sniper.sqlite"))
        s.say(f"{'coin':10} {'sent':>7} {'whale':>7} {'conf':>6} {'risk':5} sources")
        for row in rows:
            sent = "na" if row.get("sentiment") is None else f"{row['sentiment']:+.2f}"
            whale = "na" if row.get("whale") is None else f"{row['whale']:+.2f}"
            src = ",".join((row.get("used_sentiment") or []) + (row.get("used_whale") or [])) or "none"
            s.say(f"{row.get('symbol','?'):10} {sent:>7} {whale:>7} {row.get('confidence') or 0:6.2f} {'OFF' if row.get('risk_off') else '-':5} {src}")
            gate = live_decision(row, report)
            s.say(f"           live: {gate['action']} ({gate['reason']})")
        s.say("Missing data is no signal, not a zero. Live orders stay unchanged unless SIGNALS_LIVE_ENABLED=1 and validation passes.")

    def show_ml(s, rest):
        from ml.train import eval_bundle, predict_symbol, print_eval, train_symbol
        if not rest: raise m.CliError("use: ml train SYMBOL, ml eval, or ml predict SYMBOL")
        if rest[0] == "train":
            if len(rest) < 2: raise m.CliError("use: ml train SYMBOL")
            try: s.pairs()
            except Exception: pass
            try:
                from features.ohlcv import refresh
                refresh(rest[1].upper(), "5m", "spot", data=s.data, now=s.now())
            except Exception as e:
                s.say(f"OHLCV refresh skipped: {e}")
            train_symbol(rest[1].upper(), data=s.data, tune=os.environ.get("ML_TUNE", "1") != "0")
            print_eval(eval_bundle(s.data)); return
        if rest[0] == "eval":
            print_eval(eval_bundle(s.data)); return
        if rest[0] == "predict":
            if len(rest) < 2: raise m.CliError("use: ml predict SYMBOL")
            print_eval(predict_symbol(rest[1].upper(), data=s.data)); return
        raise m.CliError("use: ml train SYMBOL, ml eval, or ml predict SYMBOL")


def main(a=None):
    p = argparse.ArgumentParser(description="Memecoin-Manager. Paper and live modes.", epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("do", choices="setup start stop status market coins pause resume close trades log report scan work intel products signals ml kill".split(), metavar="command")
    p.add_argument("rest", nargs="*"); p.add_argument("--minutes", type=float); p.add_argument("--dollars", type=float, default=1000); p.add_argument("--last", type=int, default=20)
    o = p.parse_args(a); s = Manager(bot=o.do == "work")
    if o.do == "coins":
        s.pairs()
        if o.rest and (o.rest[0] not in ("add", "remove") or len(o.rest) < 2): p.error("use: coins, coins add NAME, or coins remove NAME")
        if o.rest: s.change(o.rest[0], o.rest[1:])
        s.say(f"{len(s.coins())} coins: {' '.join(s.coins())}")
    elif o.do == "close":
        if len(o.rest) != 1: p.error("use: close NAME, or close all")
        s.close(o.rest[0])
    elif o.do == "intel":
        if o.rest not in ([], ["refresh"]): p.error("use: intel, or intel refresh")
        s.show_intel(refresh=o.rest == ["refresh"])
    elif o.do == "products":
        try: s.pairs()
        except m.CliError: pass
        s.show_products()
    elif o.do == "kill":
        s.kill()
    elif o.do == "signals":
        s.show_signals(o.rest)
    elif o.do == "ml":
        s.show_ml(o.rest)
    elif o.rest: p.error(f"{o.do} takes no extra words")
    elif o.do == "scan": s.paper(); s.pairs(); s.say(f"{s.step(act=False)} trades found. Nothing was placed")
    else: {"setup": lambda: s.setup(o.dollars), "start": lambda: s.start(o.minutes), "stop": s.stop, "status": s.status, "market": s.market, "pause": lambda: s.pause(True), "resume": lambda: s.pause(False),
           "trades": lambda: s.trades(o.last), "log": lambda: s.history(o.last), "report": s.report, "work": lambda: s.work(o.minutes)}[o.do]()
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except m.CliError as e: print("Stopped:", e); sys.exit(1)
    except KeyboardInterrupt: print("Stopped"); sys.exit(0)
