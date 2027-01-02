# KrackBruddaBack

This repository holds the FXJEFE research pipeline and the Kraken memecoin bot. Paper and live modes are both supported.

## Kraken bot (paper and live)

The bot lives in `kraken_cli_bot/`. Paper orders still go through the official `kraken` CLI allowlist: market data and paper limit orders only. The CLI child process never receives API keys.

Live orders use Kraken Spot REST and Futures REST. Keys are loaded only from environment variables or an untracked `.env` file. Copy `.env.example` to `.env`. The repository is public: never commit keys and never paste them into logs.

Spot key permissions: Query funds, Query orders, Create and modify orders. Do not grant Withdraw. Futures key: General API access, Withdrawal API off.

Futures credentials: the official Kraken CLI/MCP and the owner vault use `KRAKEN_FUTURES_API_KEY` and `KRAKEN_FUTURES_API_SECRET`. The bot prefers those names and still accepts `KRAKEN_FUTURES_KEY` and `KRAKEN_FUTURES_SECRET` when the `*_API_*` values are empty. Values are never logged.

```bash
cd kraken_cli_bot
cp ../.env.example ../.env    # then edit locally
python3 memecoin_manager.py setup
python3 memecoin_manager.py intel refresh
python3 memecoin_manager.py products
python3 memecoin_manager.py scan
```

`TRADE_MODE` is `paper`, `live`, or `both` (default `both`). Live orders stay in dry-run while `LIVE_DRY_RUN=1` (the default): spot orders are built with `validate=true` when keys exist, and futures orders are built but not sent. Set `LIVE_DRY_RUN=0` only when you intend to trade real money.

Kraken's public futures demo host `demo-futures.kraken.com` is configurable with `KRAKEN_FUTURES_DEMO=1`. As of this writing that host returns the Kraken website HTML, and Kraken's support note says the self-service demo was decommissioned. Dry-run still builds and signs the request locally.

### Products and leverage

- Spot: unlevered USD pairs.
- Spot margin: `AddOrder` with `leverage`, clamped to that pair's `leverage_buy` levels from AssetPairs. Those levels are far below 50x.
- Perpetual futures: `PF_*USD` contracts. Max leverage is `1 / initialMargin` from the instrument, then clamped to `MAX_LEVERAGE` (default 50).
- CFDs: Kraken does not document a CFD API. `CFD_ENABLED` stays off and the bot refuses CFD orders.

When leverage is requested, the live engine prefers a perpetual if Kraken lists one, otherwise spot margin, otherwise spot.

### Risk

Live trading halts on the kill switch, the daily loss limit, or the loss-from-peak limit. Before a leveraged open it checks free margin, liquidation distance, and that the stop sits closer than liquidation. Exits are reduce-only. Size adapts to equity, stop distance, and available margin.

```bash
python3 memecoin_manager.py kill      # STOP + KILL_LIVE
python3 memecoin_manager.py pause
```

Leveraged trading can lose the posted margin and more on spot margin. Dry-run and paper results are not proof of live results.

```bash
cd kraken_cli_bot
python3 memecoin_manager.py setup
python3 memecoin_manager.py intel refresh
python3 memecoin_manager.py intel
python3 memecoin_manager.py scan
```

Stop new trades with a `STOP` file in `data/meme_sniper`, `python3 memecoin_manager.py pause`, or `python3 memecoin_manager.py kill`.

### AutoSnipe trending intel

`https://autosnipe.ai/trending/` is rendered in the browser. The page loads ranked pairs from AutoSnipe's public Socket.IO feed (`wiretest.autosnipe.ai`, room `top_24h` by default). The documented REST API needs a key, so the bot does not use it.

Each snapshot keeps symbol, name, chain, contract, price, volume, liquidity, market cap, holders, age, trend rank, social links, and safety flags (mint/freeze authority, LP burn, scam flag, dev hold). Price-change percent is stored when the feed sends it; otherwise 5-minute volume change is used as momentum.

The bot then:

- maps symbols onto Kraken USD spot pairs from the CLI pair list (public Kraken AssetPairs if the CLI is missing);
- drops any token whose `last_updated` (or the snapshot time if that field is missing) is older than `INTEL_MAX_AGE_SEC` (default 14400, 4 hours) or more than 60 seconds in the future;
- treats an empty list after that filter as missing intel: no trending signal, and a warning is logged. Missing intel is not a sell signal;
- adds listed fresh trending coins to the paper watch list while the cache is inside `INTEL_TTL` (default 3600 seconds);
- optionally boosts or filters paper breakouts when `INTEL_SCORE=1` (`INTEL_FILTER=1` skips coins that are not trending);
- writes the intel and snapshot age that influenced a paper buy into the trade journal.

Live trading ignores AutoSnipe completely: no watch-list additions, no score boost, no filter, and no symbol selection. With `TRADE_MODE=both`, the paper leg may still use fresh intel. `INTEL_LIVE_ENABLED` is hard-false and is not wired to the environment. Live intel would need a documented, authorized data-only API later.

Fetches are cached on disk, limited to one live pull a minute, and fail soft if AutoSnipe is down. `robots.txt` is not published. AutoSnipe's terms allow viewing token data for personal use and forbid overloading or republishing the service, so this bot only reads the same feed the trending page uses.

```bash
python3 memecoin_manager.py intel           # show the cached list, row ages, and Kraken matches
python3 memecoin_manager.py intel refresh   # fetch again
INTEL_SCORE=1 INTEL_FILTER=1 python3 memecoin_manager.py scan
```

Set `INTEL=0` to leave the watch list on the built-in coin list only.

### Sentiment & whale signals

`kraken_cli_bot/signals/` adds optional collectors for the memecoins the bot watches (FARTCOIN, PUMP, RAY, USELESS, WOJAK, CHILLHOUSE, AVA, ZEREBRO, and the rest of the watch list). A collector runs only when its credential or public endpoint is available. Missing data is **no signal**, not zero.

```bash
python3 memecoin_manager.py signals FARTCOIN
python3 memecoin_manager.py signals scan
python3 memecoin_manager.py signals eval
```

| Source | Keyless? | Env vars | Where to get them |
|---|---|---|---|
| 4chan `/biz/` JSON | yes | none | https://a.4cdn.org (read-only) |
| DexScreener | yes | none | public `api.dexscreener.com` |
| Kraken spot book/trades | yes | none | public Kraken REST |
| Kraken futures funding/OI | yes | none | public futures tickers |
| X recent search | no | `X_BEARER_TOKEN` | https://developer.x.com |
| Reddit OAuth | no | `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | https://www.reddit.com/prefs/apps |
| Telegram channels | no | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL_IDS` | BotFather; bot must already be in the channel |
| Helius / Birdeye / RPC | no | `HELIUS_API_KEY`, `BIRDEYE_API_KEY`, `SOLANA_RPC_URL` | helius.dev, birdeye.so, or your RPC |
| Whale Alert | no | `WHALE_ALERT_API_KEY` | https://whale-alert.io |
| Wallet watchlist | file + RPC | `kraken_cli_bot/signals/wallet_watchlist.example.json` | copy to `data/meme_sniper/wallet_watchlist.json` |

X features: mention velocity z-score, unique authors, author-quality weights, KOL hits (`X_KOL_WATCHLIST`), engagement ratio, bot/shill flags, lexicon+emoji sentiment. Forums use official/public APIs only, with rate limits. No login-wall scraping and no captcha bypass.

Fusion writes `SentimentScore` and `WhaleFlowScore` with timestamps, confidence, and a source breakdown. Rows older than `SIGNALS_MAX_AGE_SEC` (default 14400, same pattern as `INTEL_MAX_AGE_SEC`) are dropped. A social spike plus whale distribution to exchanges sets a pump-and-dump **risk-off** flag.

Paper mode may use fresh signals. Live mode writes a shadow log of what it would have done. Signals do **not** change live orders unless `SIGNALS_LIVE_ENABLED=1` **and** a validation report shows the signal beat baseline over `SIGNALS_VALIDATE_MIN_TRADES` paper trades (hit rate and expectancy). Default is off. Risk-off may only reduce or block live exposure.

Legal/ToS: use official APIs, honour robots/ToS, stay inside each provider's rate limit, and do not republish feeds. This bot is a personal research tool.

### Market-data features

`kraken_cli_bot/features/` caches Kraken spot OHLC and futures candles at 1m/5m/15m/1h in sqlite, updates incrementally, and fills timestamp gaps with flat zero-volume bars. Lagged features include returns, log-returns, rolling mean/std, RSI, ATR, volume z-score, range, VWAP distance, and lagged sentiment/whale scores. Predictors at bar `i` use data through bar `i-1` only.

GARCH(1,1) (`arch`) fits on a rolling window per symbol/timeframe and falls back to EWMA if the fit fails. The forecast feeds a vol regime, a size/leverage cap that can only shrink exposure, and stop distance. Fits are cached; `GARCH_REFIT_BARS` sets the cadence.

### ML decision layer

`kraken_cli_bot/ml/` trains a loss-averse ensemble on the feature store. Indicators use TA-Lib with a pandas/numpy fallback. Models: logistic baseline, XGBoost, LightGBM, CatBoost, and an optional Keras LSTM (skipped if TensorFlow is missing). Scalers fit inside each walk-forward fold only and persist with the model. Optuna TPE tunes on purged/embargoed walk-forward CV with no shuffling. Soft voting keeps only models that beat the baseline out of sample. Probabilities are calibrated on held-out folds.

Labels are triple-barrier (TP/SL/time) with GARCH-scaled width. The objective prefers precision, expectancy, and drawdown over accuracy. The bot abstains unless calibrated ensemble confidence is at least 0.77 and every member is at least 0.70. Pump-dump, stale data, and high GARCH vol veto entries. Hard stops and loss limits stay in force. The model may open trades in paper/shadow only; live opens need `ML_LIVE_ENABLED=1` and a passing validation report. The model may always reduce or veto live exposure.

```bash
pip3 install -r requirements-bot.txt
python3 memecoin_manager.py ml train PEPE
python3 memecoin_manager.py ml eval
python3 memecoin_manager.py ml predict PEPE
```

`scikit-learn` is pinned to 1.6.1.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## FX pipeline

The root Python files, `Trend.mqh`, and `artifacts_btc*` are the existing BTC / MT5 research pipeline. See `ALIGNMENT_V2.md`.
