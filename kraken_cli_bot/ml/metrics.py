"""OOS precision, expectancy, drawdown, abstain rate. Accuracy is not the objective."""
import numpy as np


def trade_stats(y, rets, take):
    y = np.asarray(y)
    rets = np.asarray(rets, dtype=float)
    take = np.asarray(take, dtype=bool)
    n = len(y)
    taken = int(take.sum())
    abstain = 1.0 - taken / n if n else 1.0
    if taken == 0:
        return {"n": n, "taken": 0, "precision": None, "expectancy": None, "max_drawdown": 0.0, "abstain": abstain}
    wins = (y[take] == 1).sum()
    precision = wins / taken
    pnl = rets[take]
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(equity)
    dd = float((peak - equity).max()) if len(equity) else 0.0
    return {
        "n": n, "taken": taken, "precision": float(precision),
        "expectancy": float(pnl.mean()), "max_drawdown": dd, "abstain": abstain,
    }


def beats_baseline(model, baseline):
    if model.get("precision") is None or baseline.get("precision") is None:
        return False
    if model["taken"] < 3:
        return False
    if model["precision"] < baseline["precision"]:
        return False
    if (model.get("expectancy") or -1) < (baseline.get("expectancy") or 0):
        return False
    if (model.get("max_drawdown") or 0) > (baseline.get("max_drawdown") or 0) + 1e-9:
        return False
    return True
