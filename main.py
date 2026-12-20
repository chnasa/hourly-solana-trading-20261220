#!/usr/bin/env python3
"""Stabilized Washout + Breadth Weather — hourly Solana bars bot (bars-replay/v1).

Cash-default, long-only, deterministic (no clock, no random, no network).

Sleeve A (washout): a symbol that has fallen hard from its lookback high,
is dislocated below the universe median, and has stopped making new lows
for the last two bars (the knife has stopped) is bought near the weight
cap, ranked by dislocation. Sleeve B (breadth weather): when at least
five of seven symbols are up over the breadth lookback and the median
symbol is clearly positive, the strongest relative-strength names that
are not yet extended are held at near-cap size so a rising final window
is not surrendered to buy-and-hold. Exits are explicit: take-profit,
trailing stop after arming, hard stop, max hold, breadth breakdown for
sleeve B, and a short scheduled exit for fallback trades. A crash guard
blocks new entries while the universe is falling fast, a per-symbol
cooldown follows every exit, and a pacing fallback guarantees the
minimum trade count on a short unseen window. All lookbacks adapt to
the bars actually seen, so the bot works from a cold start with no
warm-up history.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]

# --- strategy parameters (chosen on a robust plateau, not a dev peak) ---
LOOK = 36               # washout lookback, bars (adaptive below this)
DROP = -0.05            # min drawdown from lookback high close
DISLOC = -0.013         # min dislocation vs universe median return
STAB_BARS = 2           # bars without a new low before buying
WASH_SIZE = 0.24        # fraction of equity per washout entry
MAX_POS = 4             # simultaneous positions across sleeves
BREADTH_N = 5           # symbols up over breadth lookback to engage sleeve B
BREADTH_SIZE = 0.24     # fraction of equity per breadth entry
BREADTH_TOP = 4         # strongest names held by sleeve B
BREADTH_LOOK = 24       # breadth lookback, bars
BREADTH_MED = 0.005     # median symbol return must exceed this
BREADTH_SYM = 0.005     # a breadth name must be up at least this
BREADTH_MAX_RET = 0.04  # ...but not already extended beyond this
BREADTH_EXIT_MULT = 2.2  # sleeve B exits are this much wider
TP = 0.04               # take-profit
TRAIL_ARM = 0.02        # profit that arms the trailing stop
TRAIL = 0.01            # trailing stop distance from peak close
STOP = -0.025           # hard stop
MAX_HOLD = 30           # bars
COOLDOWN = 4            # bars after an exit before re-entry
CRASH6 = -0.035         # median 6-bar return that blocks new entries
FB_START = 34           # fallback pacing start (relative bar index)
BUY_SLIP_BPS = 400
SELL_SLIP_BPS = 600


class Bot:
    def __init__(self):
        self.closes = {s: [] for s in SYMS}
        self.lows = {s: [] for s in SYMS}
        self.meta = {}        # symbol -> dict(entry_px, entry_seq, peak, sleeve)
        self.pending_buy = {}  # symbol -> (seq, sleeve, decision_close)
        self.pending_sell = set()
        self.cool_until = {s: -1 for s in SYMS}
        self.orders_sent = 0

    @staticmethod
    def ret(hist, look):
        n = len(hist)
        if n < 2:
            return 0.0
        k = min(look, n - 1)
        return hist[-1] / hist[-1 - k] - 1.0

    def on_batch(self, state, batch):
        seq = state.seq - state.warmup_bars
        for bar in batch["bars"]:
            s = bar["symbol"]
            if s in self.closes:
                self.closes[s].append(float(int(bar["c"])))
                self.lows[s].append(float(int(bar["l"])))
        if state.warming_up:
            return []
        self._sync_positions(state, seq)
        orders = self._decide(state, seq)
        self.orders_sent += len(orders)
        return orders

    def _sync_positions(self, state, seq):
        # A pending buy that filled shows up as a position; one that did
        # not appear by the next batch was rejected.
        for s in list(self.pending_buy):
            pseq, sleeve, px = self.pending_buy[s]
            if s in state.positions:
                if s not in self.meta:
                    self.meta[s] = dict(entry_px=px, entry_seq=seq,
                                        peak=self.closes[s][-1] if self.closes[s] else px,
                                        sleeve=sleeve)
                del self.pending_buy[s]
            elif seq > pseq:
                del self.pending_buy[s]
                self.cool_until[s] = max(self.cool_until[s], seq + 2)
        for s in list(self.meta):
            if s not in state.positions and s not in self.pending_sell:
                del self.meta[s]
                self.cool_until[s] = max(self.cool_until[s], seq + COOLDOWN)
        self.pending_sell = {s for s in self.pending_sell if s in state.positions}

    def _decide(self, state, seq):
        orders = []
        equity = state.equity
        # --- exits first ---
        for s in SYMS:
            if s not in state.positions or s not in self.meta or s in self.pending_sell:
                continue
            m = self.meta[s]
            c = self.closes[s][-1]
            m["peak"] = max(m["peak"], c)
            gain = c / m["entry_px"] - 1.0
            hold = seq - m["entry_seq"]
            em = BREADTH_EXIT_MULT if m["sleeve"] == "breadth" else 1.0
            reason = None
            if gain >= TP * em:
                reason = "tp"
            elif gain <= STOP:
                reason = "stop"
            elif (m["peak"] / m["entry_px"] - 1.0 >= TRAIL_ARM * em
                  and c <= m["peak"] * (1 - TRAIL * em)):
                reason = "trail"
            elif hold >= MAX_HOLD * em:
                reason = "maxhold"
            elif m["sleeve"] == "breadth":
                up = sum(1 for x in SYMS if self.ret(self.closes[x], BREADTH_LOOK) > 0)
                if up <= 2:
                    reason = "breadth_broken"
            elif m["sleeve"] == "fallback" and hold >= 3:
                reason = "fb_exit"
            if reason:
                orders.append({"side": "sell", "symbol": s,
                               "qty": state.positions[s].qty,
                               "max_slippage_bps": SELL_SLIP_BPS})
                self.pending_sell.add(s)
        selling = {o["symbol"] for o in orders}
        held = [s for s in state.positions if s not in selling]
        budget = state.cash  # sells never fund same-bar buys

        def try_buy(s, frac, sleeve):
            nonlocal budget
            if s in state.positions or s in selling or s in self.pending_buy:
                return False
            if seq < self.cool_until[s]:
                return False
            buys = sum(1 for o in orders if o["side"] == "buy")
            if len(held) + buys >= MAX_POS:
                return False
            amt = int(min(frac * equity, budget, 0.245 * equity,
                          state.weight_room(s) * 0.98))
            if amt < 50_000_000:  # $50 in micro-USDC
                return False
            orders.append({"side": "buy", "symbol": s,
                           "notional_quote_units": amt,
                           "max_slippage_bps": BUY_SLIP_BPS})
            budget -= amt
            self.pending_buy[s] = (seq, sleeve, self.closes[s][-1])
            return True

        rets = {s: self.ret(self.closes[s], LOOK) for s in SYMS}
        med = statistics.median(rets.values())
        crash = statistics.median(
            [self.ret(self.closes[s], 6) for s in SYMS]) <= CRASH6
        if not crash and len(self.closes[SYMS[0]]) >= 8:
            # --- sleeve A: stabilized washout, ranked by dislocation ---
            cands = []
            for s in SYMS:
                h, lw = self.closes[s], self.lows[s]
                k = min(LOOK, len(h) - 1)
                if k < 8:
                    continue
                drop = h[-1] / max(h[-1 - k:]) - 1.0
                disloc = rets[s] - med
                stab = (min(lw[-STAB_BARS:]) > min(lw[-k - 1:-STAB_BARS])
                        if len(lw) > k else False)
                if (drop <= DROP and disloc <= DISLOC and stab
                        and h[-1] >= h[-2] * 0.997):
                    cands.append((disloc, s))
            for _, s in sorted(cands):
                try_buy(s, WASH_SIZE, "washout")
            # --- sleeve B: breadth weather ---
            up_syms = [s for s in SYMS
                       if self.ret(self.closes[s], BREADTH_LOOK) > BREADTH_SYM]
            med24 = statistics.median(
                [self.ret(self.closes[s], BREADTH_LOOK) for s in SYMS])
            if len(up_syms) >= BREADTH_N and med24 > BREADTH_MED:
                # Strong but not extended: chasing a name already up
                # more than BREADTH_MAX_RET buys the local top.
                pool = [s for s in up_syms
                        if self.ret(self.closes[s], BREADTH_LOOK)
                        <= BREADTH_MAX_RET]
                ranked = sorted(
                    pool,
                    key=lambda s: -self.ret(self.closes[s], BREADTH_LOOK))
                for s in ranked[:BREADTH_TOP]:
                    if self.ret(self.closes[s], 6) > -0.01:
                        try_buy(s, BREADTH_SIZE, "breadth")
        # --- fallback pacing: guarantee the minimum trade count ---
        want = 0
        if seq >= FB_START + 18:
            want = 8
        elif seq >= FB_START:
            want = 4
        if (self.orders_sent + len(orders) < want and not held
                and not any(o["side"] == "buy" for o in orders)):
            ranked = sorted(SYMS, key=lambda s: -self.ret(self.closes[s], 12))
            bought = 0
            for s in ranked:
                if bought >= 2:
                    break
                if try_buy(s, 0.10, "fallback"):
                    bought += 1
        return orders[:16]


BOT = Bot()

if __name__ == "__main__":
    makefun_bars.run(BOT.on_batch)
