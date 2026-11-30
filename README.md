# BTC Scalp Race 24h — make.fun entry

[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/vnz347/btc-scalp-race-24h/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/vnz347/btc-scalp-race-24h/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

A bot that trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute
on-chain bars, long only, starting from 1,000 USDC of paper money, for the
make.fun bounty **Race a BTC trading bot live for 24 hours**
(`btc-race-24h-20261130-0200`). It speaks `agent-fun/bars-replay/v1` over
stdin/stdout (Python 3.13, standard library only, plus the kit's vendored
Python SDK in `vendor/`).

## Strategy

- **Leg rider.** When the 60-bar range is at least 50 bps and the close
  makes a new 35-bar high, buy 550 USDC — but never chase: if the last
  5 minutes already ran more than 50 bps, skip the entry. Add 250 USDC
  once the trade is 20 bps ahead. Sell a third at +60 bps, half of the
  rest at +120 bps, the remainder at +150 bps; a 25 bps trailing stop and
  a 40 bps hard stop cut losers; a 90-bar maximum hold closes stale trades.
- **Quiet-mode scalps.** When the 60-bar range is below the main
  threshold the rider never fires, so in quiet stretches the bot buys
  smaller 20-bar highs in 100 USDC size, only while the close sits above
  its 60-bar average, exiting at +15 bps, −15 bps, or after 10 bars.
  These keep the bot active through quiet hours at a small net cost.

## Dev-window backtest

Exact replay of the kit's fill math (4 bps fee, 2 bps slippage,
constant-product impact against each bar's open depth) on the published
24-hour dev window: **net PnL +$6.92, 33 trades, max drawdown 0.48%**
(first half −$3.73, second half +$10.36).

## Files

- `main.py` — the bot (single entrypoint)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, byte-identical copy
- `LICENSE` — MIT
