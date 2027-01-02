"""Freshness guard reused from the AutoSnipe INTEL_MAX_AGE_SEC pattern."""
from signals.config import FUTURE_SKEW_SEC, max_age_sec


def is_fresh(observed_at, now, max_age=None):
    if observed_at is None:
        return False
    max_age = max_age_sec() if max_age is None else max_age
    if observed_at > now + FUTURE_SKEW_SEC:
        return False
    return (now - observed_at) <= max_age


def apply(reading, now, max_age=None):
    if reading is None:
        return None
    if reading.missing:
        return reading
    if not is_fresh(reading.observed_at, now, max_age):
        reading.missing = True
        reading.score = None
        reading.error = "stale signal"
        reading.confidence = 0.0
    return reading
