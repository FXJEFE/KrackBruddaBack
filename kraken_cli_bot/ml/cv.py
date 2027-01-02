"""Purged, embargoed walk-forward splits. No shuffling."""
from signals.config import env_int


def walk_forward(n, n_folds=None, embargo=None, purge=None, min_train=None):
    n_folds = env_int("ML_FOLDS", 4) if n_folds is None else n_folds
    embargo = env_int("ML_EMBARGO", 6) if embargo is None else embargo
    purge = env_int("ML_PURGE", 6) if purge is None else purge
    min_train = env_int("ML_MIN_TRAIN", 40) if min_train is None else min_train
    if n < min_train + n_folds:
        return []
    fold = max(8, (n - min_train) // n_folds)
    splits = []
    for k in range(n_folds):
        test_start = min_train + k * fold
        test_end = n if k == n_folds - 1 else min(n, test_start + fold)
        if test_start >= n or test_end - test_start < 4:
            continue
        train_end = max(0, test_start - purge)
        train_idx = list(range(0, train_end))
        test_idx = list(range(test_start, test_end))
        # Embargo: drop train samples whose label horizon overlaps the test window.
        train_idx = [i for i in train_idx if i + embargo < test_start]
        if len(train_idx) < 20 or not test_idx:
            continue
        splits.append((train_idx, test_idx))
    return splits
