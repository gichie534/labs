"""SageMaker Pipeline Processing step (Topic 10): evaluate model F1 and channel fairness.

Runs inside `sagemaker-scikit-learn:1.2-1-cpu-py3` (Python 3.9, numpy/pandas/scikit-learn/joblib).
Extracts `model.tar.gz`, computes Precision/Recall/F1 and group fairness metrics (CI, DPD, DI
across `channel`), and writes `/opt/ml/processing/evaluation/evaluation.json` for the ConditionStep.
"""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score

FEATURE_COLS = [
    "feedback_length",
    "contains_positive_words",
    "contains_negative_words",
    "channel_web",
    "channel_email",
    "comprehend_negative_score",
]


def load_trained_model(model_dir: Path):
    tar_path = model_dir / "model.tar.gz"
    if tar_path.exists():
        with tarfile.open(tar_path, "r:gz") as tar:
            tar.extractall(path=model_dir)
    return joblib.load(model_dir / "model.joblib")


def compute_channel_fairness(y_pred: np.ndarray, channels: pd.Series) -> dict:
    facets = channels.astype(str).str.lower().to_numpy()
    web_mask = facets == "web"
    email_mask = facets == "email"
    n_web, n_email = int(web_mask.sum()), int(email_mask.sum())
    ci = (n_web - n_email) / max(n_web + n_email, 1)
    web_rate = float(np.mean(y_pred[web_mask])) if n_web else 0.0
    email_rate = float(np.mean(y_pred[email_mask])) if n_email else 0.0
    dpd = web_rate - email_rate
    di = (email_rate / web_rate) if web_rate > 0 else 1.0
    return {
        "class_imbalance_ci": round(ci, 4),
        "demographic_parity_diff_dpd": round(dpd, 4),
        "disparate_impact_di": round(di, 4),
    }


def main() -> None:
    model_dir = Path("/opt/ml/processing/model")
    data_dir = Path("/opt/ml/processing/data")
    out_dir = Path("/opt/ml/processing/evaluation")
    out_dir.mkdir(parents=True, exist_ok=True)

    model = load_trained_model(model_dir)
    csv_files = sorted(data_dir.glob("*.csv"))
    df = pd.read_csv(csv_files[0])
    if "comprehend_negative_score" not in df:
        df["comprehend_negative_score"] = np.where(df["contains_negative_words"] == 1, 0.85, 0.1)

    X = df[FEATURE_COLS].astype(float)
    y_true = df["label"].astype(int).to_numpy()
    y_pred = model.predict(X)

    report = {
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        **compute_channel_fairness(y_pred, df.get("channel", pd.Series(["web"] * len(df)))),
    }
    (out_dir / "evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Evaluation report:", json.dumps(report))


if __name__ == "__main__":
    main()
