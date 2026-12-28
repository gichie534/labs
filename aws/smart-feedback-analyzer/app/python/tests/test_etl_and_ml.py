"""Cost-free unit tests for Topics 2, 3, 4, and 10 (ETL, Feature Store, ML, SHAP fairness, drift, pipeline)."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tarfile
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

from feedback_analyzer.config import LabConfig, repo_app_root
from feedback_analyzer.ml.endpoint_and_drift import compute_psi, evaluate_drift
from feedback_analyzer.ml.fairness_shap import compute_fairness_and_shap
from feedback_analyzer.ml.pipeline_mlops import (
    build_retraining_pipeline_definition,
    package_model_tarball,
)
from feedback_analyzer.ml.train_classifier import (
    input_fn,
    output_fn,
    predict_fn,
    prepare_features,
    train_sentiment_model,
)
from feedback_analyzer.ml.train_forecaster import (
    generate_synthetic_complaint_series,
    train_complaint_forecaster,
)


def _load_glue_etl_module():
    script_path = repo_app_root() / "scripts" / "glue_clean_etl.py"
    spec = importlib.util.spec_from_file_location("glue_clean_etl", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["glue_clean_etl"] = mod
    spec.loader.exec_module(mod)
    return mod, script_path


def test_glue_etl_cleans_median_imputes_flags_outliers_and_ingests_feature_store():
    mod, script_path = _load_glue_etl_module()
    assert "from datetime import UTC" not in script_path.read_text(encoding="utf-8")

    cfg = mod.parse_job_config(
        ["--DATA_BUCKET", "my-bucket", "--FEATURE_GROUP_NAME", "smart-feedback-features"]
    )
    assert cfg == mod.JobConfig(
        bucket="my-bucket",
        input_prefix="processed/",
        output_prefix="curated/",
        feature_group_name="smart-feedback-features",
    )

    records = [
        {
            "feedback_id": "1",
            "feedback": "Great fast service!",
            "channel": None,
            "sentiment": "POSITIVE",
            "negative_score": 0.05,
        },
        {
            "feedback_id": "2",
            "feedback": "Slow shipping delay.",
            "channel": "email",
            "sentiment": "NEGATIVE",
            "negative_score": None,
        },
        {
            "feedback_id": "3",
            "feedback": "Good quality overall.",
            "channel": "web",
            "sentiment": "POSITIVE",
            "negative_score": 0.1,
        },
        {
            "feedback_id": "4",
            "feedback": "Bad confusing UI.",
            "channel": "web",
            "sentiment": "NEGATIVE",
            "negative_score": 0.9,
        },
        {
            "feedback_id": "5",
            "feedback": "x" * 400,
            "channel": "web",
            "sentiment": "NEGATIVE",
            "negative_score": 0.8,
        },
        {"feedback_id": "6", "feedback": "   ", "channel": "web"},  # dropped empty
    ]
    rows = mod.clean_and_engineer(records)
    assert len(rows) == 5
    # Batch median of [0.05, 0.1, 0.8, 0.9] is 0.45.
    row_2 = next(r for r in rows if r["feedback_id"] == "2")
    assert row_2["comprehend_negative_score"] == 0.45
    assert min(r["feedback_length_norm"] for r in rows) == 0.0
    assert max(r["feedback_length_norm"] for r in rows) == 1.0
    row_5 = next(r for r in rows if r["feedback_id"] == "5")
    assert row_5["is_outlier"] == 1

    csv_text = mod.serialize_rows_to_csv(rows)
    assert "feedback_id,event_time,feedback_length" in csv_text

    fs_client = MagicMock()
    ingested = mod.ingest_rows_to_feature_store(fs_client, "smart-feedback-features", rows)
    assert ingested == 5
    assert fs_client.put_record.call_count == 5
    sent_names = {
        item["FeatureName"] for item in fs_client.put_record.call_args_list[0].kwargs["Record"]
    }
    assert {"feedback_id", "event_time", "feedback_length_norm", "label"}.issubset(sent_names)


def test_sentiment_classifier_metrics_inference_and_shap_fairness():
    df = pd.read_csv(repo_app_root() / "data" / "train.csv")
    model, metrics, _, _ = train_sentiment_model(df)

    assert metrics["f1"] >= 0.85
    assert metrics["precision"] >= 0.85
    assert metrics["recall"] >= 0.85

    # Verify SageMaker inference hooks round-trip.
    req = json.dumps(
        {
            "instances": [
                {
                    "feedback_length": 45,
                    "contains_positive_words": 1,
                    "contains_negative_words": 0,
                    "channel_web": 1,
                    "channel_email": 0,
                    "comprehend_negative_score": 0.05,
                }
            ]
        }
    )
    parsed_df = input_fn(req)
    pred = predict_fn(parsed_df, model)
    body, ctype = output_fn(pred)
    assert ctype == "application/json"
    assert json.loads(body)["predictions"] == [1]

    # Verify SHAP + fairness (modern Clarify replacement).
    X_all, y_all = prepare_features(df)
    fairness = compute_fairness_and_shap(
        model, X_all, y_all.to_numpy(), model.predict(X_all), df["channel"]
    )
    assert "shap_mean_abs_importance" in fairness
    assert len(fairness["shap_mean_abs_importance"]) == 6
    assert "demographic_parity_diff_dpd" in fairness
    assert "disparate_impact_di" in fairness


def test_complaint_forecaster_and_model_tarball():
    series = generate_synthetic_complaint_series(days=45)
    model, metrics, forecast = train_complaint_forecaster(series, horizon_days=7)
    assert len(forecast) == 7
    assert metrics["mae"] < 10.0

    tar_bytes = package_model_tarball(
        model, repo_app_root() / "src" / "feedback_analyzer" / "ml" / "train_forecaster.py"
    )
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tar:
        members = set(tar.getnames())
    assert "model.joblib" in members
    assert "code/inference.py" in members


def test_drift_psi_and_sagemaker_pipeline_definition(monkeypatch):
    from unittest.mock import patch

    from sagemaker.core.workflow.pipeline_context import PipelineSession

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    stable = evaluate_drift([0.1, 0.2, 0.8, 0.9, 0.85, 0.15], [0.12, 0.18, 0.82, 0.88, 0.83, 0.14])
    assert stable["drift_severity"] == "NONE"

    shifted_psi = compute_psi(
        [0.05, 0.1, 0.15, 0.2, 0.25, 0.3], [0.91, 0.93, 0.95, 0.96, 0.97, 0.99]
    )
    assert shifted_psi > 0.25

    cfg = LabConfig(
        region="us-east-1",
        data_bucket="demo-bucket",
        lab_prefix="smart-feedback",
        bedrock_model_id="us.amazon.nova-lite-v1:0",
        bedrock_embed_model_id="amazon.titan-embed-text-v2:0",
        sagemaker_endpoint_mode="serverless",
        sagemaker_training_instance="ml.g5.2xlarge",
        sagemaker_realtime_instance="ml.c5.large",
        enable_guardduty=False,
        enable_aws_config=False,
    )
    role_arn = "arn:aws:iam::123456789012:role/sm-exec"
    boto_sess = MagicMock()
    boto_sess.region_name = "us-east-1"
    sm_mock = MagicMock()
    boto_sess.client.side_effect = lambda name, **kw: (
        sm_mock if name == "sagemaker" else MagicMock()
    )
    ps = PipelineSession(
        boto_session=boto_sess, sagemaker_client=sm_mock, default_bucket="demo-bucket"
    )
    ps._region_name = "us-east-1"

    with patch("sagemaker.train.defaults.resolve_and_validate_role", return_value=role_arn):
        pipe_def = build_retraining_pipeline_definition(cfg, role_arn, pipeline_session=ps)

    step_names = [s["Name"] for s in pipe_def["Steps"]]
    assert step_names == [
        "TrainSentimentClassifier",
        "EvaluateAndCheckFairness",
        "CheckQualityAndFairnessGate",
    ]
    assert Path(repo_app_root() / "scripts" / "build_lambdas.py").exists()
