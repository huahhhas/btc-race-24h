"""BTC 24h race bot — deep-dip mean reversion (from scratch).

Strategy: Bollinger-band dip ladder on 1-minute CBBTC closes.
  * Bands: 35-bar simple moving average of closes, +/- K standard deviations.
  * Entry: buy a $200 tranche when the close falls to the 2.4-sigma lower band
    (RSI(14) <= 35 confirms the dip is stretched, not just drifting).
  * Scale in: a second $200 tranche at the 2.7-sigma band, a third at the
    3.0-sigma band, as the dip deepens. At most $600 (60% of equity) in play.
  * Exits (checked every bar, never gated by the entry filters):
      - take profit at +120 bps vs the average entry close,
      - stop loss at -60 bps vs the average entry close,
      - time stop: flatten 360 bars after the first tranche.
  * Drawdown guard: if equity falls 5% from its peak, flatten and pause
    new entries for 120 bars, then reset the peak.
  * Cooldown: 10 bars after any exit before a new first entry.

Why this shape: on the 24h dev window, 1-minute returns are ~7 bps noise and a
full-size round trip costs ~26-44 bps, so fast scalping bleeds. But deep dips
(2.5 sigma below the 30-35 min mean) revert on average +31 bps over 60 bars,
+39 over 90, +69 over 240, and deeper dips revert more — so the bot buys only
rare, deep dips, scales in as they deepen, and holds up to 6 hours for the
reversion. Dev-window grade-local (revised, SL 60 bps): +$15.13 net PnL,
23 trades, 0.74% max DD.

Deterministic: no randomness, no wall clock, no reads outside /bot. The only
state is the close history and a few counters, all derived from the batches.
Python 3.13, standard library only; speaks agent-fun/bars-replay/v1 through
the vendored kit shim (vendor/makefun_bars.py).
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tuned parameters (grid-searched on the dev window; neighbours all positive) ---
BAND_BARS = 35            # Bollinger window (1-min closes)
TIERS = (2400, 2700, 3000)  # lower-band widths in thousandths of a sigma
TRANCHE = 200_000_000     # $200 per tranche, in quote units (1e6 per USDC)
RSI_BARS = 14
RSI_MAX = 35              # entries only when RSI(14) is at most this
TAKE_PROFIT_BPS = 120     # exit when close is this far above average entry
STOP_LOSS_BPS = 60        # exit when close is this far below average entry
                          # (sweep: SL 60 -> +$15.13 vs SL 80 -> +$14.27 on dev;
                          #  SL 100 -> +$14.28, SL 120 -> +$12.89 — robust region)
MAX_HOLD_BARS = 360       # flatten this many bars after the first tranche
COOLDOWN_BARS = 10        # wait after an exit before a new first entry
DD_STOP_BPS = 500         # 5% equity drawdown from peak: flatten + pause
DD_PAUSE_BARS = 120
MAX_SLIPPAGE_BPS = 150    # fills are at the next bar's open; 1-min moves are ~7 bps sd
MIN_NOTIONAL = 100_000_000  # $100 minimum sensible tranche (harness minimum is $1)


def rsi(closes, n):
    """Simple RSI over the last n bars (average gain / average loss)."""
    if len(closes) < n + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - n, len(closes)):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / n
    avg_loss = losses / n
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


class DipLadder:
    """The strategy state: close history plus position bookkeeping."""

    def __init__(self):
        self.closes = []
        self.tier = 0            # tranches currently held (0 = flat)
        self.entry_px = 0        # average entry close across tranches
        self.entry_bar = -1      # seq of the first tranche
        self.last_exit = -10 ** 9
        self.peak_equity = 1_000_000_000
        self.halt_until = -1

    def on_batch(self, state, batch):
        # Only decide on bars that actually carry CBBTC; a missing bar leaves
        # the history untouched (the window has no gaps on the dev data).
        if not any(b.get("symbol") == SYMBOL for b in batch.get("bars", [])):
            return []
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        seq = state.seq
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding else 0
        cash = state.cash
        equity = state.equity

        # --- drawdown guard: flatten + pause, then reset the peak ---
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd_bps = (self.peak_equity - equity) * 10000 // self.peak_equity if self.peak_equity else 0
        if seq < self.halt_until:
            if qty > 0:
                self.tier = 0
                return [self._sell(qty)]
            return []
        if dd_bps >= DD_STOP_BPS:
            self.halt_until = seq + DD_PAUSE_BARS
            self.peak_equity = equity
            if qty > 0:
                self.tier = 0
                return [self._sell(qty)]
            return []

        if len(self.closes) < BAND_BARS + 1:
            return []
        window = self.closes[-BAND_BARS:]
        mean = sum(window) / BAND_BARS
        var = sum((x - mean) ** 2 for x in window) / BAND_BARS
        sd = math.sqrt(var)
        if sd <= 0 or mean <= 0:
            return []
        lowers = [mean - (k / 1000.0) * sd for k in TIERS]
        r = rsi(self.closes, RSI_BARS)

        if qty > 0:
            # --- exits: never gated by the entry filters ---
            avg_entry = self.entry_px
            if avg_entry and close * 10000 >= avg_entry * (10000 + TAKE_PROFIT_BPS):
                return [self._exit(qty, seq)]
            if avg_entry and close * 10000 <= avg_entry * (10000 - STOP_LOSS_BPS):
                return [self._exit(qty, seq)]
            if seq - self.entry_bar >= MAX_HOLD_BARS:
                return [self._exit(qty, seq)]
            # --- scale in as the dip deepens (RSI gates entries only) ---
            if self.tier < len(TIERS) and seq - self.last_exit >= COOLDOWN_BARS:
                if close <= lowers[self.tier] and (r is None or r <= RSI_MAX):
                    amt = min(TRANCHE, cash)
                    if amt >= MIN_NOTIONAL:
                        self.tier += 1
                        if self.entry_px:
                            self.entry_px = (self.entry_px * (self.tier - 1) + close) // self.tier
                        else:
                            self.entry_px = close
                        return [self._buy(amt)]
            return []

        # --- flat: first tranche on a deep dip ---
        if seq - self.last_exit < COOLDOWN_BARS:
            return []
        if close <= lowers[0] and (r is None or r <= RSI_MAX):
            amt = min(TRANCHE, cash)
            if amt >= MIN_NOTIONAL:
                self.tier = 1
                self.entry_px = close
                self.entry_bar = seq
                return [self._buy(amt)]
        return []

    def _exit(self, qty, seq):
        self.tier = 0
        self.last_exit = seq
        return self._sell(qty)

    @staticmethod
    def _buy(notional):
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": notional, "max_slippage_bps": MAX_SLIPPAGE_BPS}

    @staticmethod
    def _sell(qty):
        return {"side": "sell", "symbol": SYMBOL,
                "qty": qty, "max_slippage_bps": MAX_SLIPPAGE_BPS}


_BOT = DipLadder()


def on_batch(state, batch):
    return _BOT.on_batch(state, batch)


makefun_bars.run(on_batch)
