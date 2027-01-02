#!/usr/bin/env python3
"""Live Kraken trader. Uses signed REST. Dry-run by default. Never logs API keys."""
import json, os, sqlite3, time, urllib.request
from pathlib import Path

import kraken_live as live
import live_risk as risk
import meme_sniper as m

SPOT_OHLC = "https://api.kraken.com/0/public/OHLC"
SPOT_TICKER = "https://api.kraken.com/0/public/Ticker"


def public_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": live.UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


class LiveTrader:
    def __init__(s, data=None, say=print, now=time.time, client=None, fetch_public=None, leverage=None):
        live.load_dotenv()
        s.data = Path(data or m.DATA); s.data.mkdir(parents=True, exist_ok=True)
        s.say, s.now = say, now
        s.client = client or live.KrakenLive()
        s.public = fetch_public or public_json
        s.leverage = float(leverage if leverage is not None else os.environ.get("LIVE_LEVERAGE", "1"))
        s.db = sqlite3.connect(s.data / "sniper.sqlite"); s.db.row_factory = sqlite3.Row
        s.db.execute("""create table if not exists trades(id integer primary key, coin, kind, opened real, qty real, entry real, cost real, stop real, target real, risk real,
            closed real, exit real, pnl real, r real, why, gap real)""")
        cols = {x[1] for x in s.db.execute("pragma table_info(trades)")}
        for col, spec in (("intel", "text"), ("mode", "text"), ("product", "text"), ("leverage", "real")):
            if col not in cols: s.db.execute(f"alter table trades add column {col} {spec}")
        s.db.execute("create table if not exists live_state(k text primary key, v real)")
        s.db.execute("create table if not exists log(t real, coin, what)")
        s.db.commit()
        s.pairs, s.instruments = {}, []

    def note(s, coin, what):
        s.db.execute("insert into log values(?,?,?)", (s.now(), coin, what)); s.db.commit()
        s.say(time.strftime("%H:%M:%S", time.localtime(s.now())), coin.ljust(9), "[live]", what)

    def killed(s):
        return (s.data / "STOP").exists() or (s.data / "KILL_LIVE").exists() or m.KILL.exists()

    def refresh_markets(s):
        try: s.pairs = live.asset_pairs(s.client.fetch)
        except Exception as e: s.note("-", f"AssetPairs unavailable: {live.redact(e)}"); s.pairs = {}
        try: s.instruments = live.futures_instruments(s.client.fetch, demo=False)
        except Exception as e: s.note("-", f"futures instruments unavailable: {live.redact(e)}"); s.instruments = []

    def equity_peak(s, equity):
        row = s.db.execute("select v from live_state where k='peak'").fetchone()
        peak = max(float(row["v"]) if row else equity, equity)
        s.db.execute("insert or replace into live_state values('peak',?)", (peak,))
        day = time.strftime("%Y-%m-%d", time.gmtime(s.now()))
        drow = s.db.execute("select v from live_state where k=?", ("day:" + day,)).fetchone()
        if not drow: s.db.execute("insert into live_state values(?,?)", ("day:" + day, equity)); start = equity
        else: start = float(drow["v"])
        s.db.commit()
        return start, peak

    def available_margin(s):
        bals = None
        try: bals = s.client.spot_balance()
        except Exception as e: s.note("-", f"balance unavailable: {live.redact(e)}")
        if not bals: return None
        usd = bals.get("ZUSD") or bals.get("USD") or 0
        try: return float(usd)
        except (TypeError, ValueError): return None

    def bars(s, pair):
        raw = s.public(f"{SPOT_OHLC}?pair={pair}&interval=5")
        result = raw.get("result") or {}
        rows = next((v for k, v in result.items() if k != "last"), [])
        out = []
        for x in rows:
            out.append({"time": float(x[0]), "open": float(x[1]), "high": float(x[2]), "low": float(x[3]),
                        "close": float(x[4]), "volume": float(x[6])})
        return [b for b in out if b["time"] + 300 <= s.now()]

    def open_live(s):
        return s.db.execute("select * from trades where closed is null and mode='live'").fetchall()

    def choose(s, coin):
        return live.map_product(coin, s.pairs, s.instruments, leverage=s.leverage, prefer_perp=True)

    def place(s, coin, plan):
        pick = s.choose(coin)
        if not pick.get("product"):
            s.note(coin, "no Kraken spot, margin, or perp for this coin"); return None
        if os.environ.get("CFD_ENABLED") == "1":
            s.note(coin, live.CFD_NOTE); return None
        lev = 1.0
        if pick["product"] == "perp":
            lev = live.clamp_leverage(s.leverage, pick["max_leverage"])
        elif pick["product"] == "margin":
            lev = live.clamp_leverage(s.leverage, pick.get("allowed") or [])
        if plan.get("leverage_cap") is not None:
            lev = min(lev, float(plan["leverage_cap"]))
        eq = s.available_margin()
        if eq is None: eq = 1000.0 if s.client.dry_run else 0.0
        start, peak = s.equity_peak(eq or 0)
        ok, info = risk.allow_open(eq or 0, start, peak, plan["ask"], plan["stop"], lev, eq, killed=s.killed())
        if not ok:
            s.note(coin, f"live blocked: {info}"); return None
        qty = float(info)
        if plan.get("size_mult") is not None:
            qty *= float(plan["size_mult"])
        if pick["product"] == "perp":
            order = live.build_futures_order(pick["symbol"], "buy", qty, plan["ask"] * 1.004, leverage=lev)
            result = s.client.add_futures(order)
        else:
            order = live.build_spot_order(pick["symbol"], "buy", qty, plan["ask"] * 1.004,
                                          leverage=lev if pick["product"] == "margin" else None,
                                          validate=s.client.dry_run)
            result = s.client.add_spot(order)
        s.db.execute("""insert into trades(coin,kind,opened,qty,entry,cost,stop,target,risk,gap,intel,mode,product,leverage)
                        values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (coin, plan["kind"], s.now(), qty, plan["ask"], qty * plan["ask"], plan["stop"], plan["target"],
                      qty * abs(plan["ask"] - plan["stop"]), plan.get("gap"), json.dumps(plan.get("intel")),
                      "live", pick["product"], lev))
        s.db.commit()
        s.note(coin, f"LIVE {pick['product']} {lev:g}x qty {qty:.6g} dry_run={result.get('dry_run')} sent={result.get('sent')}")
        return result

    def close(s, trade, price, why):
        pick = s.choose(trade["coin"])
        lev = float(trade["leverage"] or 1)
        if (trade["product"] or "") == "perp" or pick.get("product") == "perp":
            symbol = pick.get("symbol") if pick.get("product") == "perp" else f"PF_{trade['coin']}USD"
            order = live.build_futures_order(symbol, "sell", trade["qty"], price * 0.996, reduce_only=True, leverage=lev)
            result = s.client.add_futures(order)
        else:
            symbol = pick.get("symbol") or (trade["coin"] + "USD")
            order = live.build_spot_order(symbol, "sell", trade["qty"], price * 0.996,
                                          leverage=lev if (trade["product"] == "margin") else None,
                                          validate=s.client.dry_run, reduce_only=True)
            result = s.client.add_spot(order)
        pnl = (price - trade["entry"]) * trade["qty"]
        s.db.execute("update trades set closed=?, exit=?, pnl=?, r=?, why=? where id=?",
                     (s.now(), price, pnl, pnl / trade["risk"] if trade["risk"] else 0, why, trade["id"]))
        s.db.commit()
        s.note(trade["coin"], f"LIVE reduce-only exit {why} dry_run={result.get('dry_run')}")
        return result

    def manage(s):
        for t in s.open_live():
            pair = (t["coin"] + "USD")
            try:
                raw = s.public(f"{SPOT_TICKER}?pair={pair}")
                tick = next(iter((raw.get("result") or {}).values()), {})
                bid = float(tick.get("b", [0])[0] if isinstance(tick.get("b"), list) else tick.get("c", [0])[0])
            except Exception as e:
                s.note(t["coin"], f"no live price: {live.redact(e)}"); continue
            why = "stop" if bid <= t["stop"] else "target" if bid >= t["target"] else "time" if s.now() - t["opened"] > 4 * 3600 else None
            if why: s.close(t, bid, why)

    def step(s, coins):
        if s.killed():
            s.note("-", "live trading halted by kill switch"); return 0
        s.refresh_markets(); s.manage()
        found = 0
        for coin in coins:
            pick = s.choose(coin)
            pair = None
            if pick.get("pair"):
                info = s.pairs.get(pick["pair"]) or {}
                pair = info.get("altname") or pick.get("symbol")
            elif pick.get("product") == "perp":
                pair = coin + "USD"
            if not pair: continue
            try: bars = s.bars(pair)
            except Exception as e:
                s.note(coin, f"ohlc unavailable: {live.redact(e)}"); continue
            ok, facts = m.signal(bars)
            if not ok: continue
            plan = {"kind": "breakout", "ask": facts["price"], "stop": facts["price"] - 1.5 * facts["atr"],
                    "target": facts["price"] + 2.5 * facts["atr"], "gap": None, "intel": None}
            shadow = s.shadow_decision(coin, plan)
            if shadow.get("block"):
                s.note(coin, "live blocked by safety control: " + shadow.get("reason", "risk-off"))
                continue
            if shadow.get("size_mult") is not None and shadow["size_mult"] < 1:
                plan["size_mult"] = shadow["size_mult"]
            if shadow.get("leverage_cap") is not None:
                plan["leverage_cap"] = shadow["leverage_cap"]
            if s.place(coin, plan): found += 1
        return found

    def shadow_decision(s, coin, plan):
        """Record what signals/ML would have done. Live orders stay unchanged unless gates pass.

        Risk-off and high GARCH vol may only reduce or block exposure.
        """
        from signals.gate import live_decision, load_paper_trades, validation_report
        from signals.journal import connect, save_shadow
        fused, feat, ml = None, None, None
        try:
            if os.environ.get("SIGNALS", "1") != "0":
                from signals.engine import collect_symbol
                fused = collect_symbol(coin, data=s.data, now=s.now())
        except Exception as e:
            fused = {"missing": True, "risk_off": False, "error": str(e)}
        try:
            if os.environ.get("FEATURES", "1") != "0":
                from features.ohlcv import refresh
                from features.store import build_row, save_row
                snap = refresh(coin, "5m", "spot", data=s.data, now=s.now())
                feat = build_row(coin, snap.get("bars") or [], "5m", data=s.data, now=s.now())
                save_row(feat, s.data)
        except Exception:
            feat = None
        try:
            if os.environ.get("ML", "0") == "1":
                from ml.decide import decide
                ml = decide(feat, fused=fused, data=s.data)
        except Exception as e:
            ml = {"take": False, "reason": str(e), "live_may_open": False}
        report = validation_report(load_paper_trades(s.data / "sniper.sqlite"))
        gate = live_decision(fused, report)
        size_mult, lev_cap, block, reason = 1.0, None, False, "shadow only"
        if fused and fused.get("risk_off"):
            block, reason = True, "risk-off"
        if feat and feat.get("garch_regime") == "high":
            size_mult = min(size_mult, float(feat.get("garch_size_mult") or 0.5))
            lev_cap = max(1.0, float(s.leverage) * size_mult)
            reason = "high GARCH vol; exposure reduced"
        if ml and not ml.get("take"):
            # Abstain may veto a live open. That reduces exposure.
            block, reason = True, "ml abstain/veto: " + str(ml.get("reason"))
        if gate.get("action") == "allow" and ml and ml.get("live_may_open"):
            reason = "gates passed; live may use signals"
        payload = {"fused": fused, "features": feat, "ml": ml, "gate": gate, "plan": plan}
        try:
            db = connect(s.data)
            save_shadow(db, coin, "block" if block else "shadow", reason, payload, now=s.now())
            db.close()
        except Exception:
            pass
        return {"block": block, "reason": reason, "size_mult": size_mult, "leverage_cap": lev_cap, "gate": gate}
