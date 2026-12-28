"""Topic 3: Binary Sentiment Classifier (SageMaker SKLearn 1.2-1 + local entrypoint).

Trains a StandardScaler + LogisticRegression pipeline, evaluates Precision, Recall, F1, and
ROC-AUC, writes `evaluation.json` + baseline stats, and implements `model_fn`/`predict_fn` so
SageMaker Serverless and Multi-Model Endpoints can serve predictions directly.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

FEATURE_COLS = [
    "feedback_length",
    "contains_positive_words",
    "contains_negative_words",
    "channel_web",
    "channel_email",
    "comprehend_negative_score",
]


def prepare_features(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    work = df.copy()
    if "comprehend_negative_score" not in work:
        work["comprehend_negative_score"] = np.where(
            work["contains_negative_words"] == 1, 0.85, 0.1
        )
    X = work[FEATURE_COLS].astype(float)
    y = work["label"].astype(int)
    return X, y


def train_sentiment_model(
    df: pd.DataFrame,
    *,
    random_state: int = 42,
) -> tuple[Pipeline, dict[str, Any], pd.DataFrame, np.ndarray]:
    X, y = prepare_features(df)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.25, random_state=random_state, stratify=y
    )

    pipe = Pipeline(
        [
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(max_iter=500, random_state=random_state)),
        ]
    )
    pipe.fit(X_train, y_train)

    y_pred = pipe.predict(X_test)
    y_prob = pipe.predict_proba(X_test)[:, 1]
    metrics: dict[str, Any] = {
        "precision": round(float(precision_score(y_test, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_test, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_test, y_pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y_test, y_prob)), 4),
        "train_rows": int(len(X_train)),
        "test_rows": int(len(X_test)),
        "feature_baseline": {
            col: {
                "mean": round(float(X_train[col].mean()), 6),
                "std": round(float(X_train[col].std(ddof=0) or 1.0), 6),
                "values": [round(float(v), 4) for v in X_train[col].tolist()],
            }
            for col in FEATURE_COLS
        },
        "prediction_baseline_probs": [round(float(p), 4) for p in y_prob.tolist()],
    }
    return pipe, metrics, X_test, y_pred


# --- SageMaker SKLearn Inference Hooks (portable JSON weights + joblib fallback) ---
def export_portable_weights(pipe: Pipeline) -> dict[str, Any]:
    scaler = pipe.named_steps["scaler"]
    clf = pipe.named_steps["clf"]
    return {
        "kind": "sentiment_logreg",
        "features": FEATURE_COLS,
        "mean": [float(v) for v in scaler.mean_],
        "scale": [float(v) for v in scaler.scale_],
        "coef": [float(v) for v in clf.coef_[0]],
        "intercept": float(clf.intercept_[0]),
    }


def model_fn(model_dir: str) -> Any:
    weights_path = os.path.join(model_dir, "weights.json")
    if os.path.exists(weights_path):
        with open(weights_path, encoding="utf-8") as f:
            return json.load(f)
    return joblib.load(os.path.join(model_dir, "model.joblib"))


def input_fn(request_body: str, request_content_type: str = "application/json") -> Any:
    if request_content_type == "text/csv":
        return pd.read_csv(io.StringIO(request_body), names=FEATURE_COLS)
    payload = json.loads(request_body)
    rows = payload["instances"] if isinstance(payload, dict) and "instances" in payload else payload
    if isinstance(rows, dict):
        rows = [rows]
    return pd.DataFrame(rows).astype(float)


def predict_fn(input_data: pd.DataFrame, model: Any) -> dict[str, Any]:
    if isinstance(model, dict) and model.get("kind") == "sentiment_logreg":
        x = input_data[FEATURE_COLS].to_numpy(dtype=float)
        mean = np.asarray(model["mean"], dtype=float)
        scale = np.where(np.asarray(model["scale"], dtype=float) == 0.0, 1.0, model["scale"])
        coef = np.asarray(model["coef"], dtype=float)
        logits = ((x - mean) / scale) @ coef + float(model["intercept"])
        probs = (1.0 / (1.0 + np.exp(-np.clip(logits, -50.0, 50.0)))).tolist()
        preds = [1 if p >= 0.5 else 0 for p in probs]
        return {
            "predictions": preds,
            "probabilities": [round(float(pr), 4) for pr in probs],
        }
    if isinstance(model, dict) and model.get("kind") == "complaint_ridge":
        feats = model["features"]
        x = input_data[feats].to_numpy(dtype=float)
        coef = np.asarray(model["coef"], dtype=float)
        preds = np.clip(x @ coef + float(model["intercept"]), 0, None).tolist()
        return {"predicted_complaints": [round(float(p), 2) for p in preds]}
    preds = model.predict(input_data[FEATURE_COLS]).tolist()
    probs = model.predict_proba(input_data[FEATURE_COLS])[:, 1].tolist()
    return {
        "predictions": [int(p) for p in preds],
        "probabilities": [round(float(pr), 4) for pr in probs],
    }


def output_fn(prediction: dict[str, Any], accept: str = "application/json") -> tuple[str, str]:
    return json.dumps(prediction), "application/json"


def main() -> None:
    train_dir = Path(os.environ.get("SM_CHANNEL_TRAIN", "/opt/ml/input/data/train"))
    model_dir = Path(os.environ.get("SM_MODEL_DIR", "/opt/ml/model"))
    output_dir = Path(os.environ.get("SM_OUTPUT_DATA_DIR", "/opt/ml/output/data"))
    model_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(train_dir / "train.csv")
    pipe, metrics, _, _ = train_sentiment_model(df)
    joblib.dump(pipe, model_dir / "model.joblib")
    (model_dir / "weights.json").write_text(
        json.dumps(export_portable_weights(pipe), indent=2), encoding="utf-8"
    )
    (output_dir / "evaluation.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"Validation metrics: {json.dumps(metrics)}")


if __name__ == "__main__":
    main()
