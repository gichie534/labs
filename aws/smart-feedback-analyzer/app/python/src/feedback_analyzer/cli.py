"""Unified CLI entrypoint driving all 11-topic Taskfile workflows."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import boto3

from feedback_analyzer.analytics_compare import analytics_comparison_matrix, run_athena_query
from feedback_analyzer.audit import run_full_audit
from feedback_analyzer.config import LabConfig
from feedback_analyzer.etl.cleaning import upload_and_run_glue_etl
from feedback_analyzer.genai.bedrock_service import (
    evaluate_zero_vs_few_shot,
    summarize_feedback_and_draft_replies,
)
from feedback_analyzer.genai.lex_polly_client import (
    chat_with_lex_and_polly,
    ingest_multimodal_samples,
)
from feedback_analyzer.genai.rag_faiss import (
    answer_faq_with_rag,
    build_and_upload_faq_index,
    fine_tuning_vs_rag_matrix,
)
from feedback_analyzer.ml.endpoint_and_drift import (
    cleanup_sagemaker_resources,
    deploy_endpoint,
    invoke_and_log_predictions,
    run_drift_check,
)
from feedback_analyzer.ml.pipeline_mlops import (
    train_and_register_models,
    upsert_retraining_pipeline,
)
from feedback_analyzer.reporting import generate_reports

SAMPLE_EVENTS = [
    {
        "customer_id": "C-1001",
        "channel": "web",
        "feedback": "I love the product quality, but express shipping was two days late!",
    },
    {
        "customer_id": "C-1002",
        "channel": "email",
        "feedback": "The new dashboard UI is slow and confusing when loading 90 days.",
    },
    {
        "customer_id": "C-1003",
        "channel": "web",
        "feedback": "Customer service was excellent and resolved my question in minutes!",
    },
    {
        "customer_id": "C-1004",
        "channel": "email",
        "feedback": "Duplicate charge appeared on my billing invoice, terrible experience.",
    },
    {
        "customer_id": "C-1005",
        "channel": "web",
        "feedback": "Very satisfied with the fast delivery and smooth onboarding!",
    },
    {
        "customer_id": "C-1006",
        "channel": "email",
        "feedback": "Support wait times were too long and the export button has a bug.",
    },
]


def cmd_produce(cfg: LabConfig) -> dict[str, Any]:
    kinesis = boto3.client("kinesis", region_name=cfg.region)
    s3 = boto3.client("s3", region_name=cfg.region)
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    enriched_batch: list[dict[str, Any]] = []
    for ev in SAMPLE_EVENTS:
        record = {**ev, "feedback_id": uuid.uuid4().hex, "timestamp": now_iso}
        kinesis.put_record(
            StreamName=cfg.stream_name,
            Data=json.dumps(record).encode("utf-8"),
            PartitionKey=record["customer_id"],
        )
        enriched_batch.append(record)

    batch_key = f"batch/feedback-{uuid.uuid4().hex[:8]}.jsonl"
    s3.put_object(
        Bucket=cfg.data_bucket,
        Key=batch_key,
        Body="\n".join(json.dumps(r) for r in enriched_batch).encode("utf-8"),
    )
    return {
        "stream_name": cfg.stream_name,
        "records_streamed": len(enriched_batch),
        "batch_s3_uri": f"s3://{cfg.data_bucket}/{batch_key}",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="feedback-analyzer",
        description="Sentilytics Smart Feedback Analyzer CLI (all 11 syllabus topics).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("produce")
    sub.add_parser("ingest-multimodal")
    sub.add_parser("compare-analytics")
    sub.add_parser("run-etl")
    sub.add_parser("train")
    sub.add_parser("mlops-pipeline")
    sub.add_parser("deploy-model")
    sub.add_parser("predict")
    sub.add_parser("check-drift")
    sub.add_parser("cleanup-sagemaker")
    sub.add_parser("eval-prompts")
    sub.add_parser("build-rag")

    p_faq = sub.add_parser("ask-faq")
    p_faq.add_argument("question")

    sub.add_parser("compare-fm")
    sub.add_parser("summarize")

    p_chat = sub.add_parser("chat-bot")
    p_chat.add_argument("text")

    sub.add_parser("report")
    sub.add_parser("audit")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    cfg = LabConfig.from_env()

    if args.command == "produce":
        out = cmd_produce(cfg)
    elif args.command == "ingest-multimodal":
        out = ingest_multimodal_samples(cfg)
    elif args.command == "compare-analytics":
        sql = (
            "SELECT channel, sentiment, COUNT(*) AS cnt "
            "FROM processed_feedback GROUP BY channel, sentiment;"
        )
        athena_res = (
            run_athena_query(cfg, sql) if cfg.data_bucket else {"skipped": "DATA_BUCKET unset"}
        )
        out = {"athena_query": athena_res, "architecture_comparison": analytics_comparison_matrix()}
    elif args.command == "run-etl":
        out = upload_and_run_glue_etl(cfg)
    elif args.command == "train":
        out = train_and_register_models(cfg)
    elif args.command == "mlops-pipeline":
        out = upsert_retraining_pipeline(cfg)
    elif args.command == "deploy-model":
        out = deploy_endpoint(cfg)
    elif args.command == "predict":
        sample_instances = [
            {
                "feedback_length": 48.0,
                "contains_positive_words": 1.0,
                "contains_negative_words": 0.0,
                "channel_web": 1.0,
                "channel_email": 0.0,
                "comprehend_negative_score": 0.05,
            },
            {
                "feedback_length": 76.0,
                "contains_positive_words": 0.0,
                "contains_negative_words": 1.0,
                "channel_web": 0.0,
                "channel_email": 1.0,
                "comprehend_negative_score": 0.91,
            },
        ]
        if cfg.sagemaker_endpoint_mode == "multi-model-realtime":
            forecast_instances = [
                {
                    "day_of_week": 1.0,
                    "lag_1": 24.0,
                    "lag_2": 22.0,
                    "lag_3": 20.0,
                    "rolling_3_mean": 22.0,
                }
            ]
            out = {
                "sentiment_classifier": invoke_and_log_predictions(
                    cfg, sample_instances, target_model="sentiment-classifier.tar.gz"
                ),
                "complaint_forecaster": invoke_and_log_predictions(
                    cfg, forecast_instances, target_model="complaint-forecaster.tar.gz"
                ),
            }
        else:
            out = invoke_and_log_predictions(cfg, sample_instances)
    elif args.command == "check-drift":
        out = run_drift_check(cfg)
    elif args.command == "cleanup-sagemaker":
        out = cleanup_sagemaker_resources(cfg)
    elif args.command == "eval-prompts":
        out = evaluate_zero_vs_few_shot(cfg)
    elif args.command == "build-rag":
        out = build_and_upload_faq_index(cfg)
    elif args.command == "ask-faq":
        out = answer_faq_with_rag(cfg, args.question)
    elif args.command == "compare-fm":
        out = {
            "prompt_eval": evaluate_zero_vs_few_shot(cfg),
            "fine_tuning_vs_rag": fine_tuning_vs_rag_matrix(),
        }
    elif args.command == "summarize":
        out = summarize_feedback_and_draft_replies(cfg)
    elif args.command == "chat-bot":
        out = chat_with_lex_and_polly(cfg, args.text)
    elif args.command == "report":
        out = generate_reports(cfg)
    elif args.command == "audit":
        out = run_full_audit(cfg)
    else:
        raise ValueError(f"Unknown command: {args.command}")

    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
