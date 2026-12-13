"""Dec13 Relay: sustained-flow momentum with pyramid-into-strength.

Idea, from reading the dev window's tape shapes:
- Coins that keep running rarely do it on one vertical burst. The durable
  runners show a hundred slots of net inflow from many distinct buyers,
  a small sell share, no single wallet dominating the buys, and a price
  still near its window high. One-slot bundled launches that complete
  instantly cannot be bought after the fact anyway, so they are ignored.
- The first buy is deliberately modest. Size is earned: a position is
  added to only while it is already up and the price keeps stepping
  higher, up to a hard per-coin stake cap. False starts therefore cost
  a stop-loss on a small ticket, while a genuine runner gets real size
  through the 1%-of-real-reserve order cap as its reserve grows.
- Exits: a stop against cost, a wide trailing stop that only arms after
  a large gain (tight trails shake out the very coins that pay for the
  book), a stale-tape exit, a time exit for positions that never worked,
  and a fade exit when recent flow turns sharply negative.
- Guardrail pacing: if distinct round-tripped coins lag the pace needed
  for the 20-coin minimum in a six-hour window, tiny probe round trips
  on liquid curves top the count up. Probes are sold as soon as they land.
- A drawdown brake stops new risk well before the 50% guardrail.

Deterministic: no clock, no network, no randomness; every decision is a
function of the batch stream (hello, batch, orders, slot) alone.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry signal (window of recent recorded trades, in slots).
WINDOW = 100
MIN_NET_SOL = 12.0
MIN_BUYS = 10
MIN_BUYERS = 18
MIN_PRICE_UP = 0.03
MAX_PRICE_UP = 2.5
NEAR_HIGH = 0.88
MAX_BUYER_SHARE = 0.45
MAX_SELL_RATIO = 0.35
MIN_RQ_SOL = 3.0
MAX_RQ_SOL = 45.0
MIN_AGE = 10
MAX_AGE = 600
MIN_SCORE = 18.0
MAX_ENTRIES_PER_COIN = 2
COOLDOWN = 1500

# Sizing.
INITIAL_SOL = 0.10
ADD_SOL = 0.30
STAKE_SOL = 3.5
ADD_DELAY = 3
ADD_STEP = 0.05
ADD_IF_UP = 0.05
MAX_EXPOSURE_SOL = 8.0
MIN_BUY_SOL = 0.02

# Exits.
STOP_LOSS = 0.15
TRAIL = 0.30
TRAIL_ARM = 0.80
MAX_HOLD = 6000
STALE_SLOTS = 900
FADE_WINDOW = 60
FADE_NET_SOL = -1.2

# Guardrail probes.
PROBE_TARGET = 26
PROBE_SOL = 0.025
PROBE_GAP = 300
PACE_SLOTS = 45000

SLIPPAGE_BPS = 10000
FEE_SHARE = 0.0125


class Coin:
    __slots__ = ("create_slot", "creator", "tape", "dev_sold", "entries",
                 "last_exit_slot", "last_trade_slot")

    def __init__(self, slot):
        self.create_slot = slot
        self.creator = None
        self.tape = []
        self.dev_sold = 0.0
        self.entries = 0
        self.last_exit_slot = -10 ** 9
        self.last_trade_slot = slot


class Meta:
    __slots__ = ("entry_slot", "peak_value", "last_buy_slot",
                 "last_buy_price", "probe")

    def __init__(self, slot, price, probe):
        self.entry_slot = slot
        self.peak_value = 0
        self.last_buy_slot = slot
        self.last_buy_price = price
        self.probe = probe


coins = {}
metas = {}
bought_mints = set()
first_slot = None
last_probe_slot = -10 ** 9
peak_equity = 0


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def close_value(curve, tokens):
    if curve is None or tokens <= 0:
        return 0
    gross = curve.virtual_quote_reserves * tokens / (
        curve.virtual_token_reserves + tokens)
    return int(gross * (1.0 - FEE_SHARE))


def note_events(batch):
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in coins:
                coin = Coin(batch["slot"])
                coin.creator = e.get("creator") or e.get("user")
                coins[mint] = coin
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                continue
            curve_price = 0.0
            vt = int(e["virtual_token_reserves"])
            if vt > 0:
                curve_price = int(e["virtual_quote_reserves"]) / vt
            amount = int(e["sol_amount"]) / SOL
            signed = amount if e["is_buy"] else -amount
            coin.tape.append((batch["slot"], signed, e["user"], curve_price))
            if len(coin.tape) > 400:
                coin.tape = coin.tape[-300:]
            coin.last_trade_slot = batch["slot"]
            if e["user"] == coin.creator and not e["is_buy"]:
                coin.dev_sold += amount
            touched.append(mint)
    return touched


def window_stats(coin, slot):
    win = [t for t in coin.tape if t[0] > slot - WINDOW]
    buys = [t for t in win if t[1] > 0]
    sells = [t for t in win if t[1] < 0]
    net = sum(t[1] for t in win)
    gross_buy = sum(t[1] for t in buys)
    buyers = {}
    for t in buys:
        buyers[t[2]] = buyers.get(t[2], 0.0) + t[1]
    return win, buys, sells, net, gross_buy, buyers


def entry_score(state, mint, slot):
    coin = coins[mint]
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return None
    if coin.entries >= MAX_ENTRIES_PER_COIN:
        return None
    if slot - coin.last_exit_slot < COOLDOWN:
        return None
    age = slot - coin.create_slot
    if age < MIN_AGE or age > MAX_AGE:
        return None
    rq = curve.real_quote_reserves / SOL
    if rq < MIN_RQ_SOL or rq > MAX_RQ_SOL:
        return None
    if coin.dev_sold > 0.05:
        return None
    win, buys, sells, net, gross_buy, buyers = window_stats(coin, slot)
    if len(buys) < MIN_BUYS or len(buyers) < MIN_BUYERS:
        return None
    if net < MIN_NET_SOL or gross_buy <= 0:
        return None
    if -sum(t[1] for t in sells) / gross_buy > MAX_SELL_RATIO:
        return None
    if max(buyers.values()) / gross_buy > MAX_BUYER_SHARE:
        return None
    p0 = win[0][3]
    p1 = price_of(curve)
    if p0 <= 0 or p1 <= 0:
        return None
    up = p1 / p0 - 1.0
    if up < MIN_PRICE_UP or up > MAX_PRICE_UP:
        return None
    high = max(t[3] for t in win)
    if high > 0 and p1 < high * NEAR_HIGH:
        return None
    mid = slot - WINDOW // 2
    older = sum(t[1] for t in win if t[0] <= mid)
    newer = sum(t[1] for t in win if t[0] > mid)
    if newer < max(0.0, older * 0.4):
        return None
    score = net * (1.0 + min(up, 1.0))
    if score < MIN_SCORE:
        return None
    return score


def on_batch(state, batch):
    global first_slot, last_probe_slot, peak_equity
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = note_events(batch)
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    equity = state.cash + sum(
        close_value(state.curves.get(m), h.token_amount)
        for m, h in state.positions.items())
    if equity > peak_equity:
        peak_equity = equity
    brake = peak_equity > 0 and equity < peak_equity * 0.62

    orders = []
    exposure = sum(h.cost_lamports for h in state.positions.values()) / SOL

    # Exits and pyramid adds for held positions.
    for mint in list(state.positions.keys()):
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        coin = coins.get(mint)
        meta = metas.get(mint)
        if meta is None:
            meta = Meta(slot, price_of(curve), False)
            metas[mint] = meta
        if mint in pending_mints or curve is None or curve.complete:
            continue
        value = close_value(curve, holding.token_amount)
        if value > meta.peak_value:
            meta.peak_value = value
        cost = holding.cost_lamports
        exit_now = False
        if meta.probe:
            exit_now = True
        elif value < cost * (1.0 - STOP_LOSS):
            exit_now = True
        elif (meta.peak_value > cost * (1.0 + TRAIL_ARM)
              and value < meta.peak_value * (1.0 - TRAIL)):
            exit_now = True
        elif (coin is not None and slot - coin.last_trade_slot > STALE_SLOTS
              and value < cost * 1.2):
            exit_now = True
        elif slot - meta.entry_slot > MAX_HOLD and value < cost * 1.5:
            exit_now = True
        elif brake and value < cost:
            exit_now = True
        else:
            if coin is not None:
                fade = sum(t[1] for t in coin.tape
                           if t[0] > slot - FADE_WINDOW)
                if fade < FADE_NET_SOL and value < cost * 1.1:
                    exit_now = True
        if exit_now:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            if coin is not None:
                coin.last_exit_slot = slot
            metas.pop(mint, None)
            continue
        # Pyramid only into confirmed strength.
        if (not brake and not meta.probe
                and cost < STAKE_SOL * SOL
                and slot - meta.last_buy_slot >= ADD_DELAY
                and price_of(curve) >= meta.last_buy_price * (1.0 + ADD_STEP)
                and value >= cost * (1.0 + ADD_IF_UP)
                and exposure < MAX_EXPOSURE_SOL):
            net = 0.0
            if coin is not None:
                net = sum(t[1] for t in coin.tape if t[0] > slot - WINDOW)
            if net > 0:
                amount = min(state.max_buy_lamports(mint),
                             int(ADD_SOL * SOL),
                             int(STAKE_SOL * SOL) - cost)
                if amount >= MIN_BUY_SOL * SOL and free > amount + tx:
                    orders.append({"side": "buy", "mint": mint,
                                   "quote_lamports": amount,
                                   "max_slippage_bps": SLIPPAGE_BPS})
                    free -= amount + tx
                    exposure += amount / SOL
                    meta.last_buy_slot = slot
                    meta.last_buy_price = price_of(curve)
                    bought_mints.add(mint)

    # Fresh entries, best score first.
    committed = state.committed_position_count()
    slots_free = caps["max_open_positions"] - committed
    if not brake and slots_free > 0 and exposure < MAX_EXPOSURE_SOL:
        candidates = []
        seen = set()
        for mint in touched:
            if mint in seen or mint in state.positions:
                continue
            if mint in pending_mints:
                continue
            seen.add(mint)
            score = entry_score(state, mint, slot)
            if score is not None:
                candidates.append((score, mint))
        candidates.sort(key=lambda x: (-x[0], x[1]))
        for _score, mint in candidates:
            if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            amount = min(state.max_buy_lamports(mint), int(INITIAL_SOL * SOL))
            if amount < MIN_BUY_SOL * SOL or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            free -= amount + tx
            exposure += amount / SOL
            slots_free -= 1
            coins[mint].entries += 1
            metas[mint] = Meta(slot, price_of(state.curves.get(mint)), False)
            bought_mints.add(mint)

    # Guardrail probe pacing for the 20-coin round-trip minimum.
    elapsed = slot - first_slot
    want = min(PROBE_TARGET, int(PROBE_TARGET * elapsed / PACE_SLOTS) + 2)
    probe_active = any(m.probe for m in metas.values())
    if (len(bought_mints) < want and not probe_active
            and slot - last_probe_slot > PROBE_GAP
            and state.committed_position_count() + len(orders)
            < caps["max_open_positions"]
            and len(orders) < caps["max_orders_per_batch"]):
        for mint in touched:
            if mint in state.positions or mint in pending_mints:
                continue
            if mint in bought_mints:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            rq = curve.real_quote_reserves / SOL
            if 8.0 <= rq <= 70.0 and state.max_buy_lamports(mint) >= PROBE_SOL * SOL:
                amount = int(PROBE_SOL * SOL)
                if free < amount + tx:
                    break
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": amount,
                               "max_slippage_bps": SLIPPAGE_BPS})
                metas[mint] = Meta(slot, price_of(curve), True)
                bought_mints.add(mint)
                last_probe_slot = slot
                break

    return orders[:caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
