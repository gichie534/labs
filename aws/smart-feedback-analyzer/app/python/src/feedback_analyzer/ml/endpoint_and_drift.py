"""Topic 4: SageMaker Endpoint Deployment (Serverless & Multi-Model), Prediction Logging & Drift.

Replaces deprecated SageMaker Model Monitor / Debugger (closed to new AWS customers July 30, 2026)
with explicit PSI (Population Stability Index) & Kolmogorov-Smirnov drift calculations over S3
prediction logs published directly to CloudWatch (`SmartFeedback/ML`).
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import boto3
import numpy as np
from scipy.stats import ks_2samp

from feedback_analyzer.config import LabConfig
from feedback_analyzer.ml.fairness_shap import publish_ml_metrics_to_cloudwatch
from feedback_analyzer.ml.pipeline_mlops import resolve_sagemaker_role_arn, sklearn_image_uri


def compute_psi(expected: list[float], actual: list[float], bins: int = 5) -> float:
    """Compute Population Stability Index (PSI) between baseline and live distributions.

    Rule of thumb: PSI < 0.10 = negligible drift, 0.10-0.25 = moderate, > 0.25 = significant drift.
    """
    exp_arr = np.asarray(expected, dtype=float)
    act_arr = np.asarray(actual, dtype=float)
    if len(exp_arr) == 0 or len(act_arr) == 0:
        return 0.0

    eff_bins = min(bins, max(2, len(exp_arr) // 3))
    quantiles = np.linspace(0, 100, eff_bins + 1)
    edges = np.unique(np.percentile(exp_arr, quantiles))
    if len(edges) < 2:
        return 0.0
    edges[0] = -np.inf
    edges[-1] = np.inf

    exp_counts, _ = np.histogram(exp_arr, bins=edges)
    act_counts, _ = np.histogram(act_arr, bins=edges)

    eps = 1e-3
    exp_pct = np.clip(exp_counts / max(len(exp_arr), 1), eps, None)
    act_pct = np.clip(act_counts / max(len(act_arr), 1), eps, None)
    psi = float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))
    return round(max(psi, 0.0), 4)


def evaluate_drift(
    baseline_probs: list[float],
    live_probs: list[float],
) -> dict[str, Any]:
    """Run PSI and two-sample Kolmogorov-Smirnov test comparing live predictions to baseline."""
    psi = compute_psi(baseline_probs, live_probs)
    ks_stat, p_val = (0.0, 1.0)
    if len(baseline_probs) >= 2 and len(live_probs) >= 2:
        res = ks_2samp(baseline_probs, live_probs)
        ks_stat = float(res.statistic)
        p_val = float(res.pvalue)

    severity = "NONE" if psi < 0.10 else ("MODERATE" if psi < 0.25 else "SIGNIFICANT")
    return {
        "psi": psi,
        "ks_statistic": round(ks_stat, 4),
        "ks_p_value": round(p_val, 4),
        "drift_severity": severity,
        "baseline_samples": len(baseline_probs),
        "live_samples": len(live_probs),
    }


def deploy_endpoint(
    cfg: LabConfig,
    *,
    sagemaker_client: Any | None = None,
    iam_client: Any | None = None,
    wait: bool = True,
) -> dict[str, Any]:
    """Deploy either a Serverless Inference endpoint (default, $0 idle) or a Multi-Model Realtime
    endpoint (hosts both sentiment-classifier and complaint-forecaster + DataCaptureConfig)."""
    sm = sagemaker_client or boto3.client("sagemaker", region_name=cfg.region)
    role_arn = resolve_sagemaker_role_arn(cfg, iam_client=iam_client)
    image = sklearn_image_uri(cfg.region)

    ts = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    model_name = f"{cfg.lab_prefix}-model-{ts}"
    ep_cfg_name = f"{cfg.lab_prefix}-epcfg-{ts}"

    is_mme = cfg.sagemaker_endpoint_mode == "multi-model-realtime"

    sourcedir_uri = f"s3://{cfg.data_bucket}/models/source/sourcedir.tar.gz"
    container_env = {
        "SAGEMAKER_PROGRAM": "inference.py",
        "SAGEMAKER_SUBMIT_DIRECTORY": sourcedir_uri,
    }

    if is_mme:
        primary_container: dict[str, Any] = {
            "Image": image,
            "Mode": "MultiModel",
            "ModelDataUrl": f"s3://{cfg.data_bucket}/models/mme/",
            "Environment": container_env,
        }
        production_variants = [
            {
                "VariantName": "AllTraffic",
                "ModelName": model_name,
                "InitialInstanceCount": 1,
                "InstanceType": cfg.sagemaker_realtime_instance,
            }
        ]
        # AWS SageMaker does not support DataCaptureConfig on MultiModel endpoints;
        # prediction payloads are logged directly to S3 `predictions/` by invoke_and_log_predictions.
        extra_ep_cfg: dict[str, Any] = {}
    else:
        primary_container = {
            "Image": image,
            "Mode": "SingleModel",
            "ModelDataUrl": f"s3://{cfg.data_bucket}/models/mme/sentiment-classifier.tar.gz",
            "Environment": container_env,
        }
        production_variants = [
            {
                "VariantName": "AllTraffic",
                "ModelName": model_name,
                "ServerlessConfig": {"MemorySizeInMB": 2048, "MaxConcurrency": 2},
            }
        ]
        extra_ep_cfg = {}

    sm.create_model(
        ModelName=model_name,
        PrimaryContainer=primary_container,
        ExecutionRoleArn=role_arn,
    )
    sm.create_endpoint_config(
        EndpointConfigName=ep_cfg_name,
        ProductionVariants=production_variants,
        **extra_ep_cfg,
    )

    existing_desc: dict[str, Any] | None = None
    try:
        existing_desc = sm.describe_endpoint(EndpointName=cfg.endpoint_name)
    except Exception:
        existing_desc = None

    must_recreate = False
    if existing_desc is not None:
        existing_status = existing_desc["EndpointStatus"]
        if existing_status == "Failed":
            must_recreate = True
        else:
            cur_cfg = sm.describe_endpoint_config(
                EndpointConfigName=existing_desc["EndpointConfigName"]
            )
            cur_is_serverless = "ServerlessConfig" in cur_cfg["ProductionVariants"][0]
            if cur_is_serverless == is_mme:
                # AWS rejects UpdateEndpoint when switching between Serverless and Provisioned.
                must_recreate = True

    if must_recreate:
        sm.delete_endpoint(EndpointName=cfg.endpoint_name)
        for _ in range(30):
            try:
                sm.describe_endpoint(EndpointName=cfg.endpoint_name)
                time.sleep(5)
            except Exception:
                break
        existing_desc = None

    if existing_desc is not None:
        sm.update_endpoint(EndpointName=cfg.endpoint_name, EndpointConfigName=ep_cfg_name)
        action = "updated"
    else:
        sm.create_endpoint(EndpointName=cfg.endpoint_name, EndpointConfigName=ep_cfg_name)
        action = "created"

    status = "Creating"
    failure_reason: str | None = None
    if wait:
        for _ in range(60):
            desc = sm.describe_endpoint(EndpointName=cfg.endpoint_name)
            status = desc["EndpointStatus"]
            failure_reason = desc.get("FailureReason")
            if status in {"InService", "Failed"}:
                break
            time.sleep(10)
        if status != "InService":
            raise RuntimeError(
                f"SageMaker endpoint '{cfg.endpoint_name}' ended with status={status}: "
                f"{failure_reason or 'no failure reason'}"
            )

    return {
        "endpoint_name": cfg.endpoint_name,
        "mode": cfg.sagemaker_endpoint_mode,
        "model_name": model_name,
        "endpoint_config_name": ep_cfg_name,
        "action": action,
        "status": status,
    }


def invoke_and_log_predictions(
    cfg: LabConfig,
    instances: list[dict[str, float]],
    *,
    target_model: str | None = None,
    runtime_client: Any | None = None,
    s3_client: Any | None = None,
) -> dict[str, Any]:
    """Invoke the SageMaker endpoint and log predictions to S3 `predictions/` for drift tracking."""
    rt = runtime_client or boto3.client("sagemaker-runtime", region_name=cfg.region)
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)

    invoke_kwargs: dict[str, Any] = {
        "EndpointName": cfg.endpoint_name,
        "ContentType": "application/json",
        "Accept": "application/json",
        "Body": json.dumps({"instances": instances}).encode("utf-8"),
    }
    if target_model:
        invoke_kwargs["TargetModel"] = target_model

    resp = rt.invoke_endpoint(**invoke_kwargs)
    result = json.loads(resp["Body"].read().decode("utf-8"))

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    preds = result.get("predictions", [])
    probs = result.get("probabilities", [])
    log_records = [
        {
            "prediction_id": uuid.uuid4().hex,
            "timestamp": now_iso,
            "model_name": target_model or "sentiment-classifier.tar.gz",
            "predicted_label": preds[i] if i < len(preds) else None,
            "probability": probs[i] if i < len(probs) else None,
            "feedback_length": inst.get("feedback_length", 0.0),
        }
        for i, inst in enumerate(instances)
    ]
    log_key = f"predictions/batch-{uuid.uuid4().hex[:10]}.json"
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key=log_key,
        Body="\n".join(json.dumps(r) for r in log_records).encode("utf-8"),
    )
    return {"result": result, "logged_to": f"s3://{cfg.data_bucket}/{log_key}"}


def run_drift_check(
    cfg: LabConfig,
    *,
    s3_client: Any | None = None,
    cloudwatch_client: Any | None = None,
) -> dict[str, Any]:
    """Load training baseline & S3 prediction logs, compute PSI/KS drift, publish to CloudWatch."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    eval_doc = json.loads(
        s3.get_object(Bucket=cfg.data_bucket, Key="models/evaluation.json")["Body"].read().decode()
    )
    baseline_probs = eval_doc["classifier"]["prediction_baseline_probs"]

    live_probs: list[float] = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=cfg.data_bucket, Prefix="predictions/"):
        for obj in page.get("Contents", []):
            if not obj["Key"].endswith(".json"):
                continue
            text = s3.get_object(Bucket=cfg.data_bucket, Key=obj["Key"])["Body"].read().decode()
            for line in text.splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("probability") is not None:
                    live_probs.append(float(rec["probability"]))

    report = evaluate_drift(baseline_probs, live_probs)
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key="monitoring/drift_latest.json",
        Body=json.dumps(report, indent=2).encode("utf-8"),
    )
    publish_ml_metrics_to_cloudwatch(cfg, psi=report["psi"], cloudwatch_client=cloudwatch_client)
    return report


def cleanup_sagemaker_resources(
    cfg: LabConfig,
    *,
    sagemaker_client: Any | None = None,
) -> dict[str, list[str]]:
    """Idempotently delete SDK-managed SageMaker endpoints, configs, models, and pipeline so
    `task down` never leaks hourly charges or leaves dangling IAM references."""
    sm = sagemaker_client or boto3.client("sagemaker", region_name=cfg.region)
    deleted: dict[str, list[str]] = {
        "endpoints": [],
        "endpoint_configs": [],
        "models": [],
        "pipelines": [],
    }

    try:
        sm.delete_endpoint(EndpointName=cfg.endpoint_name)
        deleted["endpoints"].append(cfg.endpoint_name)
    except Exception:
        pass

    try:
        sm.delete_pipeline(PipelineName=cfg.pipeline_name)
        deleted["pipelines"].append(cfg.pipeline_name)
    except Exception:
        pass

    try:
        for ep_cfg in sm.list_endpoint_configs(NameContains=f"{cfg.lab_prefix}-epcfg")[
            "EndpointConfigs"
        ]:
            sm.delete_endpoint_config(EndpointConfigName=ep_cfg["EndpointConfigName"])
            deleted["endpoint_configs"].append(ep_cfg["EndpointConfigName"])
    except Exception:
        pass

    try:
        for mdl in sm.list_models(NameContains=f"{cfg.lab_prefix}-model")["Models"]:
            sm.delete_model(ModelName=mdl["ModelName"])
            deleted["models"].append(mdl["ModelName"])
    except Exception:
        pass

    # Stop any running Studio apps/spaces inside the opt-in Studio Domain so `task down` deletes
    # the user profile and domain cleanly without ResourceInUse errors.
    try:
        domains = sm.list_domains().get("Domains", [])
        studio_domain = next(
            (d for d in domains if d.get("DomainName") == f"{cfg.lab_prefix}-studio"), None
        )
        if studio_domain:
            domain_id = studio_domain["DomainId"]
            for app in sm.list_apps(DomainIdEquals=domain_id).get("Apps", []):
                if app.get("Status") not in {"Deleted", "Deleting"}:
                    kwargs: dict[str, Any] = {
                        "DomainId": domain_id,
                        "AppType": app["AppType"],
                        "AppName": app["AppName"],
                    }
                    if app.get("UserProfileName"):
                        kwargs["UserProfileName"] = app["UserProfileName"]
                    elif app.get("SpaceName"):
                        kwargs["SpaceName"] = app["SpaceName"]
                    sm.delete_app(**kwargs)
            for space in sm.list_spaces(DomainIdEquals=domain_id).get("Spaces", []):
                sm.delete_space(DomainId=domain_id, SpaceName=space["SpaceName"])
    except Exception:
        pass

    return deleted
