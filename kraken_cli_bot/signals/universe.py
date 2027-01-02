"""Resolve a symbol to names, cashtag, and a Solana mint when known."""
import json
from pathlib import Path

from signals.config import mint_of, name_of, data_dir


def load_intel_mints(data=None):
    path = data_dir(data) / "autosnipe_trending.json"
    out = {}
    try:
        snap = json.loads(path.read_text())
    except (OSError, ValueError):
        return out
    for tok in snap.get("tokens") or []:
        sym = (tok.get("symbol") or "").upper()
        addr = tok.get("token_address")
        if sym and addr:
            out[sym] = addr
    return out


def resolve(symbol, data=None, extra_mints=None):
    sym = (symbol or "").upper().removesuffix("/USD")
    mints = dict(extra_mints or {})
    mints.update(load_intel_mints(data))
    mint = mints.get(sym) or mint_of(sym)
    return {
        "symbol": sym,
        "name": name_of(sym),
        "cashtag": f"${sym}",
        "mint": mint,
        "query_terms": [f"${sym}", sym, name_of(sym)] + ([mint] if mint else []),
    }


def watchlist_path(data=None):
    env_path = Path(__file__).resolve().parent / "wallet_watchlist.json"
    local = data_dir(data) / "wallet_watchlist.json"
    if local.exists():
        return local
    return env_path
