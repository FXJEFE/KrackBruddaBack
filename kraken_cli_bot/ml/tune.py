"""Optuna TPE search on purged walk-forward folds. No shuffling."""
import numpy as np

from ml.cv import walk_forward
from ml.metrics import trade_stats
from ml.models import make_catboost, make_lgbm, make_xgb
from signals.config import env_int


def _oos_precision(maker, rows, y, rets, params):
    splits = walk_forward(len(rows))
    takes, ys, rs = [], [], []
    for train_idx, test_idx in splits:
        model = maker(params)
        if model is None:
            return 0.0
        model.fit([rows[i] for i in train_idx], [y[i] for i in train_idx])
        proba = model.predict_proba([rows[i] for i in test_idx])
        take = proba >= 0.70
        takes.extend(take.tolist())
        ys.extend([y[i] for i in test_idx])
        rs.extend([rets[i] for i in test_idx])
    stats = trade_stats(ys, rs, takes)
    if stats["precision"] is None:
        return 0.0
    # Loss-averse: precision first, then expectancy, then smaller drawdown.
    return float(stats["precision"] + 0.25 * (stats["expectancy"] or 0) - 0.1 * (stats["max_drawdown"] or 0))


def tune_model(name, rows, y, rets, n_trials=None):
    n_trials = env_int("ML_OPTUNA_TRIALS", 8) if n_trials is None else n_trials
    makers = {"xgboost": make_xgb, "lightgbm": make_lgbm, "catboost": make_catboost}
    maker = makers.get(name)
    if maker is None or maker() is None:
        return {}
    try:
        import optuna
        optuna.logging.set_verbosity(optuna.logging.WARNING)
    except Exception:
        return {}

    def objective(trial):
        params = {
            "max_depth": trial.suggest_int("max_depth", 2, 4),
            "learning_rate": trial.suggest_float("learning_rate", 0.03, 0.2),
        }
        if name == "catboost":
            params["depth"] = params.pop("max_depth")
            params["iterations"] = trial.suggest_int("iterations", 20, 60)
        else:
            params["n_estimators"] = trial.suggest_int("n_estimators", 20, 60)
        return _oos_precision(maker, rows, y, rets, params)

    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=7))
    study.optimize(objective, n_trials=n_trials, show_progress_bar=False)
    return dict(study.best_params)
