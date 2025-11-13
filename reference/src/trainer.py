"""Training pipeline for 1-day regression model.

Builds a dataset from the DB where the target is the 1-day forward percent
change and trains a RandomForestRegressor wrapped in a scikit-learn pipeline.
Saves the pipeline to disk and returns a short report (MAE + directional acc).
"""
from typing import List, Tuple, Optional
import numpy as np
from pathlib import Path
import joblib

from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error

from . import db
from .model import extract_features_from_series


MODEL_REG_PATH = Path.home() / "AppData" / "Local" / "Predictinator" / "rf_regressor_1d.joblib"


def make_regression_dataset(horizon_steps: int = 1) -> Tuple[List[List[float]], List[float], List[str]]:
    X = []
    y = []
    items = []
    for item_id, name, typ in db.get_all_items():
        hist = db.get_history(name, typ)
        if not hist or len(hist) < horizon_steps + 5:
            continue
        # sliding windows
        for i in range(0, len(hist) - horizon_steps):
            window = hist[: i + 1]
            feats = extract_features_from_series(window)
            if feats is None:
                continue
            try:
                now_val = float(hist[i][1])
                future_val = float(hist[i + horizon_steps][1])
            except Exception:
                continue
            if now_val == 0:
                continue
            target = (future_val - now_val) / now_val
            X.append(feats)
            y.append(target)
            items.append(str(name))
    return X, y, items


def train_regressor(horizon_steps: int = 1) -> Optional[str]:
    X, y, items = make_regression_dataset(horizon_steps)
    if not X:
        return None

    X = np.array(X)
    y = np.array(y)

    # preserve time ordering: split without shuffling
    # Use TimeSeriesSplit/rolling evaluation to respect temporal order
    from sklearn.model_selection import TimeSeriesSplit

    tscv = TimeSeriesSplit(n_splits=5)
    maes = []
    dir_accs = []
    corrs = []
    per_item_errors = {}
    # For calibration: collect per-sample ensemble std and absolute error
    calib_stds = []
    calib_errs = []

    X = np.array(X)
    y = np.array(y)
    items = np.array(items)

    for train_idx, test_idx in tscv.split(X):
        X_tr, X_te = X[train_idx], X[test_idx]
        y_tr, y_te = y[train_idx], y[test_idx]

        pipe = make_pipeline(StandardScaler(), RandomForestRegressor(n_estimators=200, random_state=42))
        pipe.fit(X_tr, y_tr)
        preds = pipe.predict(X_te)

        # compute per-sample tree stds if possible for calibration
        try:
            rf = None
            if hasattr(pipe, "named_steps"):
                rf = pipe.named_steps.get("randomforestregressor")
            if rf is None and hasattr(pipe, "steps"):
                for n, s in pipe.steps:
                    if n.lower().startswith("randomforest"):
                        rf = s
                        break
            if rf is not None and hasattr(rf, "estimators_"):
                import numpy as _np

                for xi in X_te:
                    tree_preds = []
                    for est in rf.estimators_:
                        try:
                            p = est.predict([xi])[0]
                            tree_preds.append(p)
                        except Exception:
                            continue
                    if tree_preds:
                        tree_std = float(_np.std(_np.array(tree_preds)))
                        # corresponding predicted value for this sample
                        # find index in X_te to get y_te idx
                        # instead of matching, iterate in zip below to collect per-sample
                        calib_stds.append(tree_std)
            # else: skip calibration for this fold
        except Exception:
            pass

        maes.append(float(mean_absolute_error(y_te, preds)))
        dir_accs.append(float(np.mean((np.sign(preds) == np.sign(y_te)).astype(float))))
        try:
            corr = float(np.corrcoef(preds, y_te)[0, 1])
        except Exception:
            corr = 0.0
        corrs.append(corr)

        # per-item errors for this fold
        for itm, yt, yp, xi in zip(items[test_idx], y_te, preds, X_te):
            per_item_errors.setdefault(itm, []).append(abs(yt - yp))
            # try to compute per-sample tree std and record error
            try:
                if rf is not None and hasattr(rf, "estimators_"):
                    tree_preds = []
                    for est in rf.estimators_:
                        try:
                            p = est.predict([xi])[0]
                            tree_preds.append(p)
                        except Exception:
                            continue
                    if tree_preds:
                        tree_std = float(np.std(np.array(tree_preds)))
                        calib_stds.append(tree_std)
                        calib_errs.append(abs(yt - yp))
            except Exception:
                pass

    # aggregate
    mae = float(np.mean(maes)) if maes else 0.0
    dir_acc = float(np.mean(dir_accs)) if dir_accs else 0.0
    mean_corr = float(np.mean(corrs)) if corrs else 0.0

    # compute per-item MAE
    per_item_mae = {itm: float(np.mean(errs)) for itm, errs in per_item_errors.items()}

    # Train final model on all data and persist
    final_pipe = make_pipeline(StandardScaler(), RandomForestRegressor(n_estimators=200, random_state=42))
    final_pipe.fit(X, y)
    MODEL_REG_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_pipe, MODEL_REG_PATH)

    # Fit a simple calibration mapping expected_error = beta * std
    # Fit a non-parametric isotonic regression mapping std -> expected abs error
    # Isotonic regression preserves monotonicity and can capture nonlinearity.
    try:
        calib_job = MODEL_REG_PATH.parent / "regressor_calibrator.joblib"
        if calib_stds and calib_errs:
            ss = np.array(calib_stds)
            ee = np.array(calib_errs)
            # sort by std to make x strictly increasing for isotonic fitter
            order = np.argsort(ss)
            ss_sorted = ss[order]
            ee_sorted = ee[order]
            from sklearn.isotonic import IsotonicRegression

            iso = IsotonicRegression(out_of_bounds="clip")
            try:
                iso.fit(ss_sorted, ee_sorted)
                joblib.dump(iso, calib_job)
            except Exception:
                # if isotonic fails for numerical reasons, skip calibration
                pass
        # also write a small JSON summary
        try:
            import json

            calib_summary = {"mae": mae, "n_calib_samples": len(calib_stds)}
            with open(MODEL_REG_PATH.parent / "regressor_calibration.json", "w", encoding="utf-8") as cf:
                json.dump(calib_summary, cf)
        except Exception:
            pass
    except Exception:
        pass

    # Append training summary to history log
    try:
        import json, datetime

        logp = MODEL_REG_PATH.parent / "training_history.log"
        summary = {
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "horizon_steps": horizon_steps,
            "mae": mae,
            "directional_accuracy": dir_acc,
            "corr": mean_corr,
            "n_samples": int(X.shape[0]),
        }
        with open(logp, "a", encoding="utf-8") as lf:
            lf.write(json.dumps(summary) + "\n")
        # write per-item MAE details to CSV for inspection
        try:
            import csv

            csvp = MODEL_REG_PATH.parent / "training_per_item_mae.csv"
            write_header = not csvp.exists()
            with open(csvp, "a", newline='', encoding='utf-8') as cf:
                w = csv.writer(cf)
                if write_header:
                    w.writerow(["timestamp", "item", "mae"])
                ts = summary["timestamp"]
                for itm, itm_mae in per_item_mae.items():
                    w.writerow([ts, itm, f"{itm_mae:.6f}"])
        except Exception:
            pass
    except Exception:
        pass

    report = f"Regressor trained. MAE={mae:.6f} abs, DirectionalAcc={dir_acc:.4f}, Corr={mean_corr:.4f}, Samples={int(X.shape[0])}"
    return report


def load_regressor():
    """Load the persisted regressor pipeline.

    Behavior:
    - If the user's AppData model exists, load and return it.
    - Otherwise, if a bundled default model exists under the package `data/`
      directory, copy it into AppData (so subsequent runs use the local copy)
      and load that. If the copy fails, attempt to load directly from the
      packaged path as a final fallback.
    - If no model is available, return None.
    """
    # Primary: user-local model in AppData
    if MODEL_REG_PATH.exists():
        try:
            return joblib.load(MODEL_REG_PATH)
        except Exception:
            # fall through to try packaged default
            pass

    # Try a packaged default model included with the application
    try:
        import shutil

        packaged_default = Path(__file__).resolve().parents[1] / "data" / "default_rf_regressor_1d.joblib"
        if packaged_default.exists():
            # ensure destination dir exists
            MODEL_REG_PATH.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(packaged_default, MODEL_REG_PATH)
                return joblib.load(MODEL_REG_PATH)
            except Exception:
                # last resort: try loading directly from packaged location
                try:
                    return joblib.load(packaged_default)
                except Exception:
                    return None
    except Exception:
        pass

    return None


def load_regressor_calibration():
    """Load calibration mapping persisted during training.

    Returns a callable-like object with a `predict([std])` method (IsotonicRegression)
    or None if missing.
    """
    try:
        calib_job = MODEL_REG_PATH.parent / "regressor_calibrator.joblib"
        if calib_job.exists():
            return joblib.load(calib_job)
        return None
    except Exception:
        return None


if __name__ == "__main__":
    print("Training regressor (1-day)...")
    r = train_regressor(1)
    if r is None:
        print("Not enough data to train.")
    else:
        print(r)
