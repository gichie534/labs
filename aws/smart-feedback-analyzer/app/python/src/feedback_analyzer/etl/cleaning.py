"""AWS Glue ETL trigger and S3 processed-record reader (Topic 2).

Data cleaning, outlier detection, normalization, and SageMaker Feature Store ingestion all live in
one place — `scripts/glue_clean_etl.py`, executed server-side inside AWS Glue. This module only
uploads/starts that Glue job and reads S3 JSON records for downstream GenAI/reporting tasks.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import boto3

from feedback_analyzer.config import LabConfig, repo_app_root


def upload_and_run_glue_etl(
    cfg: LabConfig,
    *,
    s3_client: Any | None = None,
    glue_client: Any | None = None,
    wait: bool = True,
) -> dict[str, Any]:
    """Upload `scripts/glue_clean_etl.py` to S3 and run the Glue ETL + Feature Store job."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    glue = glue_client or boto3.client("glue", region_name=cfg.region)

    script_path: Path = repo_app_root() / "scripts" / "glue_clean_etl.py"
    script_key = "scripts/glue_clean_etl.py"
    s3.put_object(Bucket=cfg.data_bucket, Key=script_key, Body=script_path.read_bytes())

    run = glue.start_job_run(JobName=cfg.glue_job_name)
    run_id = run["JobRunId"]
    state = "STARTING"
    error_message: str | None = None

    if wait:
        for _ in range(40):
            status = glue.get_job_run(JobName=cfg.glue_job_name, RunId=run_id)["JobRun"]
            state = status["JobRunState"]
            error_message = status.get("ErrorMessage")
            if state in {"SUCCEEDED", "FAILED", "STOPPED", "TIMEOUT"}:
                break
            time.sleep(5)
        if state != "SUCCEEDED":
            raise RuntimeError(
                f"Glue job '{cfg.glue_job_name}' run {run_id} ended with state={state}: "
                f"{error_message or 'no error message'}"
            )

    return {
        "job_name": cfg.glue_job_name,
        "run_id": run_id,
        "state": state,
        "feature_group_name": cfg.feature_group_name,
        "curated_s3_uri": f"s3://{cfg.data_bucket}/curated/features.csv",
    }


def load_processed_records(cfg: LabConfig, *, s3_client: Any | None = None) -> list[dict[str, Any]]:
    """Read all Comprehend-enriched JSON records under `s3://<DATA_BUCKET>/processed/`."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    paginator = s3.get_paginator("list_objects_v2")
    records: list[dict[str, Any]] = []
    for page in paginator.paginate(Bucket=cfg.data_bucket, Prefix="processed/"):
        for obj in page.get("Contents", []):
            if not obj["Key"].endswith(".json"):
                continue
            body = (
                s3.get_object(Bucket=cfg.data_bucket, Key=obj["Key"])["Body"].read().decode("utf-8")
            )
            records.append(json.loads(body))
    return records
