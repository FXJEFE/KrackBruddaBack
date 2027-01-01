#!/usr/bin/env python3
"""Hard loss limits and margin checks for live Kraken trades.

The owner's rule: only hard loss limits and margin may block a trade.
Prefer a small planned loss over a total loss.
"""
import os

DAILY_LOSS = float(os.environ.get("LIVE_DAILY_LOSS", "0.045"))
PEAK_LOSS = float(os.environ.get("LIVE_PEAK_LOSS", "0.10"))
MIN_LIQ_DISTANCE = float(os.environ.get("LIVE_MIN_LIQ_DISTANCE", "0.08"))
RISK = float(os.environ.get("LIVE_RISK", "0.0075"))


def halt_reason(equity, day_start, peak, daily_limit=None, peak_limit=None, killed=False):
    if killed: return "kill switch is on"
    daily_limit = DAILY_LOSS if daily_limit is None else daily_limit
    peak_limit = PEAK_LOSS if peak_limit is None else peak_limit
    if day_start and equity <= day_start * (1 - daily_limit):
        return f"daily loss limit {daily_limit:.1%} hit"
    if peak and equity <= peak * (1 - peak_limit):
        return f"peak loss limit {peak_limit:.1%} hit"
    return None


def liquidation_price(entry, leverage, side="buy", maintenance=0.005):
    lev = max(float(leverage or 1), 1.0)
    if side == "buy":
        return entry * (1 - 1 / lev + maintenance)
    return entry * (1 + 1 / lev - maintenance)


def liq_distance(entry, leverage, side="buy", maintenance=0.005):
    liq = liquidation_price(entry, leverage, side, maintenance)
    return abs(entry - liq) / entry if entry else 0


def stop_before_liquidation(entry, stop, leverage, side="buy", maintenance=0.005):
    liq = liquidation_price(entry, leverage, side, maintenance)
    if side == "buy": return stop > liq
    return stop < liq


def margin_needed(notional, leverage):
    return abs(notional) / max(float(leverage or 1), 1.0)


def adaptive_size(equity, entry, stop, leverage, available_margin, risk=None, max_share=0.2):
    """Risk a fixed fraction of equity at the stop, then shrink to free margin."""
    risk = RISK if risk is None else risk
    if entry <= 0 or stop <= 0 or equity <= 0: return 0.0, "no price"
    stop_frac = abs(entry - stop) / entry
    if stop_frac <= 0: return 0.0, "stop equals entry"
    risk_usd = equity * risk
    notional = risk_usd / stop_frac
    notional = min(notional, equity * max_share * max(float(leverage or 1), 1.0))
    need = margin_needed(notional, leverage)
    if available_margin is not None and available_margin <= 0:
        return 0.0, "no free margin"
    if available_margin is not None and need > available_margin:
        notional *= available_margin / need
        need = available_margin
    qty = notional / entry
    if qty <= 0: return 0.0, "size rounded to zero"
    return qty, None


def allow_open(equity, day_start, peak, entry, stop, leverage, available_margin, killed=False,
               min_liq=None, maintenance=0.005):
    why = halt_reason(equity, day_start, peak, killed=killed)
    if why: return False, why
    min_liq = MIN_LIQ_DISTANCE if min_liq is None else min_liq
    if float(leverage or 1) > 1:
        dist = liq_distance(entry, leverage, "buy", maintenance)
        if dist < min_liq: return False, f"liquidation only {dist:.1%} away"
        if not stop_before_liquidation(entry, stop, leverage, "buy", maintenance):
            return False, "stop is beyond the liquidation price"
    qty, err = adaptive_size(equity, entry, stop, leverage, available_margin)
    if err: return False, err
    return True, qty
