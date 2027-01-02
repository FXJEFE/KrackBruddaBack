#!/usr/bin/env python3
"""AutoSnipe trending intel for the paper Kraken CLI bot.

The trending page at https://autosnipe.ai/trending/ is a Svelte app. It does not
ship the list in HTML. The same public Socket.IO feed the page uses
(wiretest.autosnipe.ai, path /sniper-socket) sends the ranked pairs after
switchRoom top_24h / top_6h / top_1h / top_5m. The documented REST API needs
an API key, so this module never asks for one.

robots.txt is not published (the site returns the app shell). Terms limit use
to personal viewing of token data, forbid overloading the service, and forbid
republishing. Fetches are cached, rate limited, and fail soft.
"""
import json, os, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("SNIPER_DATA", HERE.parent / "data" / "meme_sniper"))
PAGE = "https://autosnipe.ai/trending/"
ROBOTS = "https://autosnipe.ai/robots.txt"
TERMS = "https://autosnipe.ai/terms-and-conditions"
SOCKET = "https://wiretest.autosnipe.ai/sniper-socket/"
ROOMS = ("top_24h", "top_6h", "top_1h", "top_5m")
UA = "KrackBruddaBack-intel/1.0 (personal paper bot; +https://github.com/FXJEFE/KrackBruddaBack)"
MIN_INTERVAL = 60          # seconds between live fetches
DEFAULT_TTL = 3600         # watch-list membership
DEFAULT_CACHE_TTL = 300    # reuse a cache this fresh unless refresh is forced
INTEL_MAX_AGE_SEC = int(os.environ.get("INTEL_MAX_AGE_SEC", "14400"))  # 4 hours
FUTURE_SKEW_SEC = 60
# Intentionally hard-false and not read from the environment. Live intel needs a
# documented, authorized data-only API later. Setting INTEL_LIVE_ENABLED=1 does nothing.
INTEL_LIVE_ENABLED = False
CHAIN = {0: "solana"}


class IntelError(Exception):
    pass


def _num(x, default=None):
    if x is None or x == "": return default
    try: return float(x)
    except (TypeError, ValueError): return default


def _int(x, default=None):
    n = _num(x)
    return int(n) if n is not None else default


def _text(x):
    return str(x).strip() if x is not None else ""


def cache_path(data=None):
    return Path(data or DATA) / "autosnipe_trending.json"


def stamp_path(data=None):
    return Path(data or DATA) / "autosnipe_fetch.json"


def _http(url, data=None, method=None, timeout=20, accept="*/*"):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.getheader("content-type") or "", r.read()


def robots_allows(fetch=_http):
    """True when robots.txt is missing, HTML, or does not disallow trending or the socket host."""
    try:
        status, ctype, body = fetch(ROBOTS, timeout=10)
    except Exception:
        return True, "robots.txt could not be read; treating as allowed"
    text = body.decode("utf-8", "replace")
    if status != 200 or "text/html" in ctype or text.lstrip().startswith("<!"):
        return True, "no robots.txt published (site returns the app shell)"
    path, blocked = None, False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line: continue
        key, _, val = line.partition(":")
        key, val = key.strip().lower(), val.strip()
        if key == "user-agent":
            path = val
        elif path in ("*", UA.split("/")[0].lower()) and key == "disallow" and val:
            if val == "/" or "/trending" in val or "sniper-socket" in val:
                blocked = True
    if blocked:
        return False, "robots.txt disallows the trending feed"
    return True, "robots.txt allows the trending feed"


def parse_pairs(payload, sol_price=None, fetched_at=None, room="top_24h"):
    """Turn an AutoSnipe init map into a ranked list of token records."""
    if isinstance(payload, dict) and "tokens" in payload and isinstance(payload["tokens"], dict):
        sol_price = payload.get("sol_price", sol_price)
        fetched_at = payload.get("fetched_at", fetched_at)
        room = payload.get("room", room)
        payload = payload["tokens"]
    if not isinstance(payload, dict):
        raise IntelError("trending payload is not a pair map")
    rows = []
    for key, raw in payload.items():
        if not isinstance(raw, dict): continue
        md = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        symbol = _text(md.get("symbol") or raw.get("symbol")).upper()
        name = _text(md.get("name") or md.get("showName") or raw.get("name") or symbol)
        price = _num(raw.get("currentPrice"))
        supply = _num(md.get("supply") or raw.get("supply"))
        mcap = _num(raw.get("market_cap"))
        if mcap is None and price is not None and supply is not None:
            mcap = price * supply
        liq = _num(raw.get("current_liquidity"), _num(raw.get("liquidity")))
        created = raw.get("pair_created_time")
        block = _int(raw.get("blockTime") or raw.get("openTime"))
        age_s = None
        if fetched_at and block:
            age_s = max(0, int(fetched_at) - block)
        twitter, telegram, website = _text(md.get("twitter")), _text(md.get("telegram")), _text(md.get("website"))
        mint = raw.get("mint_authority", md.get("mint_authority"))
        freeze = raw.get("freeze_authority", md.get("freeze_authority"))
        rec = {
            "rank_index": _int(raw.get("index")),
            "symbol": symbol,
            "name": name,
            "chain": CHAIN.get(_int(raw.get("chain_id"), 0), str(raw.get("chain_id"))),
            "chain_id": _int(raw.get("chain_id"), 0),
            "token_address": _text(raw.get("token_address") or key),
            "pair_address": _text(raw.get("pair_address") or key),
            "price": price,
            "price_usd": price * sol_price if price is not None and sol_price else None,
            "price_change_pct": _num(raw.get("price_change") or raw.get("priceChange") or raw.get("price_change_pct")),
            "volume": _num(raw.get("vol")),
            "volume_usd": (_num(raw.get("vol")) * sol_price) if _num(raw.get("vol")) is not None and sol_price else None,
            "liquidity": liq,
            "liquidity_usd": liq * sol_price if liq is not None and sol_price else None,
            "initial_liquidity": _num(raw.get("liquidity")),
            "market_cap": mcap,
            "market_cap_usd": mcap * sol_price if mcap is not None and sol_price else None,
            "holders": _int(raw.get("holder_count")),
            "age_seconds": age_s,
            "pair_created_time": created,
            "block_time": block,
            "buys": _int(raw.get("buyCount")),
            "sells": _int(raw.get("sellCount")),
            "buy_vol": _num(raw.get("buyVol")),
            "sell_vol": _num(raw.get("sellVol")),
            "vol_1m_change_pct": _num(raw.get("vol_1m_change_pct")),
            "vol_5m_change_pct": _num(raw.get("vol_5m_change_pct")),
            "vol_15m_change_pct": _num(raw.get("vol_15m_change_pct")),
            "vol_1h_change_pct": _num(raw.get("vol_1h_change_pct")),
            "holder_count_1m_pct": _num(raw.get("holder_count_1m_pct")),
            "holder_count_5m_pct": _num(raw.get("holder_count_5m_pct")),
            "holder_count_15m_pct": _num(raw.get("holder_count_15m_pct")),
            "holder_count_1h_pct": _num(raw.get("holder_count_1h_pct")),
            "twitter": twitter or None,
            "telegram": telegram or None,
            "website": website or None,
            "has_social": bool(twitter or telegram or website),
            "mint_authority": mint,
            "freeze_authority": freeze,
            "lp_burn": _num(raw.get("lp_burn"), _num(md.get("lp_burn"))),
            "chain_scam": raw.get("chain_scam"),
            "dev_hold_pct": _num(raw.get("holdings")),
            "migrated_from_pump": raw.get("migrated_from_pump"),
            "is_pump": raw.get("is_pump"),
            "pool_type": raw.get("pool_type"),
            "supply": supply,
            "image": md.get("image"),
            "description": md.get("description"),
            "id": raw.get("id"),
            "last_updated": raw.get("last_updated"),
        }
        rec["momentum"] = rec["vol_5m_change_pct"] if rec["vol_5m_change_pct"] is not None else rec["vol_1h_change_pct"]
        rows.append(rec)
    rows.sort(key=lambda r: (r["rank_index"] is None, r["rank_index"] if r["rank_index"] is not None else 10**9, r["symbol"]))
    for i, rec in enumerate(rows, 1):
        rec["rank"] = i
    return {
        "source": PAGE,
        "room": room,
        "fetched_at": fetched_at,
        "sol_price": sol_price,
        "tokens": rows,
    }


def _socket_packets(raw):
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    out = []
    for part in text.split("\x1e"):
        if part.startswith("42"):
            try: out.append(json.loads(part[2:]))
            except ValueError: continue
    return out


def fetch_socket(room="top_24h", fetch=_http, wait=8):
    """Read one trending snapshot from the same Socket.IO feed the page uses."""
    if room not in ROOMS:
        raise IntelError(f"unknown room {room}")
    status, _, body = fetch(SOCKET + "?EIO=4&transport=polling", timeout=20)
    if status != 200 or not body.startswith(b"0"):
        raise IntelError("socket handshake failed")
    sid = json.loads(body[1:]).get("sid")
    if not sid:
        raise IntelError("socket handshake had no session")
    url = SOCKET + f"?EIO=4&transport=polling&sid={sid}"
    fetch(url, data=b"40", method="POST", timeout=20)
    for _ in range(3):
        fetch(url, timeout=20)  # drain the default new-pairs hello
    fetch(url, data=('42' + json.dumps(["switchRoom", room])).encode(), method="POST", timeout=20)
    deadline, tokens, sol = time.time() + wait, None, None
    while time.time() < deadline:
        _, _, raw = fetch(url, timeout=20)
        for ev in _socket_packets(raw):
            if not ev: continue
            if ev[0] == "sol_price" and isinstance(ev[1], dict):
                sol = _num(ev[1].get("price"), sol)
            if ev[0] == "init" and isinstance(ev[1], dict) and len(ev[1]) >= 1:
                # the first init after connect is new pairs; trending arrives after switchRoom
                sample = next(iter(ev[1].values()), {})
                if isinstance(sample, dict) and sample.get("index") is not None:
                    tokens = ev[1]
        if tokens:
            break
        time.sleep(0.25)
    if not tokens:
        raise IntelError("trending room sent no ranked pairs")
    return tokens, sol


def load_cache(data=None):
    p = cache_path(data)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def save_cache(snapshot, data=None):
    p = cache_path(data)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, indent=2))
    os.replace(tmp, p)
    stamp_path(data).write_text(json.dumps({"t": snapshot.get("fetched_at"), "room": snapshot.get("room")}))


def last_fetch(data=None):
    try:
        return json.loads(stamp_path(data).read_text()).get("t") or 0
    except (OSError, ValueError, AttributeError):
        return 0


def refresh(data=None, room=None, force=False, now=time.time, fetch=_http, say=None):
    """Fetch trending pairs, or return the cache. Never raises to the bot loop."""
    data = Path(data or DATA); data.mkdir(parents=True, exist_ok=True)
    room = room or os.environ.get("INTEL_ROOM", "top_24h")
    cached = load_cache(data)
    age = now() - (cached or {}).get("fetched_at", 0)
    if cached and not force and age < DEFAULT_CACHE_TTL:
        return cached, None
    if not force and now() - last_fetch(data) < MIN_INTERVAL and cached:
        return cached, "rate limited; using cache"
    allowed, why = robots_allows(fetch)
    if not allowed:
        return cached, why
    try:
        tokens, sol = fetch_socket(room, fetch=fetch)
        snap = parse_pairs(tokens, sol_price=sol, fetched_at=now(), room=room)
        snap["robots"] = why
        snap["terms"] = TERMS
        save_cache(snap, data)
        return snap, None
    except Exception as e:
        msg = f"AutoSnipe intel unavailable: {e}"
        if say: say(msg)
        return cached, msg


def snapshot(data=None, refresh_if_stale=True, **kw):
    cached = load_cache(data)
    if cached and not refresh_if_stale:
        return cached, None
    if cached and time.time() - cached.get("fetched_at", 0) < DEFAULT_CACHE_TTL and not kw.get("force"):
        return cached, None
    return refresh(data=data, **kw)


def kraken_usd_bases(pairs):
    """Everyday coin names that have an online USD spot pair."""
    bases = set()
    for name, info in (pairs or {}).items():
        if not str(name).endswith("/USD"): continue
        if isinstance(info, dict) and info.get("status") not in (None, "online"): continue
        base = str(name).split("/")[0].upper()
        bases.add({"XDG": "DOGE", "XBT": "BTC", "XXDG": "DOGE", "XXBT": "BTC"}.get(base, base))
    return bases


def map_to_kraken(tokens, pairs):
    """Attach kraken_pair when the symbol is listed as a USD spot pair."""
    bases = kraken_usd_bases(pairs)
    out = []
    for tok in tokens:
        rec = dict(tok)
        sym = (rec.get("symbol") or "").upper()
        rec["kraken_pair"] = f"{sym}/USD" if sym in bases else None
        rec["kraken_listed"] = bool(rec["kraken_pair"])
        out.append(rec)
    return out


def public_pairs(fetch=_http):
    """Kraken public AssetPairs, used when the CLI is not installed."""
    _, _, body = fetch("https://api.kraken.com/0/public/AssetPairs", timeout=20, accept="application/json")
    raw = json.loads(body.decode())
    result = raw.get("result") or {}
    out = {}
    for _, v in result.items():
        ws = v.get("wsname") or ""
        if ws.endswith("/USD"):
            out[ws] = {"status": v.get("status") or "online", "lot_decimals": v.get("lot_decimals", 8),
                       "pair_decimals": v.get("pair_decimals", 6), "ordermin": v.get("ordermin", 0),
                       "costmin": v.get("costmin", 0)}
    return out


def observed_at(token, snapshot_time=None):
    """Seconds for last_updated, or the snapshot time when last_updated is missing."""
    raw = token.get("last_updated") if isinstance(token, dict) else None
    n = _num(raw)
    if n is None:
        return _num(snapshot_time)
    if n > 1e12:  # AutoSnipe sends milliseconds
        n = n / 1000.0
    return n


def token_fresh(token, now, snapshot_time=None, max_age=None):
    max_age = INTEL_MAX_AGE_SEC if max_age is None else max_age
    ts = observed_at(token, snapshot_time)
    if ts is None: return False
    if ts > now + FUTURE_SKEW_SEC: return False
    return (now - ts) <= max_age


def apply_freshness(snap, now, max_age=None):
    """Drop stale or future-dated rows. Empty after the filter means intel is missing."""
    if not snap: return None
    max_age = INTEL_MAX_AGE_SEC if max_age is None else max_age
    snapshot_time = snap.get("fetched_at")
    kept, dropped = [], []
    for tok in snap.get("tokens") or []:
        if token_fresh(tok, now, snapshot_time, max_age): kept.append(tok)
        else: dropped.append(tok)
    ages = [now - observed_at(t, snapshot_time) for t in (snap.get("tokens") or []) if observed_at(t, snapshot_time) is not None]
    out = dict(snap, tokens=kept, dropped=len(dropped), fresh=len(kept),
               max_age_sec=max_age, snapshot_age_sec=(now - snapshot_time) if snapshot_time else None,
               oldest_age_sec=max(ages) if ages else None, newest_age_sec=min(ages) if ages else None)
    out["missing"] = not kept
    return out


def by_symbol(tokens):
    best = {}
    for tok in tokens:
        sym = (tok.get("symbol") or "").upper()
        if not sym: continue
        prev = best.get(sym)
        if prev is None or (tok.get("rank") or 10**9) < (prev.get("rank") or 10**9):
            best[sym] = tok
    return best
