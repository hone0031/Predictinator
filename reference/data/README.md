This folder is used to hold packaged assets that should be distributed with the
application. The most important file is the `default_rf_regressor_1d.joblib`
model artifact which is used as a fallback when the application is first run.

Packaging instructions
- Run `python scripts/generate_default_model.py` to generate the default model
  before creating an installer or a distribution archive. This creates
  `data/default_rf_regressor_1d.joblib`.
- When the application starts it will copy this bundled model into the user's
  AppData folder (`%LOCALAPPDATA%\Predictinator\rf_regressor_1d.joblib`) if a
  local model isn't already present. This avoids forcing users to train on
  first-run.

Note: The default model is intentionally small and trained on synthetic data
so it provides a sensible but non-expert starting point. For best results,
encourage users to run the "Train Model" action once they have enough local
historical data.
 
PyInstaller packaging note
-------------------------
If you use PyInstaller to create a Windows one-folder build, include the
`data/default_rf_regressor_1d.joblib` file. A helper PowerShell script is
provided at `scripts/package.ps1` which runs the generator and then calls
PyInstaller with the `--add-data` option so the data file is included in the
bundle. The script creates a one-folder build with the executable named
`Predictinator.exe` in `dist\Predictinator`.
