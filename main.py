"""BTC scalp-race bot for make.fun btc-race-24h-20261130-0200.

Trades Coinbase Wrapped BTC (CBBTC) against USDC, long only, on 1-minute
bars, speaking agent-fun/bars-replay/v1 through the kit's vendored Python
SDK (vendor/makefun_bars.py). Python 3.13, standard library only.

Strategy (written from scratch; parameters picked from backtests on the
kit's published 24h dev window, favouring few parameters and behaviour
that holds up across the window's halves):

* Main leg rider. When the 60-bar range is at least 50 bps (an active
  market) and the close makes a new 35-bar high, buy 550 USDC -- but
  never chase: if the last 5 minutes already ran more than 50 bps, skip
  the entry, because buying the top of a spike is what loses money.
  Scale the position: add 250 USDC once the trade is 20 bps ahead.
  Take a third off at +60 bps, half of the rest at +120 bps, and let
  the remainder run to +150 bps; a trailing stop 25 bps under the peak
  since entry and a hard stop 40 bps under the entry price cut losers;
  a 90-bar maximum hold closes stale trades.
* Quiet-mode scalps. When the 60-bar range is below the main threshold
  the main rider never fires, so in those quiet stretches the bot also
  buys smaller 20-bar highs in 100 USDC size, but only
  while the close sits above its 60-bar average, exiting at +15 bps,
  -15 bps, or after 10 bars. These are deliberately cheap trades whose
  job is to keep the bot active through quiet hours; on the dev window
  they add about a dozen trades at a small net cost.

Dev-window backtest (exact replay of the kit's fill math: 4 bps fee,
2 bps slippage, constant-product impact against each bar's open depth):
net PnL +$6.92, 33 trades, max drawdown 0.48%; first half -$3.73,
second half +$10.36. The window is a slow drift down followed by a
volatile recovery, so the bot loses a little in the quiet falling half
and wins in the active half -- the asymmetry is the point: the rider
only trades when the market is moving.

Everything is deterministic: no randomness, no wall clock, no network,
no files outside the repository. All decisions use only the bars the
harness has sent so far. Orders fill at the next bar's open, so the
bot sizes against the latest close's pool depth and caps its own
slippage at 150 bps (fills normally deviate far less: the 1-minute
open/close gap plus 2 bps modelled slippage plus a few bps of impact).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
MIN_NOTIONAL = 100_000_000          # 100 USDC, in quote units
MAX_SLIPPAGE_BPS = 150

# Main leg rider.
LOOK_BARS = 60                      # range window for the regime filter
VOL_MIN_BPS = 50                    # 60-bar range that counts as "active"
BREAKOUT_BARS = 35                  # new high over this many closes
CHASE_MAX_BPS = 50                  # skip entry if the last 5m ran more
SIZE = 550_000_000                  # 550 USDC
PYR_SIZE = 250_000_000              # pyramid size
PYR_AT_BPS = 20                     # add when the trade is this far ahead
TP1_BPS = 60                        # sell a third
TP2_BPS = 120                       # sell half of the rest
TP3_BPS = 150                       # sell the remainder
TRAIL_BPS = 25                      # trailing stop under the peak
STOP_BPS = 40                       # hard stop under the entry price
MAX_HOLD_BARS = 90

# Quiet-mode scalps (only while the main regime is inactive).
QUIET_VOL_BPS = 30                  # 60-bar range floor for a quiet trade
QUIET_BREAKOUT_BARS = 20            # new high over this many closes
QUIET_SIZE = 100_000_000            # 100 USDC
QUIET_TP_BPS = 15
QUIET_STOP_BPS = 15
QUIET_HOLD_BARS = 10

COOLDOWN_BARS = 5                   # bars to wait after any exit


class Bot:
    """State for one run. All state derives from the bars and fills seen."""

    def __init__(self):
        self.closes = []            # closes of CBBTC bars, in order
        self.hold = 0               # bars the current position has been held
        self.cool = 0               # bars left of the post-exit cooldown
        self.peak = 0               # highest close since entry
        self.mode = None            # "trend" or "quiet" while holding
        self.pyramided = False
        self.stage = 0              # 0 full, 1 sold a third, 2 sold two thirds

    @staticmethod
    def _entry_price(holding):
        # Holding.cost is the fee-inclusive notional spent; the harness
        # reduces it proportionally on partial sells, so cost/qty is the
        # average fill price of what is still held.
        return holding.cost * 10**13 // (holding.qty * 10**6)

    def _exit_all(self):
        self.hold = 0
        self.cool = COOLDOWN_BARS
        self.peak = 0
        self.mode = None
        self.pyramided = False
        self.stage = 0

    def _buy(self, state, amount):
        amount = min(amount, state.weight_room(SYMBOL), state.cash)
        if amount < MIN_NOTIONAL:
            return None
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell(self, state, qty):
        if qty <= 0:
            return None
        close = state.close(SYMBOL)
        # A partial sell must be worth at least 100 USDC at the latest
        # close; if it is not, sell the whole position instead.
        holding = state.positions.get(SYMBOL)
        if holding is not None and qty < holding.qty:
            if state.value(SYMBOL, qty, close) < MIN_NOTIONAL:
                qty = holding.qty
        return {"side": "sell", "symbol": SYMBOL, "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def on_batch(self, state, batch):
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
                break
        if bar is None:
            # No CBBTC bar this minute: nothing new to decide on.
            return []
        self.closes.append(int(bar["c"]))
        if state.warming_up:
            return []

        if self.cool > 0:
            self.cool -= 1

        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0

        if qty > 0:
            self.hold += 1
            close = self.closes[-1]
            self.peak = max(self.peak, close)
            entry = self._entry_price(holding)
            ret = (close / entry - 1) * 10_000
            retr = (close / self.peak - 1) * 10_000
            if self.mode == "trend":
                if ret <= -STOP_BPS or retr <= -TRAIL_BPS or self.hold >= MAX_HOLD_BARS:
                    order = self._sell(state, qty)
                    self._exit_all()
                    return [order] if order else []
                if not self.pyramided and ret >= PYR_AT_BPS:
                    self.pyramided = True
                    order = self._buy(state, PYR_SIZE)
                    return [order] if order else []
                if self.stage == 0 and ret >= TP1_BPS:
                    self.stage = 1
                    order = self._sell(state, qty // 3)
                    return [order] if order else []
                if self.stage == 1 and ret >= TP2_BPS:
                    self.stage = 2
                    order = self._sell(state, qty // 2)
                    return [order] if order else []
                if self.stage == 2 and ret >= TP3_BPS:
                    order = self._sell(state, qty)
                    self._exit_all()
                    return [order] if order else []
            else:  # quiet-mode scalp
                if ret >= QUIET_TP_BPS or ret <= -QUIET_STOP_BPS or self.hold >= QUIET_HOLD_BARS:
                    order = self._sell(state, qty)
                    self._exit_all()
                    return [order] if order else []
            return []

        if len(self.closes) < LOOK_BARS or self.cool > 0:
            return []

        close = self.closes[-1]
        seg = self.closes[-LOOK_BARS:]
        rng = (max(seg) / min(seg) - 1) * 10_000
        # 5-minute move: don't chase a spike that already ran.
        run5 = (close / self.closes[-6] - 1) * 10_000

        if (rng >= VOL_MIN_BPS
                and close >= max(self.closes[-BREAKOUT_BARS - 1:-1])
                and run5 <= CHASE_MAX_BPS):
            self.hold = 0
            self.peak = close
            self.mode = "trend"
            self.pyramided = False
            self.stage = 0
            order = self._buy(state, SIZE)
            return [order] if order else []

        if (rng < VOL_MIN_BPS and rng >= QUIET_VOL_BPS
                and close >= max(self.closes[-QUIET_BREAKOUT_BARS - 1:-1])
                and run5 <= CHASE_MAX_BPS
                and close >= sum(seg) / LOOK_BARS):
            self.hold = 0
            self.peak = close
            self.mode = "quiet"
            self.pyramided = False
            self.stage = 0
            order = self._buy(state, QUIET_SIZE)
            return [order] if order else []
        return []


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
