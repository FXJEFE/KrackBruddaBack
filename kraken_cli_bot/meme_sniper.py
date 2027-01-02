#!/usr/bin/env python3
"""Memecoin sniper for the Kraken CLI. PAPER ONLY: there is no live mode in this file.

It looks for two things on Kraken spot: a memecoin that breaks out on heavy volume, and a USD pair that was just listed.
It trades play money in a Kraken CLI paper workspace and writes every trade to a small database, so the idea can be judged.

  python3 meme_sniper.py setup     make the paper workspace (1,000 play dollars) and remember today's listings
  python3 meme_sniper.py replay    run the same rules over the last bars Kraken has, after costs. Places nothing
  python3 meme_sniper.py scan      one look at the market. Shows what it would do. Places nothing
  python3 meme_sniper.py run       trade on paper until Ctrl+C. Add --minutes 60 to stop by itself
  python3 meme_sniper.py report    results so far

Stop new trades at once: create a file called STOP in the data folder (or use the bridge's kill switch).
"""
import argparse, json, math, os, sqlite3, statistics, subprocess, sys, time, urllib.request
from pathlib import Path

import autosnipe_intel as intel
from signals.config import features_enabled, signals_enabled

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("SNIPER_DATA", HERE.parent / "data" / "meme_sniper"))
KILL = HERE.parent / "data" / "kill_switch.json"
CLI = os.environ.get("KRAKEN_BIN", "kraken")
WS = "meme-sniper"

COINS = "DOGE SHIB PEPE WIF BONK FLOKI TRUMP MELANIA FARTCOIN PENGU POPCAT MOG TURBO MEW SPX PNUT GIGA BRETT MOODENG GOAT PONKE NEIRO BOME CHILLGUY".split()
NOT_MEME = set("USDT USDC USDG DAI PYUSD EURC RLUSD TUSD USD1 USDS EUR GBP AUD CAD CHF JPY XBT BTC ETH".split())

RULES = dict(
    bar=5, lookback=20, new_min_bars=6, new_hours=24,          # five minute bars, breakout of the last 20
    vol_x=3.0, close_top=.6, chase_atr=2.0,                    # volume 3x normal, closes strong, not already run away
    stop_atr=1.5, target_atr=2.5, max_hold_h=4,
    vol_usd=1_000_000, vol_usd_new=250_000, spread=.004, depth_x=5, coinbase_gap=.01, btc_drop=-.015,
    risk=.0075, day_stop=.045, max_open=3, max_share=.2,       # 0.75% per trade; planned loss for a day stays under 5%
    losses_defensive=2, losses_pause=3, pause_h=1, coin_rest_h=2,
    fee=.004, slip=.002, cost_x=2.0,                          # Kraken taker fee; the target must pay the costs twice over
    intel=0 if os.environ.get("INTEL") == "0" else 1, intel_score=1 if os.environ.get("INTEL_SCORE") == "1" else 0,
    intel_filter=1 if os.environ.get("INTEL_FILTER") == "1" else 0, intel_ttl=int(os.environ.get("INTEL_TTL", "3600")),
    intel_max_age=int(os.environ.get("INTEL_MAX_AGE_SEC", "14400")),
    intel_boost=0.5, intel_min_momentum=-50)

ALLOWED = {("pairs",), ("ticker",), ("ohlc",), ("orderbook",), ("workspace", "create"), ("workspace", "list"),
           ("paper", "buy"), ("paper", "sell"), ("paper", "cancel"), ("paper", "balance"), ("paper", "status")}


class CliError(Exception): pass


def coin_of(pair):
    """Kraken answers DOGE as XDGUSD and Bitcoin as XXBTZUSD. Give back the everyday name."""
    c = pair.replace("/", "").removesuffix("USD"); c = {"XXBTZ": "XBT", "XETHZ": "ETH", "XXDG": "XDG"}.get(c, c)
    return {"XBT": "BTC", "XDG": "DOGE"}.get(c, c)


def kraken(*args):
    """The only door to the CLI. Anything that is not market data or a paper LIMIT order stops here."""
    a = [str(x) for x in args]
    if (a[0],) not in ALLOWED and tuple(a[:2]) not in ALLOWED: raise CliError(f"blocked: kraken {' '.join(a[:2])} is not on the paper list")
    if a[:2] in (["paper", "buy"], ["paper", "sell"]) and a[4:6] != ["--type", "limit"]: raise CliError("blocked: limit orders only")
    env = {k: v for k, v in os.environ.items() if not (k.startswith("KRAKEN") and any(w in k for w in ("KEY", "SECRET", "OTP", "WORKSPACE")))}
    cmd = [CLI, *(["--workspace", WS] if a[0] == "paper" else []), *a, "-o", "json"]
    for n in range(3):
        try: p = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env); out = json.loads(p.stdout or "null")
        except FileNotFoundError: raise CliError("the kraken command is not installed (see install_wsl.sh)")
        except subprocess.TimeoutExpired: out = {"error": "network", "message": "no answer in 30 seconds"}
        except ValueError: out = {"error": "api", "message": (p.stdout or p.stderr)[:200]}
        if out is None: out = {"error": "api", "message": "empty answer"}
        if not (isinstance(out, dict) and out.get("error")): return out
        # an order is never sent twice: after a lost answer the balance check in tidy() finds out what happened
        if out["error"] not in ("rate_limit", "network") or a[:2] in (["paper", "buy"], ["paper", "sell"]): break
        time.sleep(2 * (n + 1))
    raise CliError(f"{out['error']}: {out.get('message', '')}")


def coinbase(coin):
    """Coinbase price for the same coin, or None when it is not listed there or does not answer."""
    try:
        q = urllib.request.Request(f"https://api.exchange.coinbase.com/products/{coin}-USD/ticker", headers={"User-Agent": "meme-sniper"})
        return float(json.load(urllib.request.urlopen(q, timeout=6))["price"])
    except Exception: return None


# ---------- rules. The same functions are used by replay, scan and run ----------

def atr(b, n=14):
    tr = [max(x["high"] - x["low"], abs(x["high"] - p["close"]), abs(x["low"] - p["close"])) for p, x in zip(b[-n - 1:], b[-n:])]
    return sum(tr) / len(tr) if tr else 0


def signal(b, new=False, r=RULES):
    """b = closed bars, oldest first. Returns (True, facts) or (False, the reason in plain words)."""
    need = r["new_min_bars"] if new else r["lookback"] + 1
    if len(b) < max(need, 3): return False, f"only {len(b)} closed bars"
    x, old = b[-1], b[-r["lookback"] - 1:-1]
    top, a = max(o["high"] for o in old), atr(b[:-1]); rng = x["high"] - x["low"]; vol = statistics.median(o["volume"] for o in old)
    if a <= 0 or rng <= 0: return False, "no movement"
    if x["close"] <= top: return False, "no breakout"
    if x["volume"] < r["vol_x"] * vol: return False, f"volume only {x['volume'] / vol if vol else 0:.1f}x normal"
    if (x["close"] - x["low"]) / rng < r["close_top"]: return False, "sold off before the bar closed"
    if x["close"] > top + r["chase_atr"] * a: return False, "already ran too far"
    cost = 2 * (r["fee"] + r["slip"])
    if r["target_atr"] * a / x["close"] < r["cost_x"] * cost: return False, "the move is too small to pay the fees"
    return True, {"atr": a, "price": x["close"], "time": x["time"], "vol_x": x["volume"] / vol if vol else 0}


def size(equity, price, stop, spread, risk, r=RULES):
    """Coins to buy so that a stop-out costs `risk` dollars INCLUDING both fees, slippage and the spread."""
    per_dollar = (price - stop) / price + 2 * (r["fee"] + r["slip"]) + spread
    return min(risk / per_dollar, r["max_share"] * equity) / price


def replay(b, r=RULES):
    """Every trade the rules would have made on these bars. Entry on the next open. If one bar touches both stop and target, it counts as a loss."""
    out, i, c = [], r["lookback"] + 1, r["fee"] + r["slip"]
    while i < len(b) - 1:
        ok, f = signal(b[max(0, i - r["lookback"] - 15):i + 1], r=r)
        if not ok: i += 1; continue
        e = b[i + 1]["open"]; stop, target = e - r["stop_atr"] * f["atr"], e + r["target_atr"] * f["atr"]; last = min(len(b) - 1, i + int(r["max_hold_h"] * 60 / r["bar"]))
        for j in range(i + 1, last + 1):
            x = b[j]
            if x["low"] <= stop: px, why = min(stop, x["open"]), "stop"; break
            if x["high"] >= target: px, why = target, "target"; break
        else: px, why = b[last]["close"], "time"
        net = px * (1 - c) / (e * (1 + c)) - 1; out.append({"r": net / ((e - stop) / e + 2 * c), "why": why, "net": net}); i = j + 1
    return out


# ---------- the paper account ----------

class Sniper:
    def __init__(s, cli=kraken, now=time.time, check=coinbase, rest=1.1, data=None, say=print, rules=None, intel_load=None):
        s.k, s.now, s.check, s.rest, s.say, s.r = cli, now, check, rest, say, dict(RULES, **(rules or {}))
        s.data = Path(data or DATA); s.data.mkdir(parents=True, exist_ok=True); s.did = {}
        s.intel_load, s.intel, s.intel_err = intel_load, None, None
        s.signals_load, s.fused, s.features = None, {}, {}
        s.db = sqlite3.connect(s.data / "sniper.sqlite"); s.db.row_factory = sqlite3.Row
        s.db.executescript("""create table if not exists trades(id integer primary key, coin, kind, opened real, qty real, entry real, cost real, stop real, target real, risk real,
            closed real, exit real, pnl real, r real, why, gap real); create table if not exists seen(pair primary key, first real); create table if not exists days(day primary key, equity real);
            create table if not exists log(t real, coin, what)""")
        cols = {x[1] for x in s.db.execute("pragma table_info(trades)")}
        if "intel" not in cols: s.db.execute("alter table trades add column intel"); s.db.commit()
        if "mode" not in cols: s.db.execute("alter table trades add column mode"); s.db.commit()
        if "product" not in cols: s.db.execute("alter table trades add column product"); s.db.commit()
        if "leverage" not in cols: s.db.execute("alter table trades add column leverage"); s.db.commit()

    def note(s, coin, what): s.db.execute("insert into log values(?,?,?)", (s.now(), coin, what)); s.db.commit(); s.say(time.strftime("%H:%M:%S", time.localtime(s.now())), coin.ljust(9), what)
    def open(s): return s.db.execute("select * from trades where closed is null").fetchall()
    def day(s): return time.strftime("%Y-%m-%d", time.gmtime(s.now()))
    def stopped(s): return (s.data / "STOP").exists() or KILL.exists()

    def paper(s):
        """Refuse to go on unless the workspace says, in Kraken's own words, that it is paper."""
        w = {x["name"]: x["mode"] for x in s.k("workspace", "list")["workspaces"]}
        if WS not in w: raise CliError("no paper workspace yet. Run: python3 meme_sniper.py setup")
        if w[WS] != "paper": raise CliError(f"workspace {WS} is '{w[WS]}', not paper. Stopping")

    def setup(s, dollars=1000):
        if WS not in [x["name"] for x in s.k("workspace", "list")["workspaces"]]:
            s.k("workspace", "create", WS, "--mode", "paper", "--capital", dollars, "--currency", "USD", "--maker-fee-rate", s.r["fee"], "--taker-fee-rate", s.r["fee"], "--slippage-rate", s.r["slip"])
        s.paper(); s.pairs(); s.say(f"Paper workspace '{WS}' is ready with play money. {len(s.info)} USD pairs remembered, {len(s.coins())} memecoins found")

    def pairs(s):
        p = s.k("pairs"); first = not s.db.execute("select 1 from seen").fetchone(); t = s.now()
        s.info = {n.split("/")[0]: v for n, v in p.items() if n.endswith("/USD") and v.get("status") == "online"}
        for c in s.info: s.db.execute("insert or ignore into seen values(?,?)", (c, 0 if first else t))     # everything on day one is old
        s.db.commit(); s.new = {x[0] for x in s.db.execute("select pair from seen where first>?", (t - s.r["new_hours"] * 3600,))} & set(s.info) - NOT_MEME
        s.load_intel()
    def paper_intel_allowed(s):
        """Paper may use intel. Live mode never does. INTEL_LIVE_ENABLED is hard-false."""
        if intel.INTEL_LIVE_ENABLED: return False
        return os.environ.get("TRADE_MODE", "both") != "live"
    def load_intel(s, force=False):
        if not s.r.get("intel") or not s.paper_intel_allowed():
            s.intel, s.intel_err = None, None; return None
        try:
            if s.intel_load: snap, err = s.intel_load(force=force)
            else: snap, err = intel.snapshot(s.data, force=force)
        except Exception as e: snap, err = intel.load_cache(s.data), f"AutoSnipe intel unavailable: {e}"
        s.intel_err = err
        if snap and s.now() - (snap.get("fetched_at") or 0) <= s.r["intel_ttl"]:
            fresh = intel.apply_freshness(snap, s.now(), s.r.get("intel_max_age"))
            if not fresh or fresh.get("missing"):
                s.intel = None
                s.intel_err = "AutoSnipe intel missing: no rows inside INTEL_MAX_AGE_SEC"
                s.say("WARNING: AutoSnipe intel is missing or stale. Paper trading continues without a trending signal.")
                return None
            names = set(s.info) | {{"XDG": "DOGE", "XBT": "BTC"}.get(c, c) for c in s.info}
            mapped = intel.map_to_kraken(fresh.get("tokens") or [], {c + "/USD": {"status": "online"} for c in names})
            s.intel = dict(fresh, tokens=mapped, by_symbol=intel.by_symbol(mapped))
        else:
            s.intel = None
            if snap: s.intel_err = s.intel_err or "trending cache is older than the watch-list TTL"
        return s.intel
    def intel_for(s, coin):
        if not s.intel: return None
        return (s.intel.get("by_symbol") or {}).get(coin)
    def paper_signals_allowed(s):
        return signals_enabled() and os.environ.get("TRADE_MODE", "both") != "live"
    def paper_features_allowed(s):
        return features_enabled() and os.environ.get("TRADE_MODE", "both") != "live"
    def signal_for(s, coin):
        if coin in s.fused: return s.fused[coin]
        try:
            if s.signals_load: fused = s.signals_load(coin)
            else:
                from signals.engine import collect_symbol
                fused = collect_symbol(coin, data=s.data, now=s.now())
        except Exception as e:
            fused = {"symbol": coin, "missing": True, "sentiment": None, "whale": None, "risk_off": False, "error": str(e)}
        s.fused[coin] = fused
        return fused
    def feature_for(s, coin):
        if coin in s.features: return s.features[coin]
        try:
            from features.ohlcv import refresh
            from features.store import build_row, save_row
            snap = refresh(coin, "5m", "spot", data=s.data, now=s.now())
            fused = s.fused.get(coin) or {}
            row = build_row(coin, snap.get("bars") or [], "5m", data=s.data, now=s.now())
            save_row(row, s.data)
        except Exception:
            row = None
        s.features[coin] = row
        return row
    def intel_coins(s):
        if not s.intel: return []
        out = []
        for c, tok in (s.intel.get("by_symbol") or {}).items():
            listed = c if c in s.info else {"DOGE": "XDG", "BTC": "XBT"}.get(c)
            if tok.get("kraken_listed") and listed in s.info and listed not in NOT_MEME and c not in NOT_MEME:
                out.append(listed if listed in s.info else c)
        return out
    def coins(s, use_intel=True):
        base = [c for c in COINS if c in s.info] + sorted(s.new - set(COINS))
        extra = [c for c in s.intel_coins() if c not in base] if use_intel and s.paper_intel_allowed() else []
        return base + extra

    def tickers(s, coins):
        out = {}
        for i in range(0, len(coins), 20): out.update({coin_of(k): v for k, v in s.k("ticker", *[c + "USD" for c in coins[i:i + 20]]).items()})
        for c in set(coins) - set(out): s.note(c, "Kraken gave no price for this coin")
        return out
    def bars(s, coin):
        b = [{k: float(v) for k, v in x.items()} for x in s.k("ohlc", coin + "USD", "--interval", s.r["bar"])["candles"]]; time.sleep(s.rest)
        return [x for x in b if x["time"] + s.r["bar"] * 60 <= s.now()]                                     # never judge a bar that is still moving

    def equity(s): return float(s.k("paper", "status")["current_value"])

    def room(s, eq):
        """Dollars that may be risked on the next trade, or (0, why not)."""
        r, t = s.r, s.now(); s.db.execute("insert or ignore into days values(?,?)", (s.day(), eq)); s.db.commit()
        start = s.db.execute("select equity from days where day=?", (s.day(),)).fetchone()[0]; op = s.open()
        if s.stopped(): return 0, "STOP file or kill switch is on"
        last = s.db.execute("select pnl, closed from trades where closed is not null order by closed desc, id desc limit ?", (r["losses_pause"],)).fetchall()
        run = next((i for i, x in enumerate(last) if x["pnl"] >= 0), len(last))
        if run >= r["losses_pause"] and t - last[0]["closed"] < r["pause_h"] * 3600: return 0, f"{run} losses in a row, resting an hour"
        slow = run >= r["losses_defensive"]
        if len(op) >= (1 if slow else r["max_open"]): return 0, "enough open trades"
        risk = r["risk"] * eq * (.5 if slow else 1)
        lost = max(0, start - eq) + sum(x["risk"] for x in op)                                               # today's loss plus everything that can still be lost
        if lost + risk > r["day_stop"] * start: return 0, "daily limit"
        return risk, "defensive" if slow else "ok"

    def look(s, coin, tick, eq, risk):
        """Every check between a signal and an order. Returns (plan, None) or (None, reason)."""
        r, new = s.r, coin in s.new
        rules, tip = dict(r), (s.intel_for(coin) if s.paper_intel_allowed() else None)
        if r.get("intel_score") and tip and tip.get("kraken_listed"):
            rules["vol_x"] = max(1.5, r["vol_x"] - r["intel_boost"] * max(0, 11 - (tip.get("rank") or 11)) / 10)
        ok, f = signal(s.bars(coin), new, rules)
        if not ok: return None, f
        if s.intel and r.get("intel_score") and r.get("intel_filter") and not (tip and tip.get("kraken_listed")):
            return None, "not on the AutoSnipe trending list"
        if s.intel and r.get("intel_score") and tip and tip.get("momentum") is not None and tip["momentum"] < r["intel_min_momentum"]:
            return None, f"trending momentum {tip['momentum']:.1f}% is too weak"
        if s.now() - f["time"] > 3 * r["bar"] * 60: return None, "the last bar is old"
        bid, ask = float(tick["bid_price"]), float(tick["ask_price"]); mid = (bid + ask) / 2; spread = (ask - bid) / mid
        if float(tick["volume_24h"]) * float(tick["vwap_24h"]) < (r["vol_usd_new"] if new else r["vol_usd"]): return None, "too little traded in a day"
        if spread > r["spread"]: return None, f"spread {spread:.2%} is too wide"
        if ask > f["price"] + f["atr"]: return None, "price moved away"
        stop, target = ask - r["stop_atr"] * f["atr"], ask + r["target_atr"] * f["atr"]
        if stop <= 0: return None, "stop below zero"
        i = s.info[coin]; step = 10 ** int(i["lot_decimals"]); qty = math.floor(size(eq, ask, stop, spread, risk, r) * step) / step
        if qty < float(i["ordermin"]) or qty * ask < float(i["costmin"]): return None, "below Kraken's smallest order"
        book = s.k("orderbook", coin + "USD", "--count", 100); near = lambda side, ok: sum(float(x["price"]) * float(x["volume"]) for x in book[side] if ok(float(x["price"])))
        if min(near("asks", lambda p: p <= ask * 1.005), near("bids", lambda p: p >= bid * .99)) < r["depth_x"] * qty * ask: return None, "order book too thin"
        cb = s.check(coin); gap = mid / cb - 1 if cb else None
        if gap is not None and abs(gap) > r["coinbase_gap"]: return None, f"Kraken and Coinbase disagree by {gap:+.1%}"
        fused = s.signal_for(coin) if s.paper_signals_allowed() else None
        if fused and fused.get("risk_off"):
            return None, "risk-off: " + "; ".join(fused.get("risk_reasons") or ["pump-dump"])
        feat = s.feature_for(coin) if s.paper_features_allowed() else None
        if feat and feat.get("garch_regime") == "high" and os.environ.get("GARCH_BLOCK_HIGH", "0") == "1":
            return None, "GARCH vol regime is high"
        ml_note = None
        if os.environ.get("ML", "0") == "1":
            try:
                from ml.decide import decide
                ml_note = decide(feat, fused=fused, data=s.data)
                if not ml_note.get("paper_may_open"):
                    return None, "ml abstain: " + str(ml_note.get("reason"))
            except Exception as e:
                return None, "ml abstain: " + str(e)
        note = None
        if tip:
            note = {k: tip.get(k) for k in ("rank", "rank_index", "symbol", "name", "chain", "token_address", "price", "price_change_pct",
                                            "volume", "liquidity", "market_cap", "holders", "age_seconds", "momentum", "has_social",
                                            "mint_authority", "freeze_authority", "lp_burn", "chain_scam", "kraken_pair",
                                            "last_updated")}
            if s.intel: note["snapshot_age_sec"] = s.intel.get("snapshot_age_sec")
            if tip.get("last_updated") is not None:
                ts = intel.observed_at(tip, (s.intel or {}).get("fetched_at"))
                note["token_age_sec"] = (s.now() - ts) if ts is not None else None
        if fused or feat or ml_note:
            note = dict(note or {})
            if fused: note["signals"] = {k: fused.get(k) for k in ("sentiment", "whale", "confidence", "risk_off", "missing", "used_sentiment", "used_whale")}
            if feat: note["features"] = {k: feat.get(k) for k in ("rsi", "atr", "garch_vol", "garch_regime", "garch_size_mult", "volume_z", "vwap_dist")}
            if ml_note: note["ml"] = {k: ml_note.get(k) for k in ("take", "reason", "confidence")}
        if feat and feat.get("garch_stop"):
            stop = max(stop, ask - float(feat["garch_stop"])) if feat["garch_stop"] < ask else stop
        if feat and feat.get("garch_size_mult"):
            qty = math.floor(qty * float(feat["garch_size_mult"]) * step) / step
            if qty < float(i["ordermin"]) or qty * ask < float(i["costmin"]): return None, "below Kraken's smallest order"
        return dict(coin=coin, kind="new listing" if new else "breakout", qty=qty, ask=ask, stop=stop, target=target, gap=gap, vol_x=f["vol_x"], places=int(i["pair_decimals"]), intel=note), None

    @staticmethod
    def num(x, places): return f"{x:.{places}f}"
    def places(s, coin): return int(s.info.get(coin, {}).get("pair_decimals", 10))

    def buy(s, p):
        o = s.k("paper", "buy", p["coin"] + "USD", s.num(p["qty"], 8), "--type", "limit", "--price", s.num(p["ask"] * 1.004, p["places"]), "--reason", p["kind"])
        if o.get("action") != "limit_order_filled": s.k("paper", "cancel", o["order_id"]); return s.note(p["coin"], "not filled at the limit, order cancelled")
        e, q, fee = float(o["price"]), float(o["volume"]), float(o["fee"]); move = e - p["ask"]; stop, target = p["stop"] + move, p["target"] + move
        risk = q * (e - stop) + fee + q * stop * (s.r["fee"] + s.r["slip"])
        blob = json.dumps(p.get("intel")) if p.get("intel") else None
        s.db.execute("insert into trades(coin,kind,opened,qty,entry,cost,stop,target,risk,gap,intel,mode,product,leverage) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (p["coin"], p["kind"], s.now(), q, e, q * e + fee, stop, target, risk, p["gap"], blob, "paper", "spot", 1))
        extra = ""
        if p.get("intel"):
            t = p["intel"]; extra = f"  intel rank {t.get('rank')} mom {t.get('momentum')} holders {t.get('holders')}"
        s.note(p["coin"], f"PAPER BUY  {q:,.4f} at {e:.8g}  stop {stop:.8g}  target {target:.8g}  risk ${risk:.2f}  ({p['kind']}, volume {p['vol_x']:.1f}x){extra}")

    def sell(s, t, bid, why):
        o = s.k("paper", "sell", t["coin"] + "USD", s.num(t["qty"], 8), "--type", "limit", "--price", s.num(bid * .98, s.places(t["coin"])), "--reason", why)
        if o.get("action") != "limit_order_filled": s.k("paper", "cancel", o["order_id"]); return s.note(t["coin"], "sell did not fill, trying again")
        got = float(o["price"]) * float(o["volume"]) - float(o["fee"]); pnl = got - t["cost"]
        s.db.execute("update trades set closed=?, exit=?, pnl=?, r=?, why=? where id=?", (s.now(), float(o["price"]), pnl, pnl / t["risk"], why, t["id"]))
        s.note(t["coin"], f"PAPER SELL at {float(o['price']):.8g}  {why}  {pnl:+.2f} dollars ({pnl / t['risk']:+.2f} R)")

    def tidy(s):
        """After a crash or a lost answer: sell coins the journal does not know, and close journal rows whose coins are gone."""
        have = {c: float(v["total"]) for c, v in s.k("paper", "balance")["balances"].items() if c != "USD" and float(v["total"]) > 0}; known = {}
        for t in s.open(): known[t["coin"]] = known.get(t["coin"], 0) + t["qty"]
        for t in s.open():
            if have.get(t["coin"], 0) < known[t["coin"]] * .999: s.db.execute("update trades set closed=?, exit=entry, pnl=0, r=0, why='lost' where id=?", (s.now(), t["id"])); s.note(t["coin"], "in the journal but not in the account. Row closed, left out of the report")
        for c, q in have.items():
            extra = q - known.get(c, 0)
            if extra > q * .001 and c in s.info:
                bid = float(s.tickers([c])[c]["bid_price"]); o = s.k("paper", "sell", c + "USD", s.num(extra, 8), "--type", "limit", "--price", s.num(bid * .98, s.places(c)), "--reason", "unknown position")
                s.note(c, f"found {extra:,.4f} coins the journal does not know. Sold on paper ({o.get('action')})")

    def manage(s, tick):
        for t in s.open():
            v = tick.get(t["coin"])
            if not v: s.note(t["coin"], "no price, cannot check the stop"); continue
            bid = float(v["bid_price"]); why = "stop" if bid <= t["stop"] else "target" if bid >= t["target"] else "time" if s.now() - t["opened"] > s.r["max_hold_h"] * 3600 else None
            if why: s.sell(t, bid, why)

    def step(s, act=True):
        """One look: first the open trades, then new ones. act=False shows the decision and places nothing."""
        coins = s.coins(); held = [t["coin"] for t in s.open()]; tick = s.tickers(sorted({*coins, *held, "BTC"} & set(s.info)))
        if act: s.manage(tick)
        eq = s.equity(); slot = int(s.now() // (s.r["bar"] * 60)); btc = None; found = 0
        for c in coins:
            if c not in tick or act and s.did.get(c) == slot: continue
            risk, why = s.room(eq)
            if not risk:
                if s.did.get("why") != why: s.did["why"] = why; s.note("-", f"no new trades: {why}")
                break
            s.did["why"] = None; s.did[c] = slot
            if c in [t["coin"] for t in s.open()] or s.db.execute("select 1 from trades where coin=? and closed>?", (c, s.now() - s.r["coin_rest_h"] * 3600)).fetchone(): continue
            p, no = s.look(c, tick[c], eq, risk)
            if p and btc is None: b = s.bars("BTC"); btc = b[-1]["close"] / b[-13]["close"] - 1 if len(b) > 13 else 0
            if p and btc < s.r["btc_drop"]: p, no = None, f"Bitcoin fell {btc:.1%} in an hour"
            if not p:
                if not act or no not in ("no breakout",) and not no.startswith("volume only"): s.note(c, f"no: {no}")
                continue
            found += 1
            if act: s.buy(p); eq = s.equity()
            else: s.note(c, f"WOULD BUY on paper: {p['qty'] * p['ask']:.2f} dollars at {p['ask']:.8g}, stop {p['stop']:.8g}, target {p['target']:.8g}")
        return found

    def run(s, minutes=None, every=15):
        s.paper(); s.pairs(); s.tidy(); end = s.now() + minutes * 60 if minutes else float("inf"); listed = s.now()
        s.say(f"PAPER ONLY. Watching {len(s.coins())} coins. Ctrl+C to stop, or make a file called STOP in {s.data}")
        while s.now() < end:
            try:
                if s.now() - listed > 60: s.pairs(); listed = s.now()
                s.step()
            except CliError as e: s.note("-", f"trouble: {e}. Trying again")
            time.sleep(every)

    def report(s):
        t = s.db.execute("select * from trades where closed is not null and why!='lost' order by closed").fetchall(); n = len(t); s.say(f"{n} finished paper trades, {len(s.open())} open")
        if not n: return None
        w = [x["r"] for x in t if x["r"] > 0]; l = [-x["r"] for x in t if x["r"] <= 0]; avg = sum(x["r"] for x in t) / n; win = len(w) / n
        need = (sum(l) / len(l)) / (sum(l) / len(l) + sum(w) / len(w)) if w and l else None; dev = statistics.stdev([x["r"] for x in t]) / math.sqrt(n) if n > 1 else 0
        s.say(f"Won {win:.0%}" + (f", needs {need:.0%} to break even" if need else "")); s.say(f"{avg:+.2f} R per trade after fees, {sum(x['pnl'] for x in t):+.2f} play dollars")
        for k in ("breakout", "new listing"):
            g = [x["r"] for x in t if x["kind"] == k]
            if g: s.say(f"  {k}: {len(g)} trades, {sum(g) / len(g):+.2f} R")
        v = "TOO EARLY. Judge it after 100 trades" if n < 100 else "PASSED on paper. Still not proof for real money" if avg - 2 * dev > 0 else "FAILED. It does not make money after fees"
        s.say(v); return dict(n=n, win=win, need=need, avg=avg, verdict=v.split(".")[0])


def main(a=None):
    p = argparse.ArgumentParser(description="Memecoin sniper for the Kraken CLI. Paper money only.", epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("do", choices=["setup", "replay", "scan", "run", "report"]); p.add_argument("--dollars", type=float, default=1000); p.add_argument("--minutes", type=float); p.add_argument("--bar", type=int, choices=[1, 5, 15, 30, 60], default=5)
    o = p.parse_args(a); s = Sniper(rules={"bar": o.bar} if o.do == "replay" else None)
    if o.do == "report": s.report(); return 0
    if o.do == "setup": s.setup(o.dollars); return 0
    if o.do == "run": s.run(o.minutes); return 0
    if o.do == "scan": s.paper(); s.pairs(); s.say(f"{s.step(act=False)} trades found. Nothing was placed"); return 0
    s.pairs(); all_ = []
    for c in s.coins():
        t = replay(s.bars(c), s.r); all_ += t; s.say(f"{c:9} {len(t):3} trades  " + (f"{sum(x['r'] for x in t) / len(t):+.2f} R each after costs" if t else ""))
    n = len(all_); s.say(f"\n{n} trades on Kraken's last 720 bars of {o.bar} minutes" + (f": won {sum(x['r'] > 0 for x in all_) / n:.0%}, {sum(x['r'] for x in all_) / n:+.2f} R each after costs" if n else "")); s.say("A short test. It shows whether the rules work as written, not whether they will make money")
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except CliError as e: print("Stopped:", e); sys.exit(1)
    except KeyboardInterrupt: print("\nStopped. Open paper trades are kept and watched again on the next run"); sys.exit(0)
