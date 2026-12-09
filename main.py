"""Pump.fun 6H Paper Sprint bot (agent-fun/replay/v2, paper money only).

Strategy, tuned on the kit's published dev window with an offline replay
simulator (fills at decision slot + 2, 1.25% curve fees, tx fees, 2% failed
txs, the 1%-of-real-reserve order cap and the 5-position cap):

Two selective entry rules plus a small-stake fallback that only runs while
the round-trip pace is below what the >=20-coin guardrail needs:

- early-cheap: a brand-new coin that already has broad buyer interest
  (>=11 distinct buyers, creator bought >=0.3 SOL, little sell volume)
  while its virtual quote reserve is still near the 30 SOL start, so the
  entry price is low and a completion is a large multiple.
- momentum: a coin that has climbed to 36-48 SOL virtual reserves with
  >=26 distinct buyers and sell volume under 22% of buy volume.
- fallback: decent coins (>=9 buyers, 32-55 SOL) at minimum stake, only
  until 26 round-trip-eligible buys are filled (paced by coins seen).

Every buy carries tight slippage protection (300 bps): with 2-slot fill
latency, an unprotected buy often fills after the pump it was chasing.
Exits are per-rule take-profit / trailing-stop / stop-loss / time-stop /
inactivity-stop, evaluated on the mark price versus the actual fill price.
One shot per coin; a rejected or failed buy may be retried after a
cooldown. Fully deterministic: no clock, no randomness, sorted candidates.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 3000
MIN_STAKE = 10_500_000  # just above the 0.01 SOL round-trip minimum
RETRY_COOLDOWN_SLOTS = 1200

# (name, conditions, max stake lamports, exit rules)
RULES = [
    (
        "early",
        dict(vq_min=30.3, vq_max=35.0, buyers_min=11, age_max=200,
             sell_ratio=0.30, creator_buy_min=0.3),
        60_000_000,
        dict(tp=3.2, trail_act=1.7, trail=0.38, sl=0.62,
             maxhold=4500, hold_mult=1.08, idle=2200, idle_mult=1.25),
    ),
    (
        "mom",
        dict(vq_min=36.0, vq_max=48.0, buyers_min=26, age_max=20000,
             sell_ratio=0.22, creator_buy_min=0.0),
        90_000_000,
        dict(tp=1.9, trail_act=1.35, trail=0.28, sl=0.72,
             maxhold=9000, hold_mult=1.05, idle=3500, idle_mult=1.20),
    ),
]
FALLBACK = (
    "fb",
    dict(vq_min=32.0, vq_max=55.0, buyers_min=9, age_max=20000,
         sell_ratio=0.45, creator_buy_min=0.0),
    16_000_000,
    dict(tp=1.7, trail_act=1.3, trail=0.30, sl=0.70,
         maxhold=6000, hold_mult=1.05, idle=3000, idle_mult=1.20),
)


class Coin:
    __slots__ = ("created", "creator", "buyers", "buy_vol", "sell_vol",
                 "creator_buy", "last_trade", "complete", "peak_vq_sol")

    def __init__(self, slot, creator):
        self.created = slot
        self.creator = creator
        self.buyers = set()
        self.buy_vol = 0
        self.sell_vol = 0
        self.creator_buy = 0
        self.last_trade = slot
        self.complete = False
        self.peak_vq_sol = 30.0


class Bot:
    def __init__(self):
        self.coins = {}
        self.seen = 0
        self.attempt = {}      # mint -> slot of last buy attempt
        self.filled = set()    # mints with a filled buy (one shot each)
        self.rt_mints = set()  # filled buys of at least 0.01 SOL
        self.entry_price = {}  # mint -> lamports per token at fill
        self.entry_slot = {}
        self.peak_mult = {}
        self.exit_rule = {}

    # -- event bookkeeping -------------------------------------------------
    def observe(self, slot, events):
        for e in events:
            mint = e["mint"]
            kind = e["event"]
            if kind == "CreateEvent":
                if mint not in self.coins:
                    self.coins[mint] = Coin(slot, e.get("creator"))
                    self.seen += 1
            elif kind == "TradeEvent":
                coin = self.coins.get(mint)
                if coin is None:
                    continue
                coin.last_trade = slot
                coin.peak_vq_sol = max(
                    coin.peak_vq_sol,
                    int(e["virtual_quote_reserves"]) / SOL,
                )
                amount = int(e["quote_amount"])
                if e["is_buy"]:
                    coin.buy_vol += amount
                    coin.buyers.add(e["user"])
                    if e["user"] == coin.creator:
                        coin.creator_buy += amount
                else:
                    coin.sell_vol += amount
            else:  # CompleteEvent
                coin = self.coins.get(mint)
                if coin is not None:
                    coin.complete = True

    def observe_fills(self, slot, fills):
        for f in fills:
            if f["side"] == "buy" and f["status"] == "filled":
                mint = f["mint"]
                self.filled.add(mint)
                quote = int(f["quote_lamports"])
                tokens = int(f["token_amount"])
                if quote >= SOL // 100:
                    self.rt_mints.add(mint)
                if tokens > 0:
                    self.entry_price[mint] = quote / tokens
                    self.entry_slot[mint] = f["slot"]
                    self.peak_mult[mint] = 1.0

    # -- decisions ----------------------------------------------------------
    def matches(self, cond, coin, vq_sol, slot):
        if slot - coin.created > cond["age_max"]:
            return False
        if not cond["vq_min"] <= vq_sol <= cond["vq_max"]:
            return False
        if len(coin.buyers) < cond["buyers_min"]:
            return False
        if coin.sell_vol > cond["sell_ratio"] * max(1, coin.buy_vol):
            return False
        if coin.creator_buy < cond["creator_buy_min"] * SOL:
            return False
        # Never catch a falling knife: a coin that already dumped well
        # below its peak reserves is distribution, not momentum.
        if vq_sol < 0.72 * coin.peak_vq_sol:
            return False
        return True

    def exit_orders(self, state, slot):
        orders = []
        for mint in sorted(state.positions):
            coin = self.coins.get(mint)
            curve = state.curves.get(mint)
            if coin is None or curve is None or curve.complete:
                continue
            entry = self.entry_price.get(mint)
            if not entry or curve.virtual_token_reserves <= 0:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            mult = price / entry
            peak = max(self.peak_mult.get(mint, mult), mult)
            self.peak_mult[mint] = peak
            ex = self.exit_rule.get(mint, FALLBACK[3])
            held = slot - self.entry_slot.get(mint, slot)
            sell = (
                mult >= ex["tp"]
                or (peak >= ex["trail_act"] and mult <= peak * (1 - ex["trail"]))
                or mult <= ex["sl"]
                or (held > ex["maxhold"] and mult < ex["hold_mult"])
                or (slot - coin.last_trade > ex["idle"] and mult < ex["idle_mult"])
            )
            if sell:
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": state.positions[mint].token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
        return orders

    def entry_orders(self, state, slot, events, slots_free):
        if slots_free <= 0:
            return []
        desired_rt = min(26, self.seen // 9)
        rules = list(RULES)
        if len(self.rt_mints) < desired_rt:
            rules.append(FALLBACK)
        pending_buys = {p.order["mint"] for p in state.pending.values()
                        if p.order["side"] == "buy"}
        mints = []
        for e in events:
            if e["mint"] not in mints:
                mints.append(e["mint"])
        candidates = []
        claimed = set()
        for rule_idx, (name, cond, stake_max, ex) in enumerate(rules):
            for mint in mints:
                if mint in claimed or mint in state.positions:
                    continue
                if mint in self.filled or mint in pending_buys:
                    continue
                if slot - self.attempt.get(mint, -10 ** 9) < RETRY_COOLDOWN_SLOTS:
                    continue
                coin = self.coins.get(mint)
                curve = state.curves.get(mint)
                if coin is None or curve is None or curve.complete or coin.complete:
                    continue
                vq_sol = curve.virtual_quote_reserves / SOL
                if not self.matches(cond, coin, vq_sol, slot):
                    continue
                stake = min(state.max_buy_lamports(mint), stake_max)
                if stake < MIN_STAKE:
                    continue
                candidates.append((rule_idx, -len(coin.buyers), mint, stake, ex))
                claimed.add(mint)
        candidates.sort()
        orders = []
        free_cash = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        for rule_idx, _neg_buyers, mint, stake, ex in candidates[:slots_free]:
            if free_cash < stake + tx:
                continue
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": stake,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            self.attempt[mint] = slot
            self.exit_rule[mint] = ex
            free_cash -= stake + tx
        return orders

    def on_batch(self, state, batch):
        slot = batch["slot"]
        self.observe_fills(slot, batch["fills"])
        self.observe(slot, batch["events"])
        orders = self.exit_orders(state, slot)
        caps = state.hello["caps"]
        selling = sum(1 for o in orders if o["side"] == "sell")
        slots_free = caps["max_open_positions"] - state.committed_position_count() + selling
        orders.extend(self.entry_orders(state, slot, batch["events"], slots_free))
        return orders[: caps["max_orders_per_batch"]]


_bot = Bot()


def on_batch(state, batch):
    return _bot.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
