"""Environment and defaults for the signal layer. Keys are never logged."""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DATA = Path(os.environ.get("SNIPER_DATA", ROOT / "data" / "meme_sniper"))

UA = "KrackBruddaBack-signals/1.0 (personal research bot; +https://github.com/FXJEFE/KrackBruddaBack)"
FUTURE_SKEW_SEC = 60

# Public Solana mints for Kraken-listed memes the bot already watches.
# DexScreener search fills gaps when a mint is unknown.
MINTS = {
    "FARTCOIN": "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump",
    "PUMP": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
    "RAY": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
    "WIF": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
    "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    "POPCAT": "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr",
    "PNUT": "2qEHjDLDLbuBgRYvsxhc5D6uDWAivNFZGan56P1tpump",
    "GOAT": "CzLSujWBLFsSjncfkh59rUFqvafWcY5tzedWJSuypump",
    "MOODENG": "ED5nyyWEzpPPiWimP8vYm7sD7TD3LAt3Q3gRTWHzPJBY",
    "MEW": "MEW1gQWJ3nEXg2qgERiKu7FAFj79PHvQVREQUzScPP5",
    "PENGU": "2zMMhcVQEXDtdE6vsFS7S7D5oUodfJHE8vd1gnBouauv",
    "GIGA": "63LfDmNb3MQ8mw9MtZ2To9bEA2M71kZUUGq5tiJxcqj9",
    "CHILLGUY": "Df6yfrKC8kZE3KNkrHERKzAetSxbrWeniQfyJY4Jpump",
    "BOME": "ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82",
    "USELESS": "Dz9mQ9NzkBcCsuGPFJ3r1bS4wgqKMHBPiVuniW8Mbonk",
}

NAMES = {
    "FARTCOIN": "Fartcoin", "PUMP": "Pump.fun", "RAY": "Raydium", "USELESS": "Useless Coin",
    "WOJAK": "Wojak", "CHILLHOUSE": "Chill House", "AVA": "AVA", "ZEREBRO": "Zerebro",
    "DOGE": "Dogecoin", "SHIB": "Shiba Inu", "PEPE": "Pepe", "WIF": "dogwifhat",
    "BONK": "Bonk", "FLOKI": "Floki", "TRUMP": "Official Trump", "PENGU": "Pudgy Penguins",
    "POPCAT": "Popcat", "PNUT": "Peanut the Squirrel", "GOAT": "Goatseus Maximus",
    "MOODENG": "Moo Deng", "MEW": "cat in a dogs world", "GIGA": "Gigachad",
    "CHILLGUY": "Just a chill guy", "BOME": "BOOK OF MEME", "SPX": "SPX6900",
}

REDDIT_SUBS = ("SolanaMemeCoins", "CryptoMoonShots", "memecoins", "CryptoCurrency")
SECRET_ENV = (
    "X_BEARER_TOKEN", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_PASSWORD",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_API_HASH", "HELIUS_API_KEY", "BIRDEYE_API_KEY",
    "WHALE_ALERT_API_KEY", "KRAKEN_API_KEY", "KRAKEN_API_SECRET",
    "KRAKEN_FUTURES_KEY", "KRAKEN_FUTURES_SECRET",
    "KRAKEN_FUTURES_API_KEY", "KRAKEN_FUTURES_API_SECRET",
)


def env(name, default=""):
    return os.environ.get(name, default)


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


def env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def flag(name, default="0"):
    return os.environ.get(name, default) == "1"


def signals_enabled():
    return os.environ.get("SIGNALS", "1") != "0"


def features_enabled():
    return os.environ.get("FEATURES", "1") != "0"


def max_age_sec():
    return env_int("SIGNALS_MAX_AGE_SEC", env_int("INTEL_MAX_AGE_SEC", 14400))


def mint_of(symbol):
    return MINTS.get((symbol or "").upper())


def name_of(symbol):
    return NAMES.get((symbol or "").upper(), symbol)


def redact(text):
    out = str(text)
    for key in SECRET_ENV:
        val = os.environ.get(key)
        if val:
            out = out.replace(val, "[redacted]")
    return out


def data_dir(data=None):
    p = Path(data or DATA)
    p.mkdir(parents=True, exist_ok=True)
    return p
