"""Lambda handler: Kinesis/manual feedback enrichment via Amazon Comprehend -> S3 processed/.

Stdlib + boto3 only so the Lambda zip builds cleanly with zero native dependencies.
Supports Kinesis event-source batches (base64 records), SQS records, and direct JSON test invokes.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import boto3

DEFAULT_PROCESSED_PREFIX = "processed/"
DEFAULT_NEGATIVE_ALERT_MIN = 0.85
DEFAULT_CHANNEL = "web"
COMPREHEND_LANGUAGE_CODE = "en"
MAX_EXTRACTED_ITEMS = 10
ALERT_SUBJECT = "Sentilytics High-Confidence Negative Feedback Alert"


@dataclass(frozen=True)
class ProcessorContext:
    bucket: str
    processed_prefix: str
    alert_topic_arn: str
    negative_alert_min: float
    s3: Any
    comprehend: Any
    sns: Any | None


@dataclass(frozen=True)
class FeedbackInput:
    feedback_id: str
    customer_id: str
    channel: str
    timestamp: str
    feedback: str


@dataclass(frozen=True)
class ProcessResult:
    s3_key: str
    alert_sent: bool


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def decode_kinesis_record(record: dict[str, Any]) -> dict[str, Any]:
    """Base64-decode a Kinesis Data Stream record payload into a JSON dict."""
    raw = base64.b64decode(record["kinesis"]["data"]).decode("utf-8")
    return json.loads(raw)


def decode_sqs_record(record: dict[str, Any]) -> dict[str, Any]:
    """Parse an SQS record body (JSON string or already-decoded dict)."""
    body = record["body"]
    return json.loads(body) if isinstance(body, str) else body


def parse_event_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """Decode a single Lambda trigger record from either Kinesis or SQS."""
    if "kinesis" in record and "data" in record["kinesis"]:
        return decode_kinesis_record(record)
    if "body" in record:
        return decode_sqs_record(record)
    return None


def extract_payloads(event: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize Kinesis, SQS, or direct manual-invoke events into feedback payload dicts."""
    records = event.get("Records")
    if not records:
        return [event] if "feedback" in event else []

    return [payload for record in records if (payload := parse_event_record(record)) is not None]


def normalize_feedback_input(payload: dict[str, Any]) -> FeedbackInput:
    """Fill missing metadata defaults on an incoming feedback payload."""
    return FeedbackInput(
        feedback_id=str(payload.get("feedback_id") or uuid.uuid4().hex),
        customer_id=str(payload.get("customer_id") or f"cust-{uuid.uuid4().hex[:6]}"),
        channel=str(payload.get("channel") or DEFAULT_CHANNEL).lower(),
        timestamp=str(payload.get("timestamp") or utc_now_iso()),
        feedback=str(payload["feedback"]).strip(),
    )


def extract_top_texts(
    items: list[dict[str, Any]],
    limit: int = MAX_EXTRACTED_ITEMS,
) -> list[str]:
    """Extract the `Text` field from the first `limit` Comprehend entity/key-phrase entries."""
    return [item["Text"] for item in items[:limit] if item.get("Text")]


def enrich_feedback(
    payload: dict[str, Any],
    comprehend_client: Any,
) -> dict[str, Any]:
    """Call Amazon Comprehend for sentiment, entities, and key phrases."""
    item = normalize_feedback_input(payload)

    sentiment_resp = comprehend_client.detect_sentiment(
        Text=item.feedback, LanguageCode=COMPREHEND_LANGUAGE_CODE
    )
    entities_resp = comprehend_client.detect_entities(
        Text=item.feedback, LanguageCode=COMPREHEND_LANGUAGE_CODE
    )
    phrases_resp = comprehend_client.detect_key_phrases(
        Text=item.feedback, LanguageCode=COMPREHEND_LANGUAGE_CODE
    )

    scores = sentiment_resp["SentimentScore"]
    return {
        "feedback_id": item.feedback_id,
        "customer_id": item.customer_id,
        "channel": item.channel,
        "timestamp": item.timestamp,
        "feedback": item.feedback,
        "sentiment": sentiment_resp["Sentiment"],
        "sentiment_scores": scores,
        "positive_score": round(float(scores.get("Positive", 0.0)), 6),
        "negative_score": round(float(scores.get("Negative", 0.0)), 6),
        "neutral_score": round(float(scores.get("Neutral", 0.0)), 6),
        "entities": extract_top_texts(entities_resp.get("Entities", [])),
        "key_phrases": extract_top_texts(phrases_resp.get("KeyPhrases", [])),
    }


def build_processed_key(prefix: str, enriched: dict[str, Any]) -> str:
    return f"{prefix.rstrip('/')}/{enriched['customer_id']}-{enriched['feedback_id']}.json"


def write_processed_feedback(enriched: dict[str, Any], ctx: ProcessorContext) -> str:
    """Persist an enriched feedback JSON document to S3 and return its object key."""
    key = build_processed_key(ctx.processed_prefix, enriched)
    ctx.s3.put_object(
        Bucket=ctx.bucket,
        Key=key,
        Body=json.dumps(enriched).encode("utf-8"),
        ContentType="application/json",
    )
    return key


def should_send_negative_alert(enriched: dict[str, Any], ctx: ProcessorContext) -> bool:
    """Return True when SNS alerting is configured and negative sentiment crosses the threshold."""
    return (
        ctx.sns is not None
        and bool(ctx.alert_topic_arn)
        and enriched["sentiment"] == "NEGATIVE"
        and enriched["negative_score"] >= ctx.negative_alert_min
    )


def build_alert_message(enriched: dict[str, Any]) -> str:
    return json.dumps(
        {
            "customer_id": enriched["customer_id"],
            "channel": enriched["channel"],
            "negative_score": enriched["negative_score"],
            "feedback": enriched["feedback"],
            "key_phrases": enriched["key_phrases"],
        }
    )


def publish_negative_alert(enriched: dict[str, Any], ctx: ProcessorContext) -> None:
    ctx.sns.publish(
        TopicArn=ctx.alert_topic_arn,
        Subject=ALERT_SUBJECT,
        Message=build_alert_message(enriched),
    )


def process_single_feedback(
    payload: dict[str, Any],
    ctx: ProcessorContext,
) -> ProcessResult | None:
    """Enrich one feedback payload, persist it to S3, and alert via SNS when severe."""
    if not str(payload.get("feedback") or "").strip():
        return None

    enriched = enrich_feedback(payload, ctx.comprehend)
    s3_key = write_processed_feedback(enriched, ctx)

    alert_sent = should_send_negative_alert(enriched, ctx)
    if alert_sent:
        publish_negative_alert(enriched, ctx)

    return ProcessResult(s3_key=s3_key, alert_sent=alert_sent)


def build_processor_context(
    *,
    s3_client: Any | None = None,
    comprehend_client: Any | None = None,
    sns_client: Any | None = None,
) -> ProcessorContext:
    alert_topic_arn = os.environ.get("ALERT_TOPIC_ARN", "")
    return ProcessorContext(
        bucket=os.environ["DATA_BUCKET"],
        processed_prefix=os.environ.get("PROCESSED_PREFIX", DEFAULT_PROCESSED_PREFIX),
        alert_topic_arn=alert_topic_arn,
        negative_alert_min=float(
            os.environ.get("NEGATIVE_ALERT_MIN", str(DEFAULT_NEGATIVE_ALERT_MIN))
        ),
        s3=s3_client or boto3.client("s3"),
        comprehend=comprehend_client or boto3.client("comprehend"),
        sns=sns_client or (boto3.client("sns") if alert_topic_arn else None),
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    s3_client: Any | None = None,
    comprehend_client: Any | None = None,
    sns_client: Any | None = None,
) -> dict[str, Any]:
    ctx = build_processor_context(
        s3_client=s3_client,
        comprehend_client=comprehend_client,
        sns_client=sns_client,
    )
    results = [
        result
        for payload in extract_payloads(event)
        if (result := process_single_feedback(payload, ctx)) is not None
    ]
    return {
        "statusCode": 200,
        "processed": len(results),
        "alerts_sent": sum(1 for r in results if r.alert_sent),
        "keys": [r.s3_key for r in results],
    }
