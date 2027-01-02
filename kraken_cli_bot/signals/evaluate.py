#!/usr/bin/env python3
"""Join journaled signals and features with forward returns. Prints IC and hit rate."""
import json
import math
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from signals.config import DATA
from signals.journal import connect as sig_db

HORIZONS = {"5m": 300, "1h": 3600, "4h": 14400}


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return num / (dx * dy)


def _hit(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys) if x != 0]
    if not pairs:
        return None
    return sum(1 for x, y in pairs if (x > 0 and y > 0) or (x < 0 and y < 0)) / len(pairs)


def forward_return(prices, t, horizon):
    later = [p for p in prices if p[0] >= t + horizon]
    now = [p for p in prices if p[0] <= t]
    if not later or not now or not now[-1][1]:
        return None
    return later[0][1] / now[-1][1] - 1.0


def load_prices(data):
    db = sig_db(data)
    rows = db.execute("select t, symbol, price from prices order by t").fetchall()
    db.close()
    out = {}
    for r in rows:
        out.setdefault(r["symbol"], []).append((r["t"], r["price"]))
    ohlc = Path(data) / "ohlcv.sqlite"
    if ohlc.exists():
        con = sqlite3.connect(ohlc)
        for sym, ts, close in con.execute("select symbol, ts, close from bars where timeframe='5m' order by ts"):
            out.setdefault(sym, []).append((ts, close))
        con.close()
        for sym in out:
            out[sym] = sorted(set(out[sym]))
    return out


def eval_signals(data=None):
    data = Path(data or DATA)
    db = sig_db(data)
    fused = db.execute("select t, symbol, sentiment, whale, payload from fused order by t").fetchall()
    readings = db.execute("select t, symbol, source, score from readings where missing=0").fetchall()
    db.close()
    prices = load_prices(data)
    report = {"fused": {}, "sources": {}, "features": {}}
    for name, getter in (("sentiment", lambda r: r["sentiment"]), ("whale", lambda r: r["whale"])):
        report["fused"][name] = {}
        for h, sec in HORIZONS.items():
            xs, ys = [], []
            for row in fused:
                score = getter(row)
                ret = forward_return(prices.get(row["symbol"]) or [], row["t"], sec)
                if score is None or ret is None:
                    continue
                xs.append(float(score)); ys.append(float(ret))
            report["fused"][name][h] = {"n": len(xs), "ic": _pearson(xs, ys), "hit": _hit(xs, ys)}
    by_src = {}
    for row in readings:
        by_src.setdefault(row["source"], []).append(row)
    for src, rows in by_src.items():
        report["sources"][src] = {}
        for h, sec in HORIZONS.items():
            xs, ys = [], []
            for row in rows:
                ret = forward_return(prices.get(row["symbol"]) or [], row["t"], sec)
                if row["score"] is None or ret is None:
                    continue
                xs.append(float(row["score"])); ys.append(float(ret))
            report["sources"][src][h] = {"n": len(xs), "ic": _pearson(xs, ys), "hit": _hit(xs, ys)}
    feat_path = data / "features.sqlite"
    if feat_path.exists():
        con = sqlite3.connect(feat_path)
        rows = con.execute("select symbol, ts, payload from features").fetchall()
        con.close()
        keys = set()
        parsed = []
        for sym, ts, payload in rows:
            blob = json.loads(payload)
            parsed.append((sym, ts, blob))
            keys.update(k for k, v in blob.items() if isinstance(v, (int, float)))
        for key in sorted(keys):
            if key in ("ts", "i", "close"):
                continue
            report["features"][key] = {}
            for h, sec in HORIZONS.items():
                xs, ys = [], []
                for sym, ts, blob in parsed:
                    val = blob.get(key)
                    ret = forward_return(prices.get(sym) or [], ts, sec)
                    if val is None or ret is None:
                        continue
                    xs.append(float(val)); ys.append(float(ret))
                report["features"][key][h] = {"n": len(xs), "ic": _pearson(xs, ys), "hit": _hit(xs, ys)}
    return report


def print_report(report):
    def line(title, block):
        print(title)
        for name, hs in block.items():
            bits = []
            for h, st in hs.items():
                ic = "na" if st["ic"] is None else f"{st['ic']:+.3f}"
                hit = "na" if st["hit"] is None else f"{st['hit']:.0%}"
                bits.append(f"{h} n={st['n']} IC={ic} hit={hit}")
            print(f"  {name:18} " + " | ".join(bits))
    line("Fused scores", report.get("fused") or {})
    line("Per source", report.get("sources") or {})
    if report.get("features"):
        line("Features", report["features"])


def main(argv=None):
    argv = argv or sys.argv[1:]
    data = argv[0] if argv else None
    report = eval_signals(data)
    print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
