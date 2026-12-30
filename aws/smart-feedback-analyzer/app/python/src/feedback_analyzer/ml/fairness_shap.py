"""Topic 10: Open-source SHAP explainability & group fairness metrics (replaces SageMaker Clarify).

AWS placed SageMaker Clarify into maintenance mode and closed it to new customers on July 30, 2026.
This module implements AWS's recommended replacement:
  - Open-source `shap` LinearExplainer feature attributions on the trained sklearn pipeline,
  - Pre-training Class Imbalance (CI) and post-training Demographic Parity Difference (DPD) &
    Disparate Impact (DI) across sensitive/operational facets (e.g. `channel`: web vs email),
  - Direct CloudWatch custom metric publication (`SmartFeedback/ML`).
"""

from __future__ import annotations

from typing import Any

import boto3
import numpy as np
import pandas as pd
import shap
from sklearn.pipeline import Pipeline

from feedback_analyzer.config import LabConfig
from feedback_analyzer.ml.train_classifier import FEATURE_COLS


def compute_fairness_and_shap(
    model: Pipeline,
    X: pd.DataFrame,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    facet_values: pd.Series,
    *,
    advantaged_group: str = "web",
    disadvantaged_group: str = "email",
) -> dict[str, Any]:
    """Compute Class Imbalance (CI), Demographic Parity Difference (DPD), Disparate Impact (DI),
    and mean |SHAP| feature importance."""
    facets = facet_values.astype(str).str.lower().to_numpy()
    adv_mask = facets == advantaged_group
    dis_mask = facets == disadvantaged_group

    n_adv = int(adv_mask.sum())
    n_dis = int(dis_mask.sum())
    ci = (n_adv - n_dis) / max(n_adv + n_dis, 1)

    adv_pos_rate = float(np.mean(y_pred[adv_mask])) if n_adv > 0 else 0.0
    dis_pos_rate = float(np.mean(y_pred[dis_mask])) if n_dis > 0 else 0.0
    dpd = adv_pos_rate - dis_pos_rate
    di = (dis_pos_rate / adv_pos_rate) if adv_pos_rate > 0 else 1.0

    # SHAP LinearExplainer on the scaled feature space of the LogisticRegression step.
    scaler = model.named_steps["scaler"]
    clf = model.named_steps["clf"]
    X_scaled = scaler.transform(X[FEATURE_COLS])
    explainer = shap.LinearExplainer(clf, X_scaled)
    shap_values = np.asarray(explainer.shap_values(X_scaled))
    mean_abs_shap = np.mean(np.abs(shap_values), axis=0)

    feature_importance = {
        col: round(float(val), 6)
        for col, val in sorted(
            zip(FEATURE_COLS, mean_abs_shap, strict=True), key=lambda kv: kv[1], reverse=True
        )
    }

    return {
        "facet": "channel",
        "advantaged_group": advantaged_group,
        "disadvantaged_group": disadvantaged_group,
        "group_counts": {advantaged_group: n_adv, disadvantaged_group: n_dis},
        "class_imbalance_ci": round(float(ci), 4),
        "demographic_parity_diff_dpd": round(float(dpd), 4),
        "disparate_impact_di": round(float(di), 4),
        "positive_rate_by_group": {
            advantaged_group: round(adv_pos_rate, 4),
            disadvantaged_group: round(dis_pos_rate, 4),
        },
        "shap_mean_abs_importance": feature_importance,
        "bias_gate_passed": abs(dpd) <= 0.25,
    }


def publish_ml_metrics_to_cloudwatch(
    cfg: LabConfig,
    *,
    f1: float | None = None,
    dpd: float | None = None,
    psi: float | None = None,
    cloudwatch_client: Any | None = None,
) -> list[dict[str, Any]]:
    """Publish validation F1, fairness DPD, and drift PSI to CloudWatch (`SmartFeedback/ML`)."""
    metric_data: list[dict[str, Any]] = []
    dims = [{"Name": "Pipeline", "Value": cfg.lab_prefix}]

    if f1 is not None:
        metric_data.append(
            {"MetricName": "ValidationF1", "Dimensions": dims, "Value": float(f1), "Unit": "None"}
        )
    if dpd is not None:
        metric_data.append(
            {
                "MetricName": "DemographicParityDiff",
                "Dimensions": dims,
                "Value": abs(float(dpd)),
                "Unit": "None",
            }
        )
    if psi is not None:
        metric_data.append(
            {
                "MetricName": "PredictionDriftPSI",
                "Dimensions": dims,
                "Value": float(psi),
                "Unit": "None",
            }
        )

    if metric_data:
        cw = cloudwatch_client or boto3.client("cloudwatch", region_name=cfg.region)
        cw.put_metric_data(Namespace="SmartFeedback/ML", MetricData=metric_data)
    return metric_data
