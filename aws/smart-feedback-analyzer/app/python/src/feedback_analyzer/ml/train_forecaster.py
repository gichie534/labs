"""Topic 3: Complaint Volume Time-Series Forecaster (modern replacement for Amazon Forecast).

Builds lag & rolling-window features over daily complaint counts, trains a Ridge regressor, logs
MAE / RMSE / MAPE, and projects 7-day future complaint volume with spike detection.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error

FORECAST_FEATURES = ["day_of_week", "lag_1", "lag_2", "lag_3", "rolling_3_mean"]


def generate_synthetic_complaint_series(days: int = 45, seed: int = 42) -> pd.DataFrame:
    """Create a realistic daily complaint series with weekday seasonality and gradual trend."""
    rng = np.random.default_rng(seed)
    start = date(2026, 11, 1)
    rows: list[dict[str, Any]] = []
    for i in range(days):
        d = start + timedelta(days=i)
        weekday_bump = 6 if d.weekday() < 5 else -3
        trend = 0.25 * i
        count = max(1, int(round(18 + weekday_bump + trend + rng.normal(0, 2.2))))
        rows.append({"event_date": d.isoformat(), "complaints": count})
    return pd.DataFrame(rows)


def build_lag_features(series_df: pd.DataFrame) -> pd.DataFrame:
    df = series_df.sort_values("event_date").reset_index(drop=True).copy()
    dates = pd.to_datetime(df["event_date"])
    df["day_of_week"] = dates.dt.day_of_week
    df["lag_1"] = df["complaints"].shift(1)
    df["lag_2"] = df["complaints"].shift(2)
    df["lag_3"] = df["complaints"].shift(3)
    df["rolling_3_mean"] = df["complaints"].shift(1).rolling(3).mean()
    return df.dropna().reset_index(drop=True)


def train_complaint_forecaster(
    series_df: pd.DataFrame,
    *,
    horizon_days: int = 7,
) -> tuple[Ridge, dict[str, Any], list[dict[str, Any]]]:
    feat_df = build_lag_features(series_df)
    split = max(1, int(len(feat_df) * 0.8))
    train_df, test_df = feat_df.iloc[:split], feat_df.iloc[split:]

    model = Ridge(alpha=1.0)
    model.fit(train_df[FORECAST_FEATURES], train_df["complaints"])

    preds = np.clip(model.predict(test_df[FORECAST_FEATURES]), 0, None)
    actuals = test_df["complaints"].to_numpy(dtype=float)
    mae = float(mean_absolute_error(actuals, preds))
    rmse = float(np.sqrt(mean_squared_error(actuals, preds)))
    mape = float(np.mean(np.abs((actuals - preds) / np.maximum(actuals, 1.0))) * 100.0)

    # Recursive multi-step forecast for the next `horizon_days`.
    history = series_df.sort_values("event_date")["complaints"].astype(float).tolist()
    last_date = date.fromisoformat(str(series_df.sort_values("event_date")["event_date"].iloc[-1]))
    mean_hist = float(np.mean(history))
    std_hist = float(np.std(history) or 1.0)

    forecast_rows: list[dict[str, Any]] = []
    for step in range(1, horizon_days + 1):
        next_date = last_date + timedelta(days=step)
        x_next = pd.DataFrame(
            [
                {
                    "day_of_week": next_date.weekday(),
                    "lag_1": history[-1],
                    "lag_2": history[-2],
                    "lag_3": history[-3],
                    "rolling_3_mean": float(np.mean(history[-3:])),
                }
            ]
        )
        pred_val = max(0.0, float(model.predict(x_next)[0]))
        history.append(pred_val)
        forecast_rows.append(
            {
                "date": next_date.isoformat(),
                "predicted_complaints": round(pred_val, 2),
                "spike_alert": pred_val > mean_hist + 1.5 * std_hist,
            }
        )

    metrics = {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mape_pct": round(mape, 2),
        "train_days": int(len(train_df)),
        "test_days": int(len(test_df)),
    }
    return model, metrics, forecast_rows


def export_portable_weights(model: Ridge) -> dict[str, Any]:
    return {
        "kind": "complaint_ridge",
        "features": FORECAST_FEATURES,
        "coef": [float(v) for v in model.coef_],
        "intercept": float(model.intercept_),
    }


def model_fn(model_dir: str) -> Any:
    weights_path = os.path.join(model_dir, "weights.json")
    if os.path.exists(weights_path):
        with open(weights_path, encoding="utf-8") as f:
            return json.load(f)
    return joblib.load(os.path.join(model_dir, "model.joblib"))


def input_fn(request_body: str, request_content_type: str = "application/json") -> pd.DataFrame:
    payload = json.loads(request_body)
    rows = payload["instances"] if isinstance(payload, dict) and "instances" in payload else payload
    if isinstance(rows, dict):
        rows = [rows]
    return pd.DataFrame(rows, columns=FORECAST_FEATURES).astype(float)


def predict_fn(input_data: pd.DataFrame, model: Any) -> dict[str, Any]:
    if isinstance(model, dict) and model.get("kind") == "complaint_ridge":
        x = input_data[FORECAST_FEATURES].to_numpy(dtype=float)
        coef = np.asarray(model["coef"], dtype=float)
        preds = np.clip(x @ coef + float(model["intercept"]), 0, None).tolist()
        return {"predicted_complaints": [round(float(p), 2) for p in preds]}
    preds = np.clip(model.predict(input_data), 0, None).tolist()
    return {"predicted_complaints": [round(float(p), 2) for p in preds]}


def output_fn(prediction: dict[str, Any], accept: str = "application/json") -> tuple[str, str]:
    return json.dumps(prediction), "application/json"


def main() -> None:
    model_dir = Path(os.environ.get("SM_MODEL_DIR", "/opt/ml/model"))
    output_dir = Path(os.environ.get("SM_OUTPUT_DATA_DIR", "/opt/ml/output/data"))
    model_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    series = generate_synthetic_complaint_series()
    model, metrics, forecast = train_complaint_forecaster(series)
    joblib.dump(model, model_dir / "model.joblib")
    (output_dir / "forecast.json").write_text(
        json.dumps({"metrics": metrics, "forecast": forecast}, indent=2), encoding="utf-8"
    )
    print(f"Forecaster metrics: {json.dumps(metrics)}")


if __name__ == "__main__":
    main()
