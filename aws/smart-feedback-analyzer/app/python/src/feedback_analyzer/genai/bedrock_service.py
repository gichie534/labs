"""Topic 5 & 7: Amazon Bedrock Converse API summarizer, reply drafter, and prompt evaluator."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import boto3
from pydantic import ValidationError

from feedback_analyzer.config import LabConfig
from feedback_analyzer.etl.cleaning import load_processed_records
from feedback_analyzer.genai.prompts import (
    PROMPT_VERSION,
    ClassificationOutput,
    WeeklySummaryOutput,
    build_classification_prompt,
    build_weekly_summary_prompt,
    extract_json_object,
)

DEFAULT_SAMPLE_FEEDBACK = [
    "The product quality is great, but express shipping arrived two days late.",
    "The new dashboard UI is slow and confusing when filtering 90 days.",
    "Customer service was very helpful, though I waited 20 minutes on hold.",
    "Duplicate billing charge appeared on my statement this morning.",
    "Super smooth onboarding and excellent reliability!",
]

PROMPT_BENCHMARK_CASES = [
    ("The dashboard froze twice when exporting CSV.", "NEGATIVE", "dashboard"),
    ("Express shipping arrived a full day early, love it!", "POSITIVE", "shipping"),
    ("My invoice shows a duplicate charge from yesterday.", "NEGATIVE", "billing"),
    ("Support replied in two minutes and fixed my account.", "POSITIVE", "support"),
]


def converse_text(
    bedrock_client: Any,
    model_id: str,
    prompt: str,
    *,
    max_tokens: int = 700,
    temperature: float = 0.2,
) -> str:
    resp = bedrock_client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
    )
    return resp["output"]["message"]["content"][0]["text"].strip()


def summarize_feedback_and_draft_replies(
    cfg: LabConfig,
    *,
    feedback_list: list[str] | None = None,
    s3_client: Any | None = None,
    bedrock_client: Any | None = None,
    persist_to_s3: bool = True,
) -> dict[str, Any]:
    """Summarize processed S3 feedback via Bedrock Converse and draft top-3 complaint replies."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    bedrock = bedrock_client or boto3.client("bedrock-runtime", region_name=cfg.region)

    items = feedback_list
    if items is None:
        records = load_processed_records(cfg, s3_client=s3) if cfg.data_bucket else []
        items = [r["feedback"] for r in records if r.get("feedback")] or DEFAULT_SAMPLE_FEEDBACK

    prompt = build_weekly_summary_prompt(items[:40], few_shot=True)
    raw = converse_text(bedrock, cfg.bedrock_model_id, prompt, max_tokens=900, temperature=0.2)

    try:
        parsed = WeeklySummaryOutput.model_validate(extract_json_object(raw))
        structured = parsed.model_dump()
        schema_valid = True
    except (ValueError, ValidationError):
        structured = {
            "executive_summary": raw,
            "top_issues": [],
            "recommended_actions": [],
            "email_replies": [],
        }
        schema_valid = False

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_id": cfg.bedrock_model_id,
        "prompt_version": PROMPT_VERSION,
        "feedback_count": len(items),
        "schema_valid": schema_valid,
        **structured,
    }

    if persist_to_s3 and cfg.data_bucket:
        s3.put_object(
            Bucket=cfg.data_bucket,
            Key="summaries/latest.json",
            Body=json.dumps(payload, indent=2).encode("utf-8"),
            ContentType="application/json",
        )

    return payload


def evaluate_zero_vs_few_shot(
    cfg: LabConfig,
    *,
    bedrock_client: Any | None = None,
) -> dict[str, Any]:
    """Topic 7: Benchmark zero-shot vs few-shot classification schema compliance & accuracy."""
    bedrock = bedrock_client or boto3.client("bedrock-runtime", region_name=cfg.region)
    results: dict[str, dict[str, Any]] = {}

    for mode, few_shot in (("zero_shot", False), ("few_shot", True)):
        valid_count = 0
        correct_sentiment = 0
        correct_category = 0
        for text, exp_sent, exp_cat in PROMPT_BENCHMARK_CASES:
            prompt = build_classification_prompt(text, few_shot=few_shot)
            raw = converse_text(
                bedrock, cfg.bedrock_model_id, prompt, max_tokens=200, temperature=0.0
            )
            try:
                parsed = ClassificationOutput.model_validate(extract_json_object(raw))
                valid_count += 1
                if parsed.sentiment == exp_sent:
                    correct_sentiment += 1
                if parsed.category == exp_cat:
                    correct_category += 1
            except (ValueError, ValidationError):
                continue

        total = len(PROMPT_BENCHMARK_CASES)
        results[mode] = {
            "cases": total,
            "schema_valid_rate": round(valid_count / total, 4),
            "sentiment_accuracy": round(correct_sentiment / total, 4),
            "category_accuracy": round(correct_category / total, 4),
        }

    return {"model_id": cfg.bedrock_model_id, "prompt_version": PROMPT_VERSION, "results": results}
