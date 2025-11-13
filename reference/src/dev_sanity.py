"""Small developer script to initialize DB, insert synthetic history, and train model.

Run this to validate DB persistence and model training pipeline.
"""
import time
from random import gauss

from src import db, model


def make_synthetic_series(n=60, start=100.0, drift=0.05):
    vals = []
    v = start
    for i in range(n):
        # small upward drift plus noise
        v = v * (1.0 + drift / 100.0) + gauss(0, 0.5)
        vals.append(max(0.01, v))
    return vals


def main():
    print("Initializing DB...")
    db.init_db()

    name = "SyntheticItem"
    typ = "Currency"

    series = make_synthetic_series(80, start=10.0, drift=0.2)
    base_ts = int(time.time()) - len(series) * 3600
    print(f"Inserting {len(series)} synthetic points for {name}...")
    for i, v in enumerate(series):
        ts = base_ts + i * 3600
        db.insert_price_point(name, float(v), ts, typ)

    print("Training model (may take a few seconds)...")
    report = model.train_and_persist(horizon_steps=3)
    if report is None:
        print("Not enough data to train the model.")
    else:
        print("Training report:\n")
        print(report)


if __name__ == "__main__":
    main()
