"""Persist fused signals, mention baselines, and live shadow decisions."""
import json
import sqlite3
import time

from signals.config import data_dir


def connect(data=None):
    db = sqlite3.connect(data_dir(data) / "signals.sqlite")
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        create table if not exists readings(
            t real, symbol text, source text, kind text, score real, confidence real,
            missing integer, payload text
        );
        create table if not exists fused(
            t real, symbol text, sentiment real, whale real, confidence real,
            risk_off integer, missing integer, payload text
        );
        create table if not exists baseline(
            t real, symbol text, source text, mentions real
        );
        create table if not exists shadow(
            t real, symbol text, action text, reason text, payload text
        );
        create table if not exists prices(
            t real, symbol text, price real
        );
        """
    )
    db.commit()
    return db


def mention_history(db, symbol, source, limit=48):
    rows = db.execute(
        "select mentions from baseline where symbol=? and source=? order by t desc limit ?",
        (symbol, source, limit),
    ).fetchall()
    return [r["mentions"] for r in reversed(rows)]


def save_fused(db, fused, readings, now=None):
    now = time.time() if now is None else now
    for r in readings:
        db.execute(
            "insert into readings values(?,?,?,?,?,?,?,?)",
            (now, fused["symbol"], r.source, r.kind, r.score, r.confidence, int(r.missing), json.dumps(r.as_dict())),
        )
        mentions = (r.features or {}).get("mention_count")
        if mentions is not None:
            db.execute("insert into baseline values(?,?,?,?)", (now, fused["symbol"], r.source, mentions))
    db.execute(
        "insert into fused values(?,?,?,?,?,?,?,?)",
        (now, fused["symbol"], fused.get("sentiment"), fused.get("whale"), fused.get("confidence"),
         int(bool(fused.get("risk_off"))), int(bool(fused.get("missing"))), json.dumps(fused)),
    )
    db.commit()


def save_shadow(db, symbol, action, reason, payload, now=None):
    now = time.time() if now is None else now
    db.execute("insert into shadow values(?,?,?,?,?)", (now, symbol, action, reason, json.dumps(payload)))
    db.commit()


def save_price(db, symbol, price, now=None):
    if price is None:
        return
    now = time.time() if now is None else now
    db.execute("insert into prices values(?,?,?)", (now, symbol, float(price)))
    db.commit()


def load_fused(db, symbol=None):
    if symbol:
        return db.execute("select * from fused where symbol=? order by t", (symbol,)).fetchall()
    return db.execute("select * from fused order by t").fetchall()
