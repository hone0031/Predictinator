"""Simple heuristic predictor for item trends.

This module exposes a tiny scoring function that uses a sparkline/time-series array
to compute a slope, percent change and a combined score. This score is used to
predict up/down over the next week as a basic baseline model.
"""
from typing import Dict, Any, Optional
import numpy as np
from . import model as _model
from . import trainer as _trainer


def score_from_series(series: Optional[list]) -> Dict[str, float]:
    """Compute a simple score given a numeric series (list-like).

    Returns a dict with 'score', 'percent_change', and 'slope'.
    """
    if not series or len(series) < 2:
        return {"score": 0.0, "percent_change": 0.0, "slope": 0.0}

    arr = np.array(series, dtype=float)

    # Use a recent window to capture short-term trend (e.g., 14 points)
    window = 14
    if arr.size > window:
        arr = arr[-window:]

    x = np.arange(arr.size)

    # Linear fit (slope)
    slope, intercept = np.polyfit(x, arr, 1)

    first = arr[0]
    last = arr[-1]
    percent = ((last - first) / first) * 100.0 if first != 0 else 0.0

    mean = float(arr.mean()) if arr.size else 1.0
    norm_slope = slope / mean if mean != 0 else 0.0

    # Combine metrics: percent change is weighted more heavily
    score = percent * 0.6 + (norm_slope * 100.0) * 0.4

    return {"score": float(score), "percent_change": float(percent), "slope": float(slope)}


def predict_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Return prediction dict for a single normalized item (as returned by client).

    Output includes name, chaosValue, score fields and boolean 'up' prediction.
    """
    series = item.get("sparkline")
    res = score_from_series(series)

    # Try model predictions (regressor prediction + estimated confidence)
    model_pred = None
    model_conf = None
    try:
        if series:
            # to use model, fetch history from DB (full timestamps)
            from . import db

            name = str(item.get("name") or "")
            hist = db.get_history(name, item.get("type"))
            if hist:
                # classifier probability (if classifier exists) - keep for diagnostics but do not use as UI confidence
                try:
                    _ = _model.predict_from_series(hist)
                except Exception:
                    _ = None
                # regressor numeric 1-day prediction and ensemble-based confidence
                try:
                    reg = _trainer.load_regressor()
                    if reg is not None:
                        feats = _model.extract_features_from_series(hist)
                        if feats is not None:
                            pred_frac = float(reg.predict([feats])[0])
                            model_pred = pred_frac
                            # estimate uncertainty from ensemble spread if possible
                            try:
                                rf = None
                                if hasattr(reg, "named_steps"):
                                    rf = reg.named_steps.get("randomforestregressor")
                                # fallback: try attribute access
                                if rf is None and hasattr(reg, "steps"):
                                    for name, step in reg.steps:
                                        if name.lower().startswith("randomforest"):
                                            rf = step
                                            break
                                if rf is not None and hasattr(rf, "estimators_"):
                                    import numpy as _np

                                    tree_preds = []
                                    for est in rf.estimators_:
                                        try:
                                            p = est.predict([feats])[0]
                                            tree_preds.append(p)
                                        except Exception:
                                            continue
                                    if tree_preds:
                                        std = float(_np.std(_np.array(tree_preds)))
                                        # If we have calibration info from training, use it.
                                        try:
                                            calib = _trainer.load_regressor_calibration()
                                            if calib is not None and hasattr(calib, "predict"):
                                                # isotonic/regressor calibrator: predict expected error from std
                                                try:
                                                    expected_err = float(calib.predict([std])[0])
                                                    model_conf = 1.0 / (1.0 + expected_err)
                                                except Exception:
                                                    model_conf = 1.0 / (1.0 + std)
                                            else:
                                                model_conf = 1.0 / (1.0 + std)
                                        except Exception:
                                            model_conf = 1.0 / (1.0 + std)
                            except Exception:
                                model_conf = None
                except Exception:
                    model_pred = None
    except Exception:
        model_prob = None
        model_pred = None

    # Prefer regressor numeric prediction for the displayed score if available
    if model_pred is not None:
        score = float(model_pred) * 100.0
        up = model_pred > 0.0
    else:
        score = res["score"]
        up = score > 0.5

    # Prefer percent change from API raw data when available (fragments use receiveSparkLine.totalChange)
    percent = res.get("percent_change", 0.0)
    try:
        raw = item.get("raw") or {}
        if isinstance(raw, dict):
            # try receiveSparkLine/ paySparkLine totalChange fields
            rcv = raw.get("receiveSparkLine")
            if isinstance(rcv, dict):
                pct = rcv.get("totalChange")
                if pct is not None:
                    percent = float(pct)
            else:
                pay = raw.get("paySparkLine")
                if isinstance(pay, dict):
                    pct = pay.get("totalChange")
                    if pct is not None:
                        percent = float(pct)
            # fallback: some endpoints include chaosEquivalent or chaosValue but not a percent series
    except Exception:
        pass

    out = {
        "name": item.get("name"),
        "chaosValue": item.get("chaosValue"),
        "score": float(score),
        "percent_change": float(percent),
        "slope": res["slope"],
        "up": bool(up),
    }
    if model_pred is not None:
        out["model_pred"] = float(model_pred)
    # always expose regressor-based confidence if available under a stable key
    if model_conf is not None:
        out["model_confidence"] = float(model_conf)
    return out


def train_model(horizon_steps: int = 7) -> Optional[str]:
    """Train model using DB data and return a text report or None if not enough data."""
    # By default train a 1-day regressor (as requested). Respect the caller
    # horizon_steps if provided (but solver uses 1-day regression primarily).
    try:
        if horizon_steps == 1:
            return _trainer.train_regressor(horizon_steps)
        # fallback to existing classifier pipeline for other horizons
        return _model.train_and_persist(horizon_steps)
    except Exception as e:
        return f"Training error: {e}"


if __name__ == "__main__":
    # tiny smoke test
    demo = [1, 1.1, 1.05, 1.2, 1.25, 1.3]
    print(score_from_series(demo))
