"""Configurable smart-money wallet watchlist."""
import json
import time

from signals.config import env, redact
from signals.models import clip, missing, present
from signals.universe import resolve, watchlist_path


def load_watchlist(data=None):
    path = watchlist_path(data)
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict):
        raw = raw.get("wallets") or []
    return [w for w in raw if isinstance(w, dict) and w.get("address")]


def enabled(data=None):
    return bool(load_watchlist(data)) and bool(env("HELIUS_API_KEY") or env("SOLANA_RPC_URL") or env("BIRDEYE_API_KEY"))


def collect(symbol, http, now=None, data=None):
    now = time.time() if now is None else now
    wallets = load_watchlist(data)
    if not wallets:
        return missing("wallets", "whale", symbol, error="wallet watchlist empty", enabled=False)
    if not (env("HELIUS_API_KEY") or env("SOLANA_RPC_URL") or env("BIRDEYE_API_KEY")):
        return missing("wallets", "whale", symbol, error="watchlist needs Helius, Birdeye, or SOLANA_RPC_URL", enabled=False)
    mint = resolve(symbol, data=data).get("mint")
    hits = []
    errors = []
    for w in wallets:
        addr = w["address"]
        try:
            if env("HELIUS_API_KEY"):
                url = f"https://api.helius.xyz/v0/addresses/{addr}/transactions?api-key={env('HELIUS_API_KEY')}&limit=20"
                rows = http.get_json(url, host="api.helius.xyz")
            else:
                url = env("SOLANA_RPC_URL") or ("https://mainnet.helius-rpc.com/?api-key=" + env("HELIUS_API_KEY"))
                out = http.post_json(url, {"jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress", "params": [addr, {"limit": 20}]}, host="solana-rpc")
                rows = ((out or {}).get("result")) or []
        except Exception as e:
            errors.append(redact(e))
            continue
        for tx in rows or []:
            blob = json.dumps(tx)
            if mint and mint not in blob and symbol.upper() not in blob.upper():
                continue
            hits.append({"wallet": addr, "label": w.get("label"), "tx": tx.get("signature") or tx.get("transactionHash")})
    if not hits:
        return missing("wallets", "whale", symbol, error="; ".join(errors) or "no watchlist hits", observed_at=now)
    score = clip(min(1.0, len(hits) / 5.0) * 0.4)
    features = {"hits": len(hits), "wallets": len(wallets), "labels": [h.get("label") for h in hits[:8]]}
    return present("wallets", "whale", symbol, score, now, confidence=0.5, features=features)
