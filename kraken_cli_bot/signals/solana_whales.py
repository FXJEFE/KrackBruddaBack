"""Solana large transfers and top-holder changes via Helius, Birdeye, or a configured RPC."""
import time
import urllib.parse

from signals.config import env, env_float, redact
from signals.models import clip, missing, present
from signals.universe import resolve

HELIUS_TX = "https://api.helius.xyz/v0/addresses/{mint}/transactions?api-key={key}&limit=50"
BIRDEYE_HOLDERS = "https://public-api.birdeye.so/defi/v3/token/holder?address={mint}&offset=0&limit=20"
BIRDEYE_TX = "https://public-api.birdeye.so/defi/txs/token?address={mint}&tx_type=swap&limit=50"


def enabled():
    return bool(env("HELIUS_API_KEY") or env("BIRDEYE_API_KEY") or env("SOLANA_RPC_URL"))


def _rpc(http, method, params):
    url = env("SOLANA_RPC_URL")
    if env("HELIUS_API_KEY") and not url:
        url = "https://mainnet.helius-rpc.com/?api-key=" + env("HELIUS_API_KEY")
    if not url:
        return None
    return http.post_json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, host="solana-rpc")


def collect(symbol, http, now=None, data=None):
    now = time.time() if now is None else now
    if not enabled():
        return missing("solana", "whale", symbol, error="no Helius, Birdeye, or SOLANA_RPC_URL", enabled=False)
    info = resolve(symbol, data=data)
    mint = info.get("mint")
    if not mint:
        return missing("solana", "whale", symbol, error="no mint for symbol", observed_at=now)
    min_usd = env_float("SOLANA_WHALE_MIN_USD", 25000)
    large = 0
    net = 0.0
    holder_delta = None
    sources = []
    errors = []
    if env("HELIUS_API_KEY"):
        try:
            rows = http.get_json(HELIUS_TX.format(mint=mint, key=urllib.parse.quote(env("HELIUS_API_KEY"))), host="api.helius.xyz")
            sources.append("helius")
            for tx in rows or []:
                for tr in tx.get("tokenTransfers") or []:
                    if (tr.get("mint") or "") != mint:
                        continue
                    amt = float(tr.get("tokenAmount") or 0)
                    if amt <= 0:
                        continue
                    large += 1
                    net += amt
        except Exception as e:
            errors.append(redact(e))
    if env("BIRDEYE_API_KEY"):
        headers = {"X-API-KEY": env("BIRDEYE_API_KEY"), "x-chain": "solana"}
        try:
            holders = http.get_json(BIRDEYE_HOLDERS.format(mint=mint), headers=headers, host="public-api.birdeye.so")
            sources.append("birdeye")
            items = ((holders.get("data") or {}).get("items")) or holders.get("data") or []
            if isinstance(items, list) and items:
                top = sum(float(x.get("ui_amount") or x.get("amount") or 0) for x in items[:10])
                holder_delta = top
        except Exception as e:
            errors.append(redact(e))
        try:
            http.get_json(BIRDEYE_TX.format(mint=mint), headers=headers, host="public-api.birdeye.so")
        except Exception as e:
            errors.append(redact(e))
    if env("SOLANA_RPC_URL") or env("HELIUS_API_KEY"):
        try:
            out = _rpc(http, "getTokenLargestAccounts", [mint])
            sources.append("rpc")
            vals = (((out or {}).get("result") or {}).get("value")) or []
            if vals:
                top = sum(float((v.get("uiAmount") or 0)) for v in vals[:10])
                holder_delta = top if holder_delta is None else holder_delta
        except Exception as e:
            errors.append(redact(e))
    if not sources:
        return missing("solana", "whale", symbol, error="; ".join(errors) or "solana sources failed", observed_at=now)
    # Without a previous snapshot, holder concentration is informational; flow uses large-transfer count.
    score = None
    if large:
        score = clip(min(1.0, large / 20.0) * (1 if net >= 0 else -1) * 0.3)
    features = {
        "large_transfers": large, "sources": sources, "top_holder_amount": holder_delta,
        "min_usd": min_usd, "mint": mint, "partial_errors": errors,
    }
    if score is None and holder_delta is None:
        return missing("solana", "whale", symbol, error="no holder or transfer data", observed_at=now)
    if score is None:
        # Concentration alone is not a directional flow. Report features, keep score missing.
        rec = present("solana", "whale", symbol, None, now, confidence=0.2, features=features)
        rec.missing = True
        rec.error = "holder snapshot only; no directional flow"
        return rec
    return present("solana", "whale", symbol, score, now, confidence=0.45, features=features)
