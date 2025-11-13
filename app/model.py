"""Sklearn-backed regressor wrapper using RandomForestRegressor.

This module provides a thin wrapper around a scikit-learn pipeline
(StandardScaler + RandomForestRegressor). It exposes a small API similar
to the previous SimpleLinearRegressor to minimize changes elsewhere in the
codebase: fit, predict, predict_one, save, load.
"""
from pathlib import Path
from typing import List, Optional
import joblib

from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


DEFAULT_MODEL_PATH = Path("model_rf.joblib")


class SKRegressor:
    """Wrapper around an sklearn pipeline (StandardScaler -> RandomForestRegressor)."""

    def __init__(self):
        self.pipeline = None

    def fit(self, X: List[List[float]], y: List[float], n_estimators: int = 200) -> "SKRegressor":
        if not X:
            raise ValueError("Empty training data")
        pipe = make_pipeline(StandardScaler(), RandomForestRegressor(n_estimators=n_estimators, random_state=42))
        pipe.fit(X, y)
        self.pipeline = pipe
        return self

    def predict(self, X: List[List[float]]) -> List[float]:
        if self.pipeline is None:
            raise ValueError("Model is not trained")
        return list(self.pipeline.predict(X))

    def predict_one(self, xi: List[float]) -> float:
        return float(self.predict([xi])[0])

    def save(self, path: str | Path = DEFAULT_MODEL_PATH) -> None:
        p = Path(path)
        p_parent = p.parent
        if not p_parent.exists():
            try:
                p_parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        joblib.dump(self.pipeline, str(p))

    @staticmethod
    def load(path: str | Path = DEFAULT_MODEL_PATH) -> Optional["SKRegressor"]:
        p = Path(path)
        if not p.exists():
            return None
        try:
            pipe = joblib.load(str(p))
            inst = SKRegressor()
            inst.pipeline = pipe
            return inst
        except Exception:
            return None
