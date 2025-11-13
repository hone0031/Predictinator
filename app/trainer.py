"""Trainer that builds a dataset from CSV or synthetic series and fits the simple model.

CSV format expected: name,timestamp,chaos  (timestamp optional; rows for each item)
"""
from typing import List,Tuple,Optional
import csv
from collections import defaultdict
from .features import extract_features_from_series
from .model import SKRegressor


def load_csv_as_histories(path: str) -> List[Tuple[str, List[Tuple[int,float]]]]:
    # returns list of (name, series)
    groups = defaultdict(list)
    with open(path, newline='', encoding='utf-8') as f:
        r = csv.reader(f)
        for row in r:
            if not row:
                continue
            # flexible: accept 2 or 3 columns
            if len(row) >= 3:
                name = row[0]
                try:
                    ts = int(row[1])
                except Exception:
                    ts = 0
                try:
                    val = float(row[2])
                except Exception:
                    continue
            elif len(row) == 2:
                name = row[0]
                ts = 0
                try:
                    val = float(row[1])
                except Exception:
                    continue
            else:
                continue
            groups[name].append((ts, val))
    # sort each by timestamp
    out = []
    for name, arr in groups.items():
        arr_sorted = sorted(arr, key=lambda x: x[0])
        out.append((name, arr_sorted))
    return out


def build_dataset_from_histories(histories: List[Tuple[str, List[Tuple[int,float]]]], horizon_steps: int = 1):
    X = []
    y = []
    for name, series in histories:
        if not series or len(series) < 5:
            continue
        # sliding windows
        for i in range(0, len(series) - horizon_steps):
            window = series[: i + 1]
            feats = extract_features_from_series(window)
            if feats is None:
                continue
            try:
                now_val = float(series[i][1])
                future_val = float(series[i + horizon_steps][1])
            except Exception:
                continue
            if now_val == 0:
                continue
            target = (future_val - now_val) / now_val
            X.append(feats)
            y.append(target)
    return X, y


def train_from_csv(csv_path: str, save_path: str = "model_rf.joblib") -> str:
    histories = load_csv_as_histories(csv_path)
    X, y = build_dataset_from_histories(histories, horizon_steps=1)
    if not X:
        return "No training data found in CSV."
    model = SKRegressor()
    model.fit(X, y)
    model.save(save_path)
    return f"Trained model on {len(X)} samples and saved to {save_path}."


def train_on_synthetic(save_path: str = "model_rf.joblib") -> str:
    # build tiny synthetic dataset for smoke tests
    histories = []
    import time
    now = int(time.time())
    for i in range(20):
        name = f"item_{i}"
        base = 1.0 + (i * 0.1)
        series = []
        for t in range(30):
            # small upward or downward trends
            val = base * (1.0 + 0.01 * t) if (i % 2 == 0) else base * (1.0 - 0.005 * t)
            series.append((now + t, val))
        histories.append((name, series))
    X, y = build_dataset_from_histories(histories, horizon_steps=1)
    model = SKRegressor()
    model.fit(X, y)
    model.save(save_path)
    return f"Trained synthetic model on {len(X)} samples and saved to {save_path}."
