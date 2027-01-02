#!/usr/bin/env python3
"""Signed Kraken Spot and Futures REST helpers for the live engine.

Keys are read from the environment or an untracked .env file. They are never
logged. CFD trading is not offered: Kraken's public API docs list spot, margin,
and futures only.
"""
import base64, hashlib, hmac, json, os, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SPOT = "https://api.kraken.com"
FUTURES = "https://futures.kraken.com"
FUTURES_DEMO = "https://demo-futures.kraken.com"
MAX_LEVERAGE = float(os.environ.get("MAX_LEVERAGE", "50"))
UA = "KrackBruddaBack-live/1.0"
CFD_AVAILABLE = False
CFD_NOTE = "Kraken does not offer CFDs through its public Spot or Futures APIs. Use spot, spot margin, or perpetual futures."


class LiveError(Exception):
    pass


def load_dotenv(path=None):
    """Load KEY=VALUE lines from an untracked .env. Existing environment wins."""
    p = Path(path or ROOT / ".env")
    if not p.exists(): return
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line: continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ: os.environ[k] = v


def redact(text):
    out = str(text)
    for k in ("KRAKEN_API_KEY", "KRAKEN_API_SECRET", "KRAKEN_FUTURES_KEY", "KRAKEN_FUTURES_SECRET",
              "KRAKEN_FUTURES_API_KEY", "KRAKEN_FUTURES_API_SECRET"):
        val = os.environ.get(k)
        if val: out = out.replace(val, "[redacted]")
    return out


def _first_env(*names):
    """Return the first non-empty environment value. Names are tried in order."""
    for name in names:
        val = os.environ.get(name, "")
        if val: return val
    return ""


def keys():
    load_dotenv()
    return {
        "spot_key": os.environ.get("KRAKEN_API_KEY", ""),
        "spot_secret": os.environ.get("KRAKEN_API_SECRET", ""),
        # Official Kraken CLI/MCP and the owner vault use the *_API_* names.
        # Older bot docs used KRAKEN_FUTURES_KEY / SECRET. Prefer *_API_*.
        "fut_key": _first_env("KRAKEN_FUTURES_API_KEY", "KRAKEN_FUTURES_KEY"),
        "fut_secret": _first_env("KRAKEN_FUTURES_API_SECRET", "KRAKEN_FUTURES_SECRET"),
    }


def have_spot_keys():
    k = keys(); return bool(k["spot_key"] and k["spot_secret"])


def have_futures_keys():
    k = keys(); return bool(k["fut_key"] and k["fut_secret"])


def spot_sign(path, data, secret):
    """API-Sign = HMAC-SHA512(path + SHA256(nonce + POST data), base64-decoded secret)."""
    post = urllib.parse.urlencode(data)
    digest = hashlib.sha256((str(data["nonce"]) + post).encode()).digest()
    mac = hmac.new(base64.b64decode(secret), path.encode() + digest, hashlib.sha512)
    return base64.b64encode(mac.digest()).decode()


def futures_sign(post_data, nonce, endpoint_path, secret):
    """Authent = Base64(HMAC-SHA512(SHA256(postData + nonce + endpointPath), decoded secret))."""
    digest = hashlib.sha256((post_data + nonce + endpoint_path).encode()).digest()
    mac = hmac.new(base64.b64decode(secret), digest, hashlib.sha512)
    return base64.b64encode(mac.digest()).decode()


def http(url, data=None, headers=None, method=None, timeout=20):
    body = None if data is None else (data if isinstance(data, (bytes, bytearray)) else urllib.parse.urlencode(data).encode())
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body else "GET"),
                                 headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ctype = r.getheader("content-type") or ""
    except urllib.error.HTTPError as e:
        raw = e.read(); ctype = e.headers.get("content-type") or ""
        raise LiveError(redact(f"HTTP {e.code} {url}: {raw[:200]!r}"))
    except Exception as e:
        raise LiveError(redact(str(e)))
    if "json" not in ctype and raw[:1] not in (b"{", b"["):
        raise LiveError(f"non-JSON answer from {url}")
    return json.loads(raw.decode())


def futures_base(demo=None):
    if demo is None: demo = os.environ.get("KRAKEN_FUTURES_DEMO", "0") == "1"
    return FUTURES_DEMO if demo else FUTURES


def public_get(url, fetch=http):
    return fetch(url)


def asset_pairs(fetch=http):
    raw = public_get(SPOT + "/0/public/AssetPairs", fetch)
    if raw.get("error"): raise LiveError(str(raw["error"]))
    return raw.get("result") or {}


def futures_instruments(fetch=http, demo=False):
    raw = public_get(futures_base(demo) + "/derivatives/api/v3/instruments", fetch)
    if raw.get("result") != "success": raise LiveError(redact(raw))
    return raw.get("instruments") or []


def perp_max_leverage(instrument, cap=None):
    """Max leverage is 1 / initial margin at the first margin tier, then clamped."""
    cap = MAX_LEVERAGE if cap is None else cap
    levels = instrument.get("marginLevels") or instrument.get("retailMarginLevels") or []
    if not levels: return min(1.0, cap)
    initial = float(levels[0].get("initialMargin") or 1)
    reported = (1.0 / initial) if initial > 0 else 1.0
    return max(1.0, min(float(cap), reported))


def clamp_leverage(requested, allowed, cap=None):
    """Clamp requested leverage to the venue list or max, and to MAX_LEVERAGE."""
    cap = MAX_LEVERAGE if cap is None else float(cap)
    want = max(1.0, float(requested or 1))
    if isinstance(allowed, (list, tuple)):
        opts = sorted({float(x) for x in allowed if float(x) >= 1})
        if not opts: return 1.0
        ok = [x for x in opts if x <= min(want, cap)]
        return ok[-1] if ok else 1.0
    return max(1.0, min(want, float(allowed or 1), cap))


def spot_pair_info(pairs, coin):
    aliases = {"DOGE": "XDG", "BTC": "XBT", "XDG": "XDG", "XBT": "XBT"}
    names = {coin, aliases.get(coin, coin), coin + "USD", aliases.get(coin, coin) + "USD"}
    for key, info in pairs.items():
        ws = info.get("wsname") or ""
        alt = info.get("altname") or ""
        base = (ws.split("/")[0] if "/" in ws else "")
        if key in names or alt in names or ws == f"{coin}/USD" or base in (coin, aliases.get(coin, coin)):
            if (ws.endswith("/USD") or alt.endswith("USD") or key.endswith("USD")) and info.get("status", "online") == "online":
                return key, info
    return None, None


def perp_for(instruments, coin):
    base = {"DOGE": "DOGE", "BTC": "BTC", "XBT": "BTC", "XDG": "DOGE"}.get(coin, coin)
    want = {f"PF_{base}USD", f"PF_{coin}USD"}
    if coin in ("BTC", "XBT"): want.add("PF_XBTUSD")
    for inst in instruments:
        if inst.get("symbol") in want and inst.get("tradeable") and not inst.get("isExpired"):
            return inst
    return None


def map_product(coin, pairs, instruments, leverage=1, prefer_perp=True):
    """Pick perp, then spot margin, then spot. CFD is never selected."""
    pair_key, info = spot_pair_info(pairs, coin)
    perp = perp_for(instruments, coin)
    lev = float(leverage or 1)
    if prefer_perp and perp and lev > 1:
        return {"product": "perp", "symbol": perp["symbol"], "max_leverage": perp_max_leverage(perp),
                "instrument": perp, "pair": pair_key, "spot": bool(pair_key)}
    if pair_key and lev > 1 and (info.get("leverage_buy") or []):
        return {"product": "margin", "symbol": info.get("altname") or pair_key, "pair": pair_key,
                "max_leverage": max(info.get("leverage_buy") or [1]), "allowed": info.get("leverage_buy") or [],
                "spot": True, "perp": perp["symbol"] if perp else None}
    if pair_key:
        return {"product": "spot", "symbol": info.get("altname") or pair_key, "pair": pair_key,
                "max_leverage": 1, "spot": True, "perp": perp["symbol"] if perp else None,
                "margin": bool(info.get("leverage_buy"))}
    if perp:
        return {"product": "perp", "symbol": perp["symbol"], "max_leverage": perp_max_leverage(perp),
                "instrument": perp, "pair": None, "spot": False}
    return {"product": None, "symbol": None, "max_leverage": 0, "spot": False}


def build_spot_order(pair, side, volume, price, leverage=None, validate=True, reduce_only=False):
    order = {"pair": pair, "type": side, "ordertype": "limit", "volume": str(volume), "price": str(price),
             "validate": "true" if validate else "false"}
    if leverage and float(leverage) > 1: order["leverage"] = str(int(float(leverage)))
    if reduce_only: order["reduce_only"] = "true"
    return order


def build_futures_order(symbol, side, size, limit_price, reduce_only=False, leverage=None):
    order = {"orderType": "lmt", "symbol": symbol, "side": side, "size": str(size),
             "limitPrice": str(limit_price), "reduceOnly": "true" if reduce_only else "false"}
    if leverage: order["leverage"] = str(leverage)  # recorded for the journal; Kraken uses account leverage prefs
    return order


def cfd_order(*_a, **_k):
    raise LiveError(CFD_NOTE)


class KrakenLive:
    def __init__(s, fetch=http, now=time.time, dry_run=None, demo=None):
        load_dotenv()
        s.fetch, s.now = fetch, now
        s.dry_run = (os.environ.get("LIVE_DRY_RUN", "1") == "1") if dry_run is None else dry_run
        s.demo = (os.environ.get("KRAKEN_FUTURES_DEMO", "0") == "1") if demo is None else demo
        s.nonce_n = 0

    def nonce(s):
        s.nonce_n += 1
        return str(int(s.now() * 1000) + s.nonce_n)

    def spot_private(s, method, extra=None):
        k = keys()
        if not (k["spot_key"] and k["spot_secret"]): raise LiveError("spot API keys are not set")
        path = f"/0/private/{method}"
        data = {"nonce": s.nonce(), **(extra or {})}
        headers = {"API-Key": k["spot_key"], "API-Sign": spot_sign(path, data, k["spot_secret"]),
                   "Content-Type": "application/x-www-form-urlencoded"}
        return s.fetch(SPOT + path, data=data, headers=headers, method="POST")

    def futures_private(s, endpoint, extra=None, http_method="POST"):
        k = keys()
        if not (k["fut_key"] and k["fut_secret"]): raise LiveError("futures API keys are not set")
        path = f"/api/v3/{endpoint}"
        post = urllib.parse.urlencode(extra or {})
        nonce = s.nonce()
        headers = {"APIKey": k["fut_key"], "Nonce": nonce, "Authent": futures_sign(post, nonce, path, k["fut_secret"])}
        url = futures_base(s.demo) + "/derivatives" + path
        if http_method == "GET":
            if post: url += "?" + post
            return s.fetch(url, headers=headers, method="GET")
        return s.fetch(url, data=extra or {}, headers=headers, method="POST")

    def add_spot(s, order):
        payload = dict(order)
        if s.dry_run: payload["validate"] = "true"
        if s.dry_run and not have_spot_keys():
            return {"dry_run": True, "sent": False, "order": payload, "reason": "no spot keys; order built only"}
        out = s.spot_private("AddOrder", payload)
        return {"dry_run": s.dry_run, "sent": not s.dry_run, "order": payload, "result": out}

    def add_futures(s, order):
        if s.dry_run:
            if s.demo:
                try:
                    out = s.futures_private("sendorder", order)
                    return {"dry_run": True, "sent": False, "demo": True, "order": order, "result": out}
                except LiveError as e:
                    return {"dry_run": True, "sent": False, "demo": True, "order": order,
                            "reason": f"futures demo unavailable: {e}"}
            return {"dry_run": True, "sent": False, "order": order, "reason": "dry-run: futures order built, not sent"}
        if s.demo:
            raise LiveError("refusing live futures send while KRAKEN_FUTURES_DEMO=1")
        out = s.futures_private("sendorder", order)
        return {"dry_run": False, "sent": True, "order": order, "result": out}

    def spot_balance(s):
        if not have_spot_keys(): return None
        out = s.spot_private("Balance")
        return out.get("result") if isinstance(out, dict) else None

    def futures_accounts(s):
        if not have_futures_keys(): return None
        return s.futures_private("accounts", http_method="GET")
