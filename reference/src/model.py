"""Model training and prediction utilities for Predictinator.

This module trains a RandomForestClassifier to predict whether an item's chaos
value will be higher after a target horizon (in seconds). It extracts simple
features from historical series: momentum (pct changes over windows), volatility,
and recent slope.
"""
from typing import List, Tuple, Optional
import numpy as np
import pickle
from pathlib import Path
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report

from . import db

MODEL_PATH = Path.home() / "AppData" / "Local" / "Predictinator" / "model.pkl"


def extract_features_from_series(series: List[Tuple[int, float]]) -> Optional[List[float]]:
    """Given series as list of (timestamp, chaos) sorted asc, return feature vector.

    Features:
    - percent change over last 1/3/7/14 points (or available)
    - volatility (std) over last 14
    - slope (least-squares) over last 14
    """
    if not series or len(series) < 4:
        return None

    times = np.array([int(t) for t, v in series])
    vals = np.array([float(v) for t, v in series], dtype=float)

    # use last up to 30 points
    if vals.size > 30:
        vals = vals[-30:]
        times = times[-30:]

    # helper: pct change over n periods
    def pct_change(n):
        if vals.size < n + 1:
            return 0.0
        prev = vals[-n-1]
        return (vals[-1] - prev) / prev if prev != 0 else 0.0

    features = []
    # momentum features
    for n in (1, 3, 7, 14):
        features.append(pct_change(n))

    # moving averages (relative to last price)
    def ma(n):
        if vals.size < n:
            return float(vals.mean())
        return float(vals[-n:].mean())

    last = float(vals[-1])
    for n in (3, 7, 14):
        features.append((ma(n) - last) / last if last != 0 else 0.0)

    # volatility over windows
    for n in (3, 7, 14):
        w = min(n, vals.size)
        features.append(float(np.std(vals[-w:])))

    # slope over the recent window
    x = np.arange(vals.size)
    slope, _ = np.polyfit(x, vals, 1)
    features.append(float(slope))

    # temporal features: one-hot weekday encoding (Mon..Sun) and days since first point
    try:
        dow = int((times[-1] // 86400) % 7)
    except Exception:
        dow = 0
    # one-hot weekday (7 dims)
    for k in range(7):
        features.append(1.0 if k == dow else 0.0)
    try:
        days_since_start = float((times[-1] - times[0]) / 86400.0)
    except Exception:
        days_since_start = 0.0
    features.append(days_since_start)

    # last price to give scale context
    features.append(last)

    return features



def make_training_dataset(horizon_steps: int = 7) -> Tuple[List[List[float]], List[int]]:
    """Build X, y using DB data. horizon_steps refers to number of points ahead to compare.

    y=1 if price at t+horizon_steps > price at t else 0.
    """
    X = []
    y = []
    for item_id, name, typ in db.get_all_items():
        hist = db.get_history(name, typ)
        # hist is list of (ts, chaos)
        if not hist or len(hist) < horizon_steps + 5:
            continue
        # build samples from sliding windows
        vals = hist
        for i in range(0, len(vals) - horizon_steps - 1):
            window = vals[: i + 1]
            features = extract_features_from_series(window)
            if features is None:
                continue
            future_val = vals[i + horizon_steps][1]
            now_val = vals[i][1]
            label = 1 if future_val > now_val else 0
            X.append(features)
            y.append(label)

    return X, y


def train_and_persist(horizon_steps: int = 7) -> Optional[str]:
    X, y = make_training_dataset(horizon_steps)
    if not X:
        return None

    X = np.array(X)
    y = np.array(y)

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
    clf = make_pipeline(StandardScaler(), RandomForestClassifier(n_estimators=100, random_state=42))
    clf.fit(X_train, y_train)

    preds = clf.predict(X_test)
    report = classification_report(y_test, preds)

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MODEL_PATH, "wb") as f:
        pickle.dump(clf, f)

    return report


def load_model():
    if not MODEL_PATH.exists():
        return None
    with open(MODEL_PATH, "rb") as f:
        return pickle.load(f)


def predict_from_series(series: List[Tuple[int, float]]):
    model = load_model()
    if model is None:
        return None
    feats = extract_features_from_series(series)
    if feats is None:
        return None
    prob = model.predict_proba([feats])[0]
    # return probability for class 1 (up)
    return float(prob[1])


if __name__ == "__main__":
    print("Training model (this may take a while)...")
    r = train_and_persist()
    if r is None:
        print("Not enough data to train.")
    else:
        print(r)
