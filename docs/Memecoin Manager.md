---
tags: [kraken, bots, memecoin, paper, cli]
status: built and tested, paper only, not running
created: 2027-01-01
---
# Memecoin Manager

The control panel for the [[Memecoin Sniper]]. Start it, watch it, change its coins and close trades from the command line.

> [!success] Paper only
> Every order goes through the sniper's lock: market data and paper limit orders only. There is no live mode.

> [!danger] The strategy still loses
> The sniper's rules lost about half of the planned risk per trade when replayed on Kraken's own bars (58 trades on 60-minute bars, 19% won). The manager makes it easier to run. It does not make it better.

```mermaid
flowchart LR
  Y([You]) -->|start, stop, pause| M[Memecoin Manager]
  Y -->|coins add / remove| L[(Coin list)]
  Y -->|close PEPE| R[(Requests)]
  M --> B[Bot in the background]
  L --> B
  R --> B
  B -->|paper limit orders only| K[Kraken CLI]
  B --> J[(Journal)]
  J -->|status, trades, report| Y
```

## Commands
Run them in `kraken_cli_bot` as `python3 memecoin_manager.py` and then the word.

| Word | What happens |
|---|---|
| `setup` | Makes the paper account with 1,000 play dollars |
| `start` | Starts the bot in the background. Add `--minutes 60` to stop by itself |
| `status` | Running or not, money, open trades, risk left today |
| `market` | Price, spread and volume for every coin, and which are too thin |
| `coins` | The list. `coins add MOODENG`, `coins remove TRUMP` |
| `intel` | AutoSnipe trending tokens and which ones Kraken lists. `intel refresh` fetches again |
| `pause` / `resume` | Stops or allows new trades. Open trades keep their stops |
| `close PEPE` / `close all` | Sells on paper now |
| `trades` / `log` / `report` | Results and history |
| `stop` | Stops the bot |

> [!warning] Stopping is not closing
> After `stop`, open trades stay open and nobody watches their stops. Use `close all` first.

## Limits
Same as the sniper, see [[Risk Rules]]: 0.75% per trade, 4.5% planned loss a day, three open trades.

## Tested 1 January 2027
- [x] Every command on real Kraken prices with the Kraken CLI 0.6.0, on Linux
- [x] Two forced paper trades bought and closed, one with the bot off and one with it on
- [x] 17 automatic tests, plus the sniper's own
- [ ] Mac and Windows
- [ ] Running for hours

Related: [[Memecoin Sniper]] · [[Kraken CLI]] · [[Trading Bots]] · [[Jefefunds Morning Brief]]
