"""Triple-barrier labels. Barrier width follows GARCH vol. No future features."""
import math

from signals.config import env_float, env_int


def triple_barrier(bars, i, vol, tp_k=None, sl_k=None, max_bars=None):
    """Label the trade opened at bar i close, using later bars only for the outcome.

    Returns (label, ret, bars_held) where label is 1 win, 0 loss/timeout loss, None if unfinished.
    """
    tp_k = env_float("ML_TP_K", 1.5) if tp_k is None else tp_k
    sl_k = env_float("ML_SL_K", 1.0) if sl_k is None else sl_k
    max_bars = env_int("ML_MAX_BARS", 12) if max_bars is None else max_bars
    if i >= len(bars) - 1 or not bars[i]["close"]:
        return None, None, None
    width = vol if vol and vol > 0 else 0.02
    entry = bars[i]["close"]
    tp = entry * (1.0 + tp_k * width)
    sl = entry * (1.0 - sl_k * width)
    last = min(len(bars) - 1, i + max_bars)
    if last <= i:
        return None, None, None
    for j in range(i + 1, last + 1):
        hi, lo, cl = bars[j]["high"], bars[j]["low"], bars[j]["close"]
        hit_sl = lo <= sl
        hit_tp = hi >= tp
        if hit_sl and hit_tp:
            # Conservative: same-bar conflict counts as a loss.
            return 0, sl / entry - 1.0, j - i
        if hit_sl:
            return 0, sl / entry - 1.0, j - i
        if hit_tp:
            return 1, tp / entry - 1.0, j - i
    ret = bars[last]["close"] / entry - 1.0
    return (1 if ret > 0 else 0), ret, last - i


def asymmetric_cost(label, ret, loss_weight=None, miss_weight=None):
    """A losing trade costs more than a missed win."""
    loss_weight = env_float("ML_LOSS_WEIGHT", 2.0) if loss_weight is None else loss_weight
    miss_weight = env_float("ML_MISS_WEIGHT", 0.5) if miss_weight is None else miss_weight
    if label is None or ret is None:
        return None
    if label == 0:
        return -abs(ret) * loss_weight
    return ret * miss_weight
