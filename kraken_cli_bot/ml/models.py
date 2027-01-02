"""Model zoo. Optional libraries are skipped when import fails. Scaler lives with the model."""
import pickle
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from signals.config import data_dir

FEATURE_SKIP = {"ts", "i", "close", "symbol", "timeframe", "garch_method", "garch_regime"}


def matrix(rows, keys=None):
    keys = keys or feature_keys(rows)
    x = []
    for row in rows:
        x.append([0.0 if row.get(k) is None else float(row.get(k)) for k in keys])
    return np.asarray(x, dtype=float), keys


def feature_keys(rows):
    keys = []
    seen = set()
    for row in rows:
        for k, v in row.items():
            if k in FEATURE_SKIP or k in seen:
                continue
            if isinstance(v, (int, float)) or v is None:
                keys.append(k); seen.add(k)
    return keys


class ScaledModel:
    def __init__(self, name, estimator):
        self.name = name
        self.estimator = estimator
        self.scaler = StandardScaler()
        self.keys = None
        self.fitted_on = None  # fold id, for tests

    def fit(self, rows, y, fold_id=None):
        x, keys = matrix(rows)
        self.keys = keys
        self.scaler.fit(x)  # fold-scoped: caller passes train rows only
        xs = self.scaler.transform(x)
        self.estimator.fit(xs, y)
        self.fitted_on = fold_id
        return self

    def predict_proba(self, rows):
        x, _ = matrix(rows, self.keys)
        xs = self.scaler.transform(x)
        if hasattr(self.estimator, "predict_proba"):
            p = self.estimator.predict_proba(xs)
            return p[:, 1] if p.ndim == 2 else p
        if hasattr(self.estimator, "decision_function"):
            z = self.estimator.decision_function(xs)
            return 1.0 / (1.0 + np.exp(-z))
        return np.asarray(self.estimator.predict(xs), dtype=float)

    def scaler_mean(self):
        return None if self.scaler.mean_ is None else self.scaler.mean_.copy()


def make_baseline():
    return ScaledModel("baseline", LogisticRegression(max_iter=200, class_weight="balanced"))


def make_xgb(params=None):
    try:
        from xgboost import XGBClassifier
    except Exception:
        return None
    p = {"n_estimators": 40, "max_depth": 3, "learning_rate": 0.1, "subsample": 0.9,
         "eval_metric": "logloss", "n_jobs": 1, "verbosity": 0}
    p.update(params or {})
    return ScaledModel("xgboost", XGBClassifier(**p))


def make_lgbm(params=None):
    try:
        from lightgbm import LGBMClassifier
    except Exception:
        return None
    p = {"n_estimators": 40, "max_depth": 3, "learning_rate": 0.1, "verbosity": -1, "n_jobs": 1}
    p.update(params or {})
    return ScaledModel("lightgbm", LGBMClassifier(**p))


def make_catboost(params=None):
    try:
        from catboost import CatBoostClassifier
    except Exception:
        return None
    p = {"iterations": 40, "depth": 3, "learning_rate": 0.1, "verbose": False, "allow_writing_files": False}
    p.update(params or {})
    return ScaledModel("catboost", CatBoostClassifier(**p))


class LSTMWrap:
    """Tiny Keras LSTM on lagged sequences. Skipped when TensorFlow is missing."""

    def __init__(self, seq=8):
        self.seq = seq
        self.model = None
        self.scaler = StandardScaler()
        self.keys = None
        self.name = "lstm"
        self.fitted_on = None

    def _seq(self, rows):
        x, keys = matrix(rows, self.keys)
        self.keys = keys
        xs = self.scaler.transform(x) if hasattr(self.scaler, "mean_") else x
        out = []
        for i in range(len(xs)):
            start = max(0, i - self.seq + 1)
            chunk = xs[start:i + 1]
            if len(chunk) < self.seq:
                pad = np.zeros((self.seq - len(chunk), xs.shape[1]))
                chunk = np.vstack([pad, chunk])
            out.append(chunk)
        return np.asarray(out)

    def fit(self, rows, y, fold_id=None):
        try:
            from tensorflow import keras
        except Exception:
            return None
        x, keys = matrix(rows)
        self.keys = keys
        self.scaler.fit(x)
        seq = self._seq(rows)
        model = keras.Sequential([
            keras.layers.Input(shape=(self.seq, seq.shape[-1])),
            keras.layers.LSTM(8),
            keras.layers.Dense(1, activation="sigmoid"),
        ])
        model.compile(optimizer="adam", loss="binary_crossentropy")
        model.fit(seq, np.asarray(y), epochs=4, batch_size=16, verbose=0)
        self.model = model
        self.fitted_on = fold_id
        return self

    def predict_proba(self, rows):
        seq = self._seq(rows)
        return self.model.predict(seq, verbose=0).reshape(-1)

    def scaler_mean(self):
        return None if not hasattr(self.scaler, "mean_") else self.scaler.mean_.copy()


def make_lstm():
    try:
        import tensorflow  # noqa: F401
    except Exception:
        return None
    return LSTMWrap()


def zoo(params=None):
    params = params or {}
    models = [make_baseline()]
    for maker, name in ((make_xgb, "xgboost"), (make_lgbm, "lightgbm"), (make_catboost, "catboost")):
        m = maker(params.get(name))
        if m is not None:
            models.append(m)
    lstm = make_lstm()
    if lstm is not None:
        models.append(lstm)
    return models


def save_bundle(bundle, data=None):
    path = data_dir(data) / "ml_bundle.pkl"
    path.write_bytes(pickle.dumps(bundle))
    return path


def load_bundle(data=None):
    path = data_dir(data) / "ml_bundle.pkl"
    if not path.exists():
        return None
    return pickle.loads(path.read_bytes())
