# Dec13 Relay — Pump.fun 6h Paper Replay Bot

[![make.fun competition](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/Gyokuen01/pump-replay-relay-dec13/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/Gyokuen01/pump-replay-relay-dec13/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by net PnL, 10 SOL paper capital). No real
funds are traded.

## Strategy

- **Entry — sustained flow, not a burst.** A coin qualifies when its last
  100 slots show at least 12 SOL of net inflow from at least 18 distinct
  buyers, sells are at most 35% of buy volume, no single wallet is more
  than 45% of buys, the creator has not sold, the price is up over the
  window and still near its window high, and newer-half flow has not
  collapsed versus the older half. Real reserve must be 3–45 SOL and the
  coin 10–600 slots old.
- **Sizing — size is earned.** The first buy is 0.10 SOL (subject to the
  1%-of-real-reserve order cap). Adds of 0.30 SOL happen only while the
  position is already up at least 5%, the price keeps stepping up, and
  window flow stays positive, up to a 3.5 SOL per-coin stake and 8 SOL
  total exposure across at most 5 open positions.
- **Exits.** 15% stop against cost; a 30% trailing stop that arms only
  after a +80% peak; stale-tape, time, and negative-flow fade exits; and
  a drawdown brake that stops new risk well before the 50% guardrail.
- **Guardrail pacing.** If distinct traded coins lag the pace needed for
  the 20-coin round-trip minimum, 0.025 SOL probe round trips on liquid
  curves top the count up and are sold as soon as they land.

Deterministic by construction: no clock, no network, no randomness —
every order is a function of the replay batch stream alone.

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bot.py` — the make.fun replay protocol shim from the kit.

Competition: https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750
