"""Simple CLI runner for the simplified Predictinator core.

Commands:
- train_synthetic : trains a model on synthetic data and saves it
- train_csv <path> : trains model from CSV file
- predict_demo : run a small demo prediction using saved model
"""
import sys
from app import trainer, predictor


def main(argv=None):
    argv = argv or sys.argv[1:]
    if not argv:
        print("Usage: run.py train_synthetic | train_csv <path> | predict_demo")
        return 0
    cmd = argv[0]
    if cmd == "train_synthetic":
        print(trainer.train_on_synthetic())
    elif cmd == "train_csv":
        if len(argv) < 2:
            print("train_csv requires a path to CSV file")
            return 1
        print(trainer.train_from_csv(argv[1]))
    elif cmd == "predict_demo":
        # make a small example series
        import time
        now = int(time.time())
        series = [(now + i, 1.0 + 0.01 * i) for i in range(10)]
        p = predictor.predict_from_series(series)
        print("Predicted fractional change:", p)
    else:
        print("Unknown command", cmd)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
