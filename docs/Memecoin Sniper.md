---
tags: [kraken, bots, memecoin, paper]
status: built and tested, paper only, not started
created: 2026-12-31
updated: 2027-01-01
---
# Memecoin Sniper

Looks for memecoins that break out on heavy volume, and for USD pairs [[Kraken]] has just listed. AutoSnipe trending coins that Kraken lists can join the watch list. It trades play money through the [[Kraken CLI]].

> [!danger] The rules lose on real prices so far
> Run over Kraken's own latest bars for 21 memecoins, after 0.4% fee and 0.2% slippage each way:
>
> | Bars | Period | Trades | Won | Per trade |
> |---|---|---|---|---|
> | 5 min | 2.5 days | 4 | 25% | -0.54 R |
> | 15 min | 7.5 days | 13 | 15% | -0.57 R |
> | 60 min | 30 days | 58 | 19% | -0.48 R |
>
> A short period, but there is no sign of an edge. Do not use real money on this.

> [!success] It cannot trade real money
> There is no live mode. Only price commands and paper limit orders get through, API keys are removed before the CLI starts, and it stops if the workspace is not paper.

```mermaid
flowchart LR
  A[Kraken CLI<br>24 memecoins + new pairs] --> B{Breakout?<br>3x volume}
  B --> C{Spread, depth,<br>daily volume}
  C --> D{Coinbase<br>agrees?}
  D --> E{Risk left<br>today?}
  E --> F[Paper limit order]
  F --> G[Stop 1.5 ATR<br>Target 2.5 ATR<br>Out after 4 h]
  G --> H[(Journal)] --> I[Report]
```

## Use
| Command | What happens |
|---|---|
| `python3 meme_sniper.py setup` | Makes the paper account with 1,000 play dollars |
| `python3 meme_sniper.py replay --bar 15` | Runs the rules over Kraken's latest bars. No orders |
| `python3 meme_sniper.py scan` | One look at the market. No orders |
| `python3 meme_sniper.py run` | Trades on paper until Ctrl+C |
| `python3 meme_sniper.py report` | Results, with a verdict after 100 trades |

Install the CLI first with `install_wsl.sh`. Stop new trades with a file called `STOP` in `data/meme_sniper`, or the [[Kill switch]].

## Limits ([[Risk Rules]])
| Rule | Value |
|---|---|
| Planned risk per trade, fees included | 0.75% |
| Planned loss in a day | 4.5% at most |
| Open trades | 3 |
| Two losses in a row | half risk, one trade at a time |
| Three losses in a row | one hour pause |

> [!warning] A stop is not a promise
> It checks prices every 15 seconds. In a test with a sudden 10% drop, one trade lost 8.6 times its planned risk.

## Not tested
- Running for hours on the live market
- A real new listing
- Paper fills are kinder than real ones: no partial fills and no queue

Related: [[Trading Bots]] · [[FX Pipeline]] · [[FX Knowledge]]
