"""Shared reading objects. A missing score is None, never 0."""
from dataclasses import dataclass, field, asdict


@dataclass
class SourceReading:
    source: str
    kind: str
    symbol: str
    observed_at: float | None = None
    score: float | None = None
    confidence: float = 0.0
    features: dict = field(default_factory=dict)
    missing: bool = True
    error: str | None = None
    enabled: bool = True

    def as_dict(self):
        return asdict(self)


def missing(source, kind, symbol, error=None, enabled=True, observed_at=None):
    return SourceReading(
        source=source, kind=kind, symbol=symbol, observed_at=observed_at,
        score=None, confidence=0.0, features={}, missing=True, error=error, enabled=enabled,
    )


def present(source, kind, symbol, score, observed_at, confidence=0.5, features=None):
    return SourceReading(
        source=source, kind=kind, symbol=symbol, observed_at=observed_at,
        score=None if score is None else float(score),
        confidence=float(confidence), features=features or {},
        missing=score is None, error=None, enabled=True,
    )


def clip(x, lo=-1.0, hi=1.0):
    if x is None:
        return None
    return max(lo, min(hi, float(x)))
