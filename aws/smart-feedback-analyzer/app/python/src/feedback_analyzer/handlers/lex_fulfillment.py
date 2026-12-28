"""Lambda handler (Topic 8): Amazon Lex V2 fulfillment backed by S3 insights + Bedrock Converse.

Answers customer questions on `CheckServiceStatus`, `AskFAQ`, and `FallbackIntent` concisely so
Amazon Polly synthesizes natural spoken responses.
"""

from __future__ import annotations

import os
from typing import Any

import boto3


def load_context_from_s3(s3_client: Any, bucket: str) -> str:
    """Gather recent summaries and FAQ entries from S3 for grounded Lex responses."""
    chunks: list[str] = []
    for key in ("summaries/latest.json", "rag/faqs_meta.json"):
        try:
            body = s3_client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
            chunks.append(f"[{key}]\n{body[:3000]}")
        except Exception:
            continue
    return (
        "\n\n".join(chunks)
        if chunks
        else "All Sentilytics core services are currently operational."
    )


def build_lex_response(intent_name: str, message: str) -> dict[str, Any]:
    return {
        "sessionState": {
            "dialogAction": {"type": "Close"},
            "intent": {"name": intent_name, "state": "Fulfilled"},
        },
        "messages": [{"contentType": "PlainText", "content": message}],
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    s3_client: Any | None = None,
    bedrock_client: Any | None = None,
) -> dict[str, Any]:
    bucket = os.environ["DATA_BUCKET"]
    model_id = os.environ.get("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0")

    s3 = s3_client or boto3.client("s3")
    bedrock = bedrock_client or boto3.client("bedrock-runtime")

    intent_name = event.get("sessionState", {}).get("intent", {}).get("name", "FallbackIntent")
    user_utterance = event.get("inputTranscript", "What is the current service status?")
    context_text = load_context_from_s3(s3, bucket)

    prompt = (
        "You are Sentilytics Support Assistant speaking through Amazon Lex and Amazon Polly. "
        "Answer in 2 concise, spoken-friendly sentences grounded strictly in the context below.\n\n"
        f"Intent: {intent_name}\n"
        f"Context:\n{context_text}\n\n"
        f"Customer question: {user_utterance}"
    )

    resp = bedrock.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": 180, "temperature": 0.2},
    )
    reply_text = resp["output"]["message"]["content"][0]["text"].strip()
    return build_lex_response(intent_name, reply_text)
