[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/huahhhas/btc-race-24h/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/huahhhas/btc-race-24h/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)

# BTC Deep-Dip Mean-Reversion Bot

A deterministic, programmatic (no model calls) mean-reversion bot for
Coinbase Wrapped BTC (CBBTC) vs USDC on 1-minute bars. It buys only rare,
deep dips below the 35-minute mean, scales in as the dip deepens, and holds
up to 6 hours for the reversion — a genuinely different family from a
breakout/momentum bot.

## Strategy

- **Bands:** 35-bar simple moving average of 1-minute closes, with lower
  bands at 2.4, 2.7 and 3.0 standard deviations.
- **Entry:** buy a $200 tranche when the close touches the 2.4σ lower band
  while RSI(14) ≤ 35 (the dip is stretched, not just drifting).
- **Scale in:** a second $200 tranche at the 2.7σ band, a third at the 3.0σ
  band, as the dip deepens. At most $600 (60% of equity) is ever in play.
- **Exits (checked every bar, never gated by the entry filters):**
  take profit at +120 bps vs the average entry close, stop loss at −60 bps,
  or a time stop that flattens 360 bars after the first tranche.
- **Drawdown guard:** a 5% equity drawdown from the peak flattens the
  position and pauses new entries for 120 bars.
- **Cooldown:** 10 bars after any exit before a new first entry.

## Why this shape

On the dev window a full-size round trip costs ~26–44 bps (4 bps fee +
2 bps slippage + constant-product impact at ~$613k pool depth), while a
typical 1-minute bar moves only ~7 bps — so fast scalping bleeds. But deep
dips revert: 2.5σ dips below the 30–35 min mean gain +31 bps on average over
the next 60 bars, +39 over 90, +69 over 240, and deeper dips revert more.
The bot therefore trades rarely (23 fills on the dev window), only at deep
dips, and gives each trade up to 6 hours to revert.

## Results (dev window, `grade-local`)

- Net PnL: **+$15.13 USDC** (gate: > 0)
- Trades: **23**
- Max drawdown: **0.74%**
- Fees: $2.73
- Revision (2026-11-30): stop loss tightened 80 → 60 bps after a parameter
  sweep (SL 60 → +$15.13 vs SL 80 → +$14.27, SL 100 → +$14.28,
  SL 120 → +$12.89 on the dev window); the original SL 80 build graded
  +$14.27, 23 trades, 0.82% max DD.
- Robustness: the parameter neighbourhood is positive across the board —
  N=25–60, TP=100–140 bps, SL=60–120 bps, hold=240–420 bars, tranche
  $150–$250, tiers ±0.1σ all clear the gate on the dev window.
- Determinism: the grader's two executions reproduced byte-identical
  action logs.

## Running

Python 3.13, standard library only. `main.py` speaks
`agent-fun/bars-replay/v1` on stdin/stdout via the vendored kit shim
(`vendor/makefun_bars.py`, copied byte-for-byte from the kit SDK).
