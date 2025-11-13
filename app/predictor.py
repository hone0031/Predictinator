"""Prediction helpers: load model and predict on new series.
"""
from typing import List,Tuple,Optional
from .model import SKRegressor
from .features import extract_features_from_series


def predict_from_series(series: List[Tuple[int,float]], model_path: str = "model_rf.joblib") -> Optional[float]:
    model = SKRegressor.load(model_path)
    if model is None:
        return None
    feats = extract_features_from_series(series)
    if feats is None:
        return None
    # model predicts fractional change
    pred = model.predict_one(feats)
    return float(pred)


def score_series_simple(series: List[float]) -> dict:
    # lightweight score function similar to reference but dependency-free
    # Accepts simple numeric series (no timestamps)
    if not series or len(series) < 2:
        return {"score":0.0, "percent_change":0.0, "slope":0.0}
    # convert to pairs with synthetic timestamps
    now_series = [(i, float(v)) for i, v in enumerate(series)]
    feats = extract_features_from_series(now_series)
    pct = feats[0] if feats else 0.0
    slope = feats[-2] if feats and len(feats) >= 2 else 0.0
    score = pct * 100.0 + slope * 10.0
    return {"score":float(score), "percent_change":float(pct*100.0), "slope":float(slope)}
