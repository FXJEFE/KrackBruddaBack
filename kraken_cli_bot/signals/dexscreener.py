"""DexScreener public endpoints for volume, liquidity, and buy/sell counts."""
import time
import urllib.parse

from signals.config import redact
from signals.models import clip, missing, present
from signals.universe import resolve

TOKEN = "https://api.dexscreener.com/latest/dex/tokens/{mint}"
SEARCH = "https://api.dexscreener.com/latest/dex/search?q={q}"


def enabled():
    return True


def _best_pair(pairs, symbol):
    rows = [p for p in (pairs or []) if isinstance(p, dict)]
    if not rows:
        return None
    def liq(p):
        return float(((p.get("liquidity") or {}).get("usd")) or 0)
    named = [p for p in rows if ((p.get("baseToken") or {}).get("symbol") or "").upper() == symbol.upper()]
    pool = named or rows
    return max(pool, key=liq)


def collect(symbol, http, now=None, data=None):
    now = time.time() if now is None else now
    info = resolve(symbol, data=data)
    try:
        if info.get("mint"):
            payload = http.get_json(TOKEN.format(mint=info["mint"]), host="api.dexscreener.com")
        else:
            payload = http.get_json(SEARCH.format(q=urllib.parse.quote(symbol)), host="api.dexscreener.com")
    except Exception as e:
        return missing("dexscreener", "whale", symbol, error=redact(e), observed_at=now)
    pair = _best_pair(payload.get("pairs") or [], symbol)
    if not pair:
        return missing("dexscreener", "whale", symbol, error="no DexScreener pair", observed_at=now)
    tx = pair.get("txns") or {}
    h1 = tx.get("h1") or {}
    buys, sells = float(h1.get("buys") or 0), float(h1.get("sells") or 0)
    vol = float(((pair.get("volume") or {}).get("h1")) or 0)
    liq = float(((pair.get("liquidity") or {}).get("usd")) or 0)
    chg = float(((pair.get("priceChange") or {}).get("h1")) or 0)
    flow = 0.0
    if buys + sells > 0:
        flow = (buys - sells) / (buys + sells)
    # Liquidity-aware: thin books with one-sided sells score more negative.
    score = clip(0.7 * flow + 0.3 * max(-1.0, min(1.0, chg / 20.0)))
    conf = 0.3 + 0.4 * min(1.0, liq / 250_000.0) + 0.2 * min(1.0, (buys + sells) / 50.0)
    features = {
        "buys_h1": buys, "sells_h1": sells, "volume_h1": vol, "liquidity_usd": liq,
        "price_change_h1": chg, "pair": pair.get("pairAddress"), "dex": pair.get("dexId"),
        "mint": (pair.get("baseToken") or {}).get("address") or info.get("mint"),
    }
    ts = pair.get("pairCreatedAt")
    observed = now
    return present("dexscreener", "whale", symbol, score, observed, confidence=min(1.0, conf), features=features)
