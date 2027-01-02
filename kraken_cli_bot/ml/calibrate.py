"""Probability calibration on held-out folds."""
import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression


class Calibrator:
    def __init__(self):
        self.iso = IsotonicRegression(out_of_bounds="clip")
        self.platt = LogisticRegression(max_iter=200)
        self.mode = "iso"

    def fit(self, proba, y):
        p = np.asarray(proba, dtype=float).reshape(-1, 1)
        y = np.asarray(y)
        if len(np.unique(y)) < 2 or len(y) < 8:
            self.mode = "identity"
            return self
        try:
            self.iso.fit(p.ravel(), y)
            self.mode = "iso"
        except Exception:
            self.platt.fit(p, y)
            self.mode = "platt"
        return self

    def transform(self, proba):
        p = np.asarray(proba, dtype=float)
        if self.mode == "identity":
            return p
        if self.mode == "platt":
            return self.platt.predict_proba(p.reshape(-1, 1))[:, 1]
        return self.iso.transform(p)
