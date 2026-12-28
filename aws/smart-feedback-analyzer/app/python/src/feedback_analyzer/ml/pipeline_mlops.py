"""Topic 3 & 10: SageMaker Model Training, Registry Registration, and SDK v3 Retraining Pipeline.

Packages trained SKLearn artifacts (`model.tar.gz`), registers versioned model packages into the
OpenTofu-provisioned SageMaker Model Package Group (`SentimentModels`), evaluates SHAP & fairness
metrics (replacing deprecated SageMaker Clarify), and builds/upserts an automated retraining DAG
using the official **Amazon SageMaker Python SDK v3** (`ModelTrainer`, `ScriptProcessor`,
`ModelBuilder`, `TrainingStep`, `ProcessingStep`, `ModelStep`, `ConditionStep`, `Pipeline`).
"""

from __future__ import annotations

import io
import json
import os
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import boto3
import joblib
import pandas as pd
from sagemaker.core.processing import ScriptProcessor
from sagemaker.core.shapes import (
    ProcessingInput,
    ProcessingOutput,
    ProcessingS3Input,
    ProcessingS3Output,
)
from sagemaker.core.training.configs import (
    Compute,
    InputData,
    OutputDataConfig,
    SourceCode,
    StoppingCondition,
)
from sagemaker.core.workflow.conditions import ConditionGreaterThanOrEqualTo
from sagemaker.core.workflow.functions import JsonGet
from sagemaker.core.workflow.parameters import ParameterFloat, ParameterString
from sagemaker.core.workflow.pipeline_context import PipelineSession
from sagemaker.core.workflow.properties import PropertyFile
from sagemaker.mlops.workflow.condition_step import ConditionStep
from sagemaker.mlops.workflow.model_step import ModelStep
from sagemaker.mlops.workflow.pipeline import Pipeline
from sagemaker.mlops.workflow.steps import ProcessingStep, TrainingStep
from sagemaker.serve.model_builder import ModelBuilder
from sagemaker.train.model_trainer import ModelTrainer

from feedback_analyzer.config import LabConfig, repo_app_root
from feedback_analyzer.ml.fairness_shap import (
    compute_fairness_and_shap,
    publish_ml_metrics_to_cloudwatch,
)
from feedback_analyzer.ml.train_classifier import (
    export_portable_weights as export_classifier_weights,
)
from feedback_analyzer.ml.train_classifier import (
    prepare_features,
    train_sentiment_model,
)
from feedback_analyzer.ml.train_forecaster import (
    export_portable_weights as export_forecaster_weights,
)
from feedback_analyzer.ml.train_forecaster import (
    generate_synthetic_complaint_series,
    train_complaint_forecaster,
)

# AWS managed SKLearn 1.2-1 inference/training container registry account per region.
SKLEARN_IMAGE_ACCOUNTS = {
    "us-east-1": "683313688378",
    "us-east-2": "257758044811",
    "us-west-1": "746614075791",
    "us-west-2": "246618743249",
    "eu-west-1": "141502667606",
    "eu-central-1": "492215442770",
}


def sklearn_image_uri(region: str) -> str:
    account = SKLEARN_IMAGE_ACCOUNTS.get(region, "683313688378")
    return f"{account}.dkr.ecr.{region}.amazonaws.com/sagemaker-scikit-learn:1.2-1-cpu-py3"


def package_sourcedir_tarball(entry_script: Path, arcname: str = "inference.py") -> bytes:
    """Create the SAGEMAKER_SUBMIT_DIRECTORY sourcedir.tar.gz expected by sagemaker-containers."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(entry_script, arcname=arcname)
    return buf.getvalue()


def package_model_tarball(
    model_obj: Any,
    entry_script: Path,
    *,
    portable_weights: dict[str, Any] | None = None,
) -> bytes:
    """Create a SageMaker-compatible model.tar.gz containing model.joblib, optional portable
    weights.json (immune to NumPy/SKLearn cross-version pickle drift), and code/inference.py."""
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        model_file = tmp_path / "model.joblib"
        joblib.dump(model_obj, model_file)

        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            tar.add(model_file, arcname="model.joblib")
            if portable_weights is not None:
                weights_file = tmp_path / "weights.json"
                weights_file.write_text(json.dumps(portable_weights, indent=2), encoding="utf-8")
                tar.add(weights_file, arcname="weights.json")
            tar.add(entry_script, arcname="code/inference.py")
    return buf.getvalue()


def build_training_step(
    cfg: LabConfig,
    role_arn: str,
    pipeline_session: PipelineSession,
    input_data_param: ParameterString,
) -> TrainingStep:
    """Define Step 1 (`TrainSentimentClassifier`) using SageMaker SDK v3 `ModelTrainer`."""
    source_dir = repo_app_root() / "src" / "feedback_analyzer" / "ml"
    trainer = ModelTrainer(
        training_image=sklearn_image_uri(cfg.region),
        role=role_arn,
        sagemaker_session=pipeline_session,
        source_code=SourceCode(source_dir=str(source_dir), entry_script="train_classifier.py"),
        compute=Compute(
            instance_type=cfg.sagemaker_training_instance,
            instance_count=1,
            volume_size_in_gb=10,
        ),
        output_data_config=OutputDataConfig(
            s3_output_path=f"s3://{cfg.data_bucket}/models/pipeline-out/"
        ),
        stopping_condition=StoppingCondition(max_runtime_in_seconds=900),
    )
    return TrainingStep(
        name="TrainSentimentClassifier",
        step_args=trainer.train(
            input_data_config=[InputData(channel_name="train", data_source=input_data_param)]
        ),
    )


def build_evaluation_step(
    cfg: LabConfig,
    role_arn: str,
    pipeline_session: PipelineSession,
    train_step: TrainingStep,
    input_data_param: ParameterString,
    eval_report: PropertyFile,
) -> ProcessingStep:
    """Define Step 2 (`EvaluateAndCheckFairness`) computing F1 and channel fairness metrics."""
    processor = ScriptProcessor(
        image_uri=sklearn_image_uri(cfg.region),
        command=["python3"],
        role=role_arn,
        instance_count=1,
        instance_type=cfg.sagemaker_processing_instance,
        volume_size_in_gb=10,
        sagemaker_session=pipeline_session,
    )
    return ProcessingStep(
        name="EvaluateAndCheckFairness",
        step_args=processor.run(
            code=f"s3://{cfg.data_bucket}/training/code/evaluate.py",
            inputs=[
                ProcessingInput(
                    input_name="model",
                    s3_input=ProcessingS3Input(
                        s3_uri=train_step.properties.ModelArtifacts.S3ModelArtifacts,
                        local_path="/opt/ml/processing/model",
                        s3_data_type="S3Prefix",
                        s3_input_mode="File",
                    ),
                ),
                ProcessingInput(
                    input_name="data",
                    s3_input=ProcessingS3Input(
                        s3_uri=input_data_param,
                        local_path="/opt/ml/processing/data",
                        s3_data_type="S3Prefix",
                        s3_input_mode="File",
                    ),
                ),
            ],
            outputs=[
                ProcessingOutput(
                    output_name="evaluation",
                    s3_output=ProcessingS3Output(
                        s3_uri=f"s3://{cfg.data_bucket}/fairness/",
                        local_path="/opt/ml/processing/evaluation",
                        s3_upload_mode="EndOfJob",
                    ),
                )
            ],
        ),
        property_files=[eval_report],
    )


def build_register_model_step(
    cfg: LabConfig,
    role_arn: str,
    pipeline_session: PipelineSession,
    train_step: TrainingStep,
    approval_status_param: ParameterString,
) -> ModelStep:
    """Define the conditional Model Registry registration step via SDK v3 `ModelBuilder`."""
    model_builder = ModelBuilder(
        image_uri=sklearn_image_uri(cfg.region),
        s3_model_data_url=train_step.properties.ModelArtifacts.S3ModelArtifacts,
        role_arn=role_arn,
        instance_type=cfg.sagemaker_realtime_instance,
        sagemaker_session=pipeline_session,
    )
    return ModelStep(
        name="RegisterSentimentModel",
        step_args=model_builder.register(
            model_package_group_name=cfg.model_package_group,
            content_types=["application/json", "text/csv"],
            response_types=["application/json"],
            approval_status=approval_status_param,
        ),
    )


def build_quality_gate_step(
    eval_step: ProcessingStep,
    eval_report: PropertyFile,
    f1_threshold_param: ParameterFloat,
    register_step: ModelStep,
) -> ConditionStep:
    """Gate Model Registry registration on `evaluation.json -> f1 >= F1Threshold`."""
    f1_condition = ConditionGreaterThanOrEqualTo(
        left=JsonGet(step_name=eval_step.name, property_file=eval_report, json_path="f1"),
        right=f1_threshold_param,
    )
    return ConditionStep(
        name="CheckQualityAndFairnessGate",
        conditions=[f1_condition],
        if_steps=[register_step],
        else_steps=[],
    )


def build_retraining_pipeline(
    cfg: LabConfig,
    role_arn: str,
    *,
    f1_threshold: float = 0.75,
    pipeline_session: PipelineSession | None = None,
) -> Pipeline:
    """Assemble the complete SageMaker Python SDK v3 retraining `Pipeline`."""
    os.environ.setdefault("AWS_DEFAULT_REGION", cfg.region)
    session = pipeline_session or PipelineSession(
        boto_session=boto3.Session(region_name=cfg.region),
        default_bucket=cfg.data_bucket,
    )

    input_data_param = ParameterString(
        name="InputDataUri",
        default_value=f"s3://{cfg.data_bucket}/training/train.csv",
    )
    f1_threshold_param = ParameterFloat(name="F1Threshold", default_value=f1_threshold)
    approval_status_param = ParameterString(
        name="ApprovalStatus", default_value="PendingManualApproval"
    )
    eval_report = PropertyFile(
        name="EvaluationReport", output_name="evaluation", path="evaluation.json"
    )

    train_step = build_training_step(cfg, role_arn, session, input_data_param)
    eval_step = build_evaluation_step(
        cfg, role_arn, session, train_step, input_data_param, eval_report
    )
    register_step = build_register_model_step(
        cfg, role_arn, session, train_step, approval_status_param
    )
    gate_step = build_quality_gate_step(eval_step, eval_report, f1_threshold_param, register_step)

    return Pipeline(
        name=cfg.pipeline_name,
        parameters=[input_data_param, f1_threshold_param, approval_status_param],
        steps=[train_step, eval_step, gate_step],
        sagemaker_session=session,
    )


def build_retraining_pipeline_definition(
    cfg: LabConfig,
    role_arn: str,
    *,
    f1_threshold: float = 0.75,
    pipeline_session: PipelineSession | None = None,
) -> dict[str, Any]:
    """Compile the SageMaker SDK v3 `Pipeline` into its JSON definition dict."""
    pipeline = build_retraining_pipeline(
        cfg, role_arn, f1_threshold=f1_threshold, pipeline_session=pipeline_session
    )
    return json.loads(pipeline.definition())


def resolve_sagemaker_role_arn(cfg: LabConfig, iam_client: Any | None = None) -> str:
    iam = iam_client or boto3.client("iam", region_name=cfg.region)
    return iam.get_role(RoleName=cfg.sagemaker_role_name)["Role"]["Arn"]


def train_and_register_models(
    cfg: LabConfig,
    *,
    s3_client: Any | None = None,
    sagemaker_client: Any | None = None,
    cloudwatch_client: Any | None = None,
) -> dict[str, Any]:
    """Train both Sentiment Classifier & Complaint Forecaster, run SHAP/fairness evaluation,
    upload SageMaker-ready tarballs to `models/mme/` (compatible with both Serverless and Multi-Model
    Endpoints), and register the classifier in SageMaker Model Registry."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    sm = sagemaker_client or boto3.client("sagemaker", region_name=cfg.region)

    app_root = repo_app_root()
    train_csv = app_root / "data" / "train.csv"
    df = pd.read_csv(train_csv)

    # Upload training dataset to S3 for reproducibility / notebook access.
    s3.put_object(Bucket=cfg.data_bucket, Key="training/train.csv", Body=train_csv.read_bytes())

    # 1. Binary Sentiment Classifier + SHAP & Fairness Evaluation
    clf_model, clf_metrics, _, _ = train_sentiment_model(df)
    X_all, y_all = prepare_features(df)
    y_pred_all = clf_model.predict(X_all)
    fairness = compute_fairness_and_shap(
        clf_model, X_all, y_all.to_numpy(), y_pred_all, df["channel"]
    )

    clf_script = app_root / "src" / "feedback_analyzer" / "ml" / "train_classifier.py"
    clf_tar = package_model_tarball(
        clf_model,
        clf_script,
        portable_weights=export_classifier_weights(clf_model),
    )
    clf_s3_key = "models/mme/sentiment-classifier.tar.gz"
    s3.put_object(Bucket=cfg.data_bucket, Key=clf_s3_key, Body=clf_tar)

    # Upload sourcedir.tar.gz for sagemaker-scikit-learn:1.2-1's sagemaker-containers serving server.
    sourcedir_key = "models/source/sourcedir.tar.gz"
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key=sourcedir_key,
        Body=package_sourcedir_tarball(clf_script, arcname="inference.py"),
    )

    # 2. Complaint Volume Forecaster
    series = generate_synthetic_complaint_series()
    fc_model, fc_metrics, forecast_rows = train_complaint_forecaster(series)
    fc_tar = package_model_tarball(
        fc_model,
        app_root / "src" / "feedback_analyzer" / "ml" / "train_forecaster.py",
        portable_weights=export_forecaster_weights(fc_model),
    )
    fc_s3_key = "models/mme/complaint-forecaster.tar.gz"
    s3.put_object(Bucket=cfg.data_bucket, Key=fc_s3_key, Body=fc_tar)

    # Persist evaluation, fairness, and forecast artifacts to S3.
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key="models/evaluation.json",
        Body=json.dumps({"classifier": clf_metrics, "forecaster": fc_metrics}, indent=2).encode(),
    )
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key="fairness/shap_fairness_report.json",
        Body=json.dumps(fairness, indent=2).encode(),
    )
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key="forecasts/latest.json",
        Body=json.dumps({"metrics": fc_metrics, "forecast": forecast_rows}, indent=2).encode(),
    )

    # Register versioned model package in SageMaker Model Registry.
    model_url = f"s3://{cfg.data_bucket}/{clf_s3_key}"
    pkg = sm.create_model_package(
        ModelPackageGroupName=cfg.model_package_group,
        ModelPackageDescription=(
            f"Sentiment classifier F1={clf_metrics['f1']} DPD={fairness['demographic_parity_diff_dpd']}"
        ),
        ModelApprovalStatus="Approved" if fairness["bias_gate_passed"] else "PendingManualApproval",
        InferenceSpecification={
            "Containers": [{"Image": sklearn_image_uri(cfg.region), "ModelDataUrl": model_url}],
            "SupportedContentTypes": ["application/json", "text/csv"],
            "SupportedResponseMIMETypes": ["application/json"],
        },
    )

    publish_ml_metrics_to_cloudwatch(
        cfg,
        f1=clf_metrics["f1"],
        dpd=fairness["demographic_parity_diff_dpd"],
        cloudwatch_client=cloudwatch_client,
    )

    return {
        "model_package_arn": pkg["ModelPackageArn"],
        "classifier_metrics": clf_metrics,
        "forecaster_metrics": fc_metrics,
        "fairness": fairness,
        "classifier_artifact": model_url,
        "forecaster_artifact": f"s3://{cfg.data_bucket}/{fc_s3_key}",
    }


def upload_pipeline_inputs(cfg: LabConfig, s3_client: Any) -> None:
    """Upload `train.csv` and `evaluate.py` to S3 before upserting the SDK v3 pipeline."""
    app_root = repo_app_root()
    s3_client.put_object(
        Bucket=cfg.data_bucket,
        Key="training/train.csv",
        Body=(app_root / "data" / "train.csv").read_bytes(),
    )
    s3_client.put_object(
        Bucket=cfg.data_bucket,
        Key="training/code/evaluate.py",
        Body=(app_root / "scripts" / "evaluate_pipeline.py").read_bytes(),
    )


def upsert_retraining_pipeline(
    cfg: LabConfig,
    *,
    iam_client: Any | None = None,
    s3_client: Any | None = None,
    pipeline_session: PipelineSession | None = None,
) -> dict[str, Any]:
    """Upload pipeline inputs and upsert the SageMaker SDK v3 retraining pipeline."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    role_arn = resolve_sagemaker_role_arn(cfg, iam_client=iam_client)

    if cfg.data_bucket:
        upload_pipeline_inputs(cfg, s3)

    pipeline = build_retraining_pipeline(cfg, role_arn, pipeline_session=pipeline_session)
    resp = pipeline.upsert(
        role_arn=role_arn,
        description="SDK v3 retraining pipeline: Train -> Evaluate/Fairness -> Condition -> RegisterModel.",
    )

    return {
        "pipeline_name": cfg.pipeline_name,
        "pipeline_arn": resp["PipelineArn"],
        "sdk": "sagemaker-v3",
        "training_instance": cfg.sagemaker_training_instance,
        "processing_instance": cfg.sagemaker_processing_instance,
    }
