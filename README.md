# Pump.fun 6H Paper Sprint Bot

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Tiiashtf/makefun-u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Tiiashtf/makefun-u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

![Python](https://img.shields.io/badge/python-3.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Paper trading](https://img.shields.io/badge/paper--trading-only-orange)

Deterministic paper-trading bot for make.fun's `pumpfun-replay/v2` harness
(6-hour forward window, ranked by net PnL, 10 SOL paper capital, max 5 open
positions, orders capped at 1% of a coin's real reserve). No real funds.

## Strategy

Tuned on the kit's published dev window with an offline replay simulator
(2-slot fill latency, curve + tx fees, failed txs, order/position caps):

- **Early-cheap**: brand-new coins with broad buyer interest (>=11 distinct
  buyers, creator bought >=0.3 SOL, little sell volume) while virtual
  reserves are still near the 30 SOL start.
- **Momentum**: coins at 36-48 SOL virtual reserves with >=26 distinct
  buyers and sell volume under 22% of buy volume.
- **Fallback**: minimum-stake decent coins, only while the round-trip pace
  is below what the >=20-coin guardrail needs.
- Tight buy slippage protection (300 bps) so fills do not chase pumps that
  already moved during the fill latency; per-rule take-profit, trailing
  stop, stop-loss, time-stop and inactivity-stop exits.

## Run

The grader runs `python3 -P -s main.py`; the bot speaks
`agent-fun/replay/v2` on stdin/stdout via the vendored SDK shim in
`vendor/makefun_bot.py`.
