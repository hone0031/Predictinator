Predictinator (minimal core)

This repository contains a simplified, clean reimplementation of the core
training and prediction logic from the reference `reference/` folder. The
implementation deliberately avoids GUI and icon handling and uses a small,
pure-Python linear regressor so no external dependencies are required.

Usage

- Train a model on synthetic data (fast smoke test):

    python run.py train_synthetic

- Train from a CSV file (format name,timestamp,chaos or name,chaos):

    python run.py train_csv data/my_prices.csv

- Run a demo prediction (requires a saved model):

    python run.py predict_demo

Files created

- `app/` : package with core modules
  - `features.py` : feature extraction
  - `model.py` : simple linear regressor with persistence
  - `trainer.py` : dataset builder and training helpers
  - `predictor.py` : prediction helpers
- `run.py` : CLI entrypoint

Notes

- The `reference/` directory is left intact and was only used for design
  reference. No code was copied from it; behavior and interfaces were
  reimplemented intentionally smaller and clearer.
