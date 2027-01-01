# KrackBruddaBack

This repository holds the FXJEFE research pipeline and the paper-only Kraken CLI memecoin bot.

## Kraken CLI bot (paper only)

The bot lives in `kraken_cli_bot/`. It talks to the official `kraken` CLI through an allowlist that permits market data and paper limit orders. API keys are stripped from the child environment. There is no live trading mode.

```bash
cd kraken_cli_bot
python3 memecoin_manager.py setup
python3 memecoin_manager.py intel refresh
python3 memecoin_manager.py intel
python3 memecoin_manager.py scan
```

Stop new trades with a `STOP` file in `data/meme_sniper`, or `python3 memecoin_manager.py pause`.

### AutoSnipe trending intel

`https://autosnipe.ai/trending/` is rendered in the browser. The page loads ranked pairs from AutoSnipe's public Socket.IO feed (`wiretest.autosnipe.ai`, room `top_24h` by default). The documented REST API needs a key, so the bot does not use it.

Each snapshot keeps symbol, name, chain, contract, price, volume, liquidity, market cap, holders, age, trend rank, social links, and safety flags (mint/freeze authority, LP burn, scam flag, dev hold). Price-change percent is stored when the feed sends it; otherwise 5-minute volume change is used as momentum.

The bot then:

- maps symbols onto Kraken USD spot pairs from the CLI pair list (public Kraken AssetPairs if the CLI is missing);
- adds listed trending coins to the watch list while the cache is inside `INTEL_TTL` (default 3600 seconds);
- optionally boosts or filters breakouts when `INTEL_SCORE=1` (`INTEL_FILTER=1` skips coins that are not trending);
- writes the intel that influenced a paper buy into the trade journal.

Fetches are cached on disk, limited to one live pull a minute, and fail soft if AutoSnipe is down. `robots.txt` is not published. AutoSnipe's terms allow viewing token data for personal use and forbid overloading or republishing the service, so this bot only reads the same feed the trending page uses.

```bash
python3 memecoin_manager.py intel           # show the cached list and Kraken matches
python3 memecoin_manager.py intel refresh   # fetch again
INTEL_SCORE=1 INTEL_FILTER=1 python3 memecoin_manager.py scan
```

Set `INTEL=0` to leave the watch list on the built-in coin list only.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## FX pipeline

The root Python files, `Trend.mqh`, and `artifacts_btc*` are the existing BTC / MT5 research pipeline. See `ALIGNMENT_V2.md`.
