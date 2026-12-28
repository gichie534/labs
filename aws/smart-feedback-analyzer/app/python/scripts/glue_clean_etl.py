"""AWS Glue Python Shell ETL script (Topic 2 — Single Source of Truth).

Reads Comprehend-enriched JSON records from S3 `processed/`, imputes missing fields (median
imputation for `negative_score`, defaults for categorical metadata), flags IQR outliers on feedback
length, normalizes numeric features, writes `curated/features.csv`, and ingests the cleaned rows
directly into Amazon SageMaker Feature Store (`--FEATURE_GROUP_NAME`).

Targets AWS Glue `pythonshell` (Python 3.9, 0.0625 DPU) using stdlib + boto3 only.
"""

from __future__ import annotations

import csv
import io
import json
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import boto3

DEFAULT_INPUT_PREFIX = "processed/"
DEFAULT_OUTPUT_PREFIX = "curated/"
DEFAULT_CHANNEL = "web"
DEFAULT_NEGATIVE_SCORE = 0.5
IQR_OUTLIER_MULTIPLIER = 1.5
PUNCTUATION_TO_SPACES = str.maketrans({".": " ", ",": " ", "!": " ", "?": " "})

POSITIVE_WORDS = frozenset(
    {"great", "love", "excellent", "fast", "helpful", "satisfied", "smooth", "amazing"}
)
NEGATIVE_WORDS = frozenset(
    {"slow", "late", "broken", "confusing", "bad", "terrible", "delay", "wait", "bug"}
)

FEATURE_STORE_COLUMNS = (
    "feedback_id",
    "event_time",
    "feedback_length_norm",
    "contains_positive_words",
    "contains_negative_words",
    "channel_web",
    "channel_email",
    "comprehend_negative_score",
    "is_outlier",
    "label",
)


@dataclass(frozen=True)
class JobConfig:
    bucket: str
    input_prefix: str
    output_prefix: str
    feature_group_name: str | None = None


@dataclass(frozen=True)
class LengthStats:
    min_len: int
    max_len: int
    lower_bound: float
    upper_bound: float


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_glue_args(argv: list[str]) -> dict[str, str]:
    """Parse `--KEY VALUE` pairs passed by AWS Glue job parameters."""
    parsed: dict[str, str] = {}
    index = 0
    while index < len(argv):
        if argv[index].startswith("--") and index + 1 < len(argv):
            parsed[argv[index][2:]] = argv[index + 1]
            index += 2
        else:
            index += 1
    return parsed


def parse_job_config(argv: list[str]) -> JobConfig:
    args = parse_glue_args(argv)
    return JobConfig(
        bucket=args["DATA_BUCKET"],
        input_prefix=args.get("INPUT_PREFIX", DEFAULT_INPUT_PREFIX),
        output_prefix=args.get("OUTPUT_PREFIX", DEFAULT_OUTPUT_PREFIX),
        feature_group_name=args.get("FEATURE_GROUP_NAME") or None,
    )


def parse_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compute_median_negative_score(records: list[dict[str, Any]]) -> float:
    """Compute batch median of valid `negative_score` values for statistical imputation."""
    scores = [
        score
        for rec in records
        if (score := parse_optional_float(rec.get("negative_score"))) is not None
    ]
    return float(statistics.median(scores)) if scores else DEFAULT_NEGATIVE_SCORE


def clamp_unit_interval(value: float) -> float:
    return max(0.0, min(1.0, value))


def compute_length_stats(lengths: list[int]) -> LengthStats:
    """Compute min/max range and 1.5*IQR outlier fences for feedback character lengths."""
    sorted_lens = sorted(lengths)
    count = len(sorted_lens)
    q1 = sorted_lens[count // 4]
    q3 = sorted_lens[(3 * count) // 4]
    iqr = max(q3 - q1, 1)
    return LengthStats(
        min_len=sorted_lens[0],
        max_len=sorted_lens[-1],
        lower_bound=q1 - IQR_OUTLIER_MULTIPLIER * iqr,
        upper_bound=q3 + IQR_OUTLIER_MULTIPLIER * iqr,
    )


def normalize_length(length: int, stats: LengthStats) -> float:
    """Min-max scale a feedback length into [0.0, 1.0]."""
    span = max(stats.max_len - stats.min_len, 1)
    return round((length - stats.min_len) / span, 6)


def is_length_outlier(length: int, stats: LengthStats) -> bool:
    return length < stats.lower_bound or length > stats.upper_bound


def tokenize_feedback(text: str) -> set[str]:
    return set(text.lower().translate(PUNCTUATION_TO_SPACES).split())


def infer_sentiment_label(record: dict[str, Any], negative_score: float) -> int:
    """Map sentiment to binary label (`1` = positive, `0` = negative/other), imputing if missing."""
    raw_sentiment = record.get("sentiment")
    sentiment = (
        str(raw_sentiment).upper()
        if raw_sentiment
        else ("NEGATIVE" if negative_score >= 0.5 else "POSITIVE")
    )
    return 1 if sentiment == "POSITIVE" else 0


def build_feature_row(
    record: dict[str, Any],
    index: int,
    stats: LengthStats,
    median_neg_score: float,
    fallback_timestamp: str,
) -> dict[str, Any] | None:
    """Transform one raw/enriched feedback dict into a cleaned, normalized feature row."""
    text = str(record.get("feedback") or "").strip()
    if not text:
        return None

    tokens = tokenize_feedback(text)
    channel = str(record.get("channel") or DEFAULT_CHANNEL).lower()
    length = len(text)
    raw_score = parse_optional_float(record.get("negative_score"))
    neg_score = clamp_unit_interval(raw_score if raw_score is not None else median_neg_score)

    return {
        "feedback_id": record.get("feedback_id") or f"fb-{index}",
        "event_time": record.get("timestamp") or fallback_timestamp,
        "feedback_length": length,
        "feedback_length_norm": normalize_length(length, stats),
        "contains_positive_words": int(bool(tokens & POSITIVE_WORDS)),
        "contains_negative_words": int(bool(tokens & NEGATIVE_WORDS)),
        "channel_web": int(channel == "web"),
        "channel_email": int(channel == "email"),
        "comprehend_negative_score": round(neg_score, 6),
        "is_outlier": int(is_length_outlier(length, stats)),
        "channel": channel,
        "label": infer_sentiment_label(record, neg_score),
    }


def clean_and_engineer(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clean, median-impute, flag outliers, and engineer normalized features for a batch."""
    valid_lengths = [
        len(text) for rec in records if (text := str(rec.get("feedback") or "").strip())
    ]
    if not valid_lengths:
        return []

    stats = compute_length_stats(valid_lengths)
    median_neg_score = compute_median_negative_score(records)
    now_iso = utc_now_iso()
    return [
        row
        for idx, rec in enumerate(records)
        if (row := build_feature_row(rec, idx, stats, median_neg_score, now_iso)) is not None
    ]


def to_feature_record(row: dict[str, Any]) -> list[dict[str, str]]:
    """Convert one cleaned row into the SageMaker Feature Store PutRecord payload format."""
    return [
        {"FeatureName": col, "ValueAsString": str(row[col])}
        for col in FEATURE_STORE_COLUMNS
        if col in row and row[col] is not None
    ]


def ingest_rows_to_feature_store(
    fs_runtime_client: Any,
    feature_group_name: str,
    rows: list[dict[str, Any]],
) -> int:
    """Ingest cleaned rows into the target SageMaker Feature Group."""
    for row in rows:
        fs_runtime_client.put_record(
            FeatureGroupName=feature_group_name,
            Record=to_feature_record(row),
        )
    return len(rows)


def read_json_records_from_s3(s3_client: Any, bucket: str, prefix: str) -> list[dict[str, Any]]:
    """Load every `.json` object under `s3://<bucket>/<prefix>`."""
    paginator = s3_client.get_paginator("list_objects_v2")
    records: list[dict[str, Any]] = []
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not key.endswith(".json"):
                continue
            body = s3_client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
            records.append(json.loads(body))
    return records


def serialize_rows_to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def write_curated_csv_to_s3(
    s3_client: Any,
    bucket: str,
    prefix: str,
    rows: list[dict[str, Any]],
) -> str:
    """Write curated feature rows as CSV to `s3://<bucket>/<prefix>/features.csv`."""
    out_key = f"{prefix.rstrip('/')}/features.csv"
    csv_body = serialize_rows_to_csv(rows).encode("utf-8")
    s3_client.put_object(Bucket=bucket, Key=out_key, Body=csv_body, ContentType="text/csv")
    return out_key


def main() -> None:
    cfg = parse_job_config(sys.argv[1:])
    s3 = boto3.client("s3")

    raw_records = read_json_records_from_s3(s3, cfg.bucket, cfg.input_prefix)
    curated_rows = clean_and_engineer(raw_records)
    if not curated_rows:
        print("No valid records found to curate.")
        return

    out_key = write_curated_csv_to_s3(s3, cfg.bucket, cfg.output_prefix, curated_rows)
    print(f"Wrote {len(curated_rows)} curated rows to s3://{cfg.bucket}/{out_key}")

    if cfg.feature_group_name:
        fs_runtime = boto3.client("sagemaker-featurestore-runtime")
        ingested = ingest_rows_to_feature_store(fs_runtime, cfg.feature_group_name, curated_rows)
        print(f"Ingested {ingested} rows into Feature Group '{cfg.feature_group_name}'")


if __name__ == "__main__":
    main()
