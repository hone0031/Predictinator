"""Feature extraction utilities (small, dependency-free).

We compute a compact feature vector from a time series of (timestamp, value)
without relying on numpy. Features:
- percent change over recent windows (1,3,7)
- recent mean differences relative to last value
- volatility (std) over windows
- simple linear slope (least squares)
- last value
"""
from typing import List, Tuple, Optional
import math

Number = float


def _mean(xs: List[Number]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: List[Number]) -> float:
    if not xs:
        return 0.0
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / len(xs)
    return math.sqrt(var)


def _slope(xs: List[Number]) -> float:
    # simple least-squares slope for points (0..n-1) vs xs
    n = len(xs)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = _mean(xs)
    num = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(xs))
    den = sum((i - x_mean) ** 2 for i in range(n))
    return num / den if den != 0 else 0.0


def extract_features_from_series(series: List[Tuple[int, float]]) -> Optional[List[float]]:
    """Return a small feature vector from a series of (timestamp, value).

    Returns None if not enough data.
    """
    if not series or len(series) < 4:
        return None

    # keep numeric values only and cap the window
    vals = [float(v) for _, v in series]
    if len(vals) > 30:
        vals = vals[-30:]

    last = vals[-1]

    def pct_change(n: int) -> float:
        if len(vals) < n + 1:
            return 0.0
        prev = vals[-n-1]
        return (last - prev) / prev if prev != 0 else 0.0

    features: List[float] = []
    # momentum features
    for n in (1, 3, 7):
        features.append(pct_change(n))

    # moving average differences
    def ma(n: int) -> float:
        w = vals[-n:] if len(vals) >= n else vals
        return _mean(w)

    for n in (3, 7):
        m = ma(n)
        features.append((m - last) / last if last != 0 else 0.0)

    # volatility
    for n in (3, 7):
        w = vals[-n:] if len(vals) >= n else vals
        features.append(_std(w))

    # slope
    features.append(_slope(vals))

    # last value scaled
    features.append(last)

    return features
