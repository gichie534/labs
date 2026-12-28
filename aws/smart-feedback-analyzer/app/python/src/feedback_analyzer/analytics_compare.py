"""Topic 1: Analytical SQL on Amazon Athena + S3/Athena vs Lake Formation vs Redshift comparison."""

from __future__ import annotations

import time
from typing import Any

import boto3

from feedback_analyzer.config import LabConfig


def run_athena_query(
    cfg: LabConfig,
    sql: str,
    *,
    athena_client: Any | None = None,
    timeout_seconds: int = 45,
) -> dict[str, Any]:
    """Execute a SQL query in the lab Athena workgroup and return rows + bytes scanned."""
    athena = athena_client or boto3.client("athena", region_name=cfg.region)
    start = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": cfg.glue_database},
        WorkGroup=cfg.athena_workgroup,
    )
    exec_id = start["QueryExecutionId"]

    state = "QUEUED"
    stats: dict[str, Any] = {}
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        desc = athena.get_query_execution(QueryExecutionId=exec_id)["QueryExecution"]
        state = desc["Status"]["State"]
        stats = desc.get("Statistics", {})
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        time.sleep(2)

    rows: list[list[str]] = []
    if state == "SUCCEEDED":
        res = athena.get_query_results(QueryExecutionId=exec_id)
        for row in res.get("ResultSet", {}).get("Rows", []):
            rows.append([col.get("VarCharValue", "") for col in row.get("Data", [])])

    return {
        "execution_id": exec_id,
        "state": state,
        "bytes_scanned": stats.get("DataScannedInBytes", 0),
        "exec_time_ms": stats.get("EngineExecutionTimeInMillis", 0),
        "rows": rows,
    }


def analytics_comparison_matrix() -> list[dict[str, str]]:
    """Topic 1 comparison: S3 + Glue/Athena vs AWS Lake Formation vs Amazon Redshift Serverless."""
    return [
        {
            "option": "S3 + Glue Catalog + Amazon Athena (This Lab)",
            "pricing": "$5 / TB scanned ($0 idle; protected by 1 GiB workgroup scan cap)",
            "governance": "Bucket + IAM policies at prefix/table level",
            "best_for": "Ad-hoc lakehouse SQL over JSON/Parquet, serverless ML pipelines, low-to-medium concurrency",
        },
        {
            "option": "AWS Lake Formation (Layered on S3 + Glue)",
            "pricing": "No extra service fee (pay underlying S3/Glue/Athena)",
            "governance": "Centralized fine-grained column/row/cell-level & LF-Tag permissions across accounts",
            "best_for": "Multi-team enterprise data lakes needing PII column masking (e.g. customer_id) across Athena, EMR, and Redshift Spectrum",
        },
        {
            "option": "Amazon Redshift Serverless (See labs/aws/data-storage-ingestion)",
            "pricing": "Billed per RPU-hour while active (higher baseline cost than Athena on small data)",
            "governance": "Warehouse RBAC, row-level security, dynamic data masking",
            "best_for": "Sub-second BI dashboards, high-concurrency joins, materialized views, and heavy aggregations",
        },
    ]
