"""Cost-free unit tests for Topics 1, 8, and 9 Lambda handlers (Kinesis, Textract/Transcribe, Lex)."""

from __future__ import annotations

import base64
import io
import json
from unittest.mock import MagicMock

from feedback_analyzer.handlers import feedback_processor, lex_fulfillment, multimodal_intake


def test_extract_payloads_supports_kinesis_sqs_and_direct():
    record_json = json.dumps({"customer_id": "c1", "feedback": "Great product!"})
    kinesis_event = {
        "Records": [{"kinesis": {"data": base64.b64encode(record_json.encode()).decode()}}]
    }
    sqs_event = {"Records": [{"body": record_json}]}
    direct_event = {"customer_id": "c1", "feedback": "Great product!"}

    assert feedback_processor.extract_payloads(kinesis_event)[0]["customer_id"] == "c1"
    assert feedback_processor.extract_payloads(sqs_event)[0]["customer_id"] == "c1"
    assert feedback_processor.extract_payloads(direct_event)[0]["feedback"] == "Great product!"


def test_feedback_processor_enriches_writes_s3_and_alerts_on_high_negative(monkeypatch):
    monkeypatch.setenv("DATA_BUCKET", "test-bucket")
    monkeypatch.setenv("PROCESSED_PREFIX", "processed/")
    monkeypatch.setenv("ALERT_TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:alerts")
    monkeypatch.setenv("NEGATIVE_ALERT_MIN", "0.85")

    s3 = MagicMock()
    sns = MagicMock()
    comprehend = MagicMock()
    comprehend.detect_sentiment.return_value = {
        "Sentiment": "NEGATIVE",
        "SentimentScore": {"Positive": 0.02, "Negative": 0.94, "Neutral": 0.03, "Mixed": 0.01},
    }
    comprehend.detect_entities.return_value = {"Entities": [{"Text": "Dashboard"}]}
    comprehend.detect_key_phrases.return_value = {"KeyPhrases": [{"Text": "slow dashboard UI"}]}

    resp = feedback_processor.lambda_handler(
        {
            "customer_id": "cust-7",
            "feedback": "The dashboard UI is slow and broken.",
            "channel": "web",
        },
        None,
        s3_client=s3,
        comprehend_client=comprehend,
        sns_client=sns,
    )

    assert resp["statusCode"] == 200
    assert resp["processed"] == 1
    assert resp["alerts_sent"] == 1
    s3.put_object.assert_called_once()
    sns.publish.assert_called_once()
    body = json.loads(s3.put_object.call_args.kwargs["Body"].decode())
    assert body["sentiment"] == "NEGATIVE"
    assert body["key_phrases"] == ["slow dashboard UI"]
    assert body["entities"] == ["Dashboard"]


def test_feedback_processor_helpers():
    item = feedback_processor.normalize_feedback_input({"feedback": "  Fast delivery!  "})
    assert item.feedback == "Fast delivery!"
    assert item.channel == "web"
    assert item.customer_id.startswith("cust-")

    ctx = feedback_processor.ProcessorContext(
        bucket="b",
        processed_prefix="processed/",
        alert_topic_arn="arn:aws:sns:us-east-1:123456789012:alerts",
        negative_alert_min=0.85,
        s3=MagicMock(),
        comprehend=MagicMock(),
        sns=MagicMock(),
    )
    assert (
        feedback_processor.should_send_negative_alert(
            {"sentiment": "NEGATIVE", "negative_score": 0.9}, ctx
        )
        is True
    )
    assert (
        feedback_processor.should_send_negative_alert(
            {"sentiment": "POSITIVE", "negative_score": 0.9}, ctx
        )
        is False
    )


def test_multimodal_intake_handles_textract_audio_and_transcript(monkeypatch):
    monkeypatch.setenv("KINESIS_STREAM_NAME", "smart-feedback-stream")
    monkeypatch.setenv("TRANSCRIBE_PREFIX", "intake/transcripts/")

    s3 = MagicMock()
    s3.get_object.return_value = {
        "Body": io.BytesIO(
            json.dumps(
                {"results": {"transcripts": [{"transcript": "Express delivery was late."}]}}
            ).encode()
        )
    }
    textract = MagicMock()
    textract.detect_document_text.return_value = {
        "Blocks": [
            {"BlockType": "LINE", "Text": "Customer ID: C-99"},
            {"BlockType": "LINE", "Text": "Comments: Dashboard loads slowly."},
        ]
    }
    transcribe = MagicMock()
    kinesis = MagicMock()

    event = {
        "Records": [
            {"s3": {"bucket": {"name": "b"}, "object": {"key": "intake/forms/scan1.png"}}},
            {"s3": {"bucket": {"name": "b"}, "object": {"key": "intake/audio/call1.mp3"}}},
            {"s3": {"bucket": {"name": "b"}, "object": {"key": "intake/transcripts/job1.json"}}},
        ]
    }
    res = multimodal_intake.lambda_handler(
        event,
        None,
        s3_client=s3,
        textract_client=textract,
        transcribe_client=transcribe,
        kinesis_client=kinesis,
    )

    kinds = [a["kind"] for a in res["actions"]]
    assert kinds == ["textract", "transcribe_started", "transcribe_published"]
    assert kinesis.put_record.call_count == 2
    transcribe.start_transcription_job.assert_called_once()


def test_multimodal_intake_helpers():
    assert multimodal_intake.extract_filename_stem("intake/forms/scan-01.png") == "scan-01"
    assert multimodal_intake.extract_filename_stem("intake/forms/") == "multimodal"
    assert multimodal_intake.extract_filename_stem("") == "multimodal"

    assert multimodal_intake.detect_audio_format("intake/audio/call1.WAV") == "wav"
    assert multimodal_intake.detect_audio_format("intake/audio/call1.unknown") == "mp3"

    ref = multimodal_intake.parse_s3_object_ref(
        {"s3": {"bucket": {"name": "my-bucket"}, "object": {"key": "intake/forms/my+scan.png"}}}
    )
    assert ref == multimodal_intake.S3ObjectRef(bucket="my-bucket", key="intake/forms/my scan.png")


def test_lex_fulfillment_returns_bedrock_spoken_reply(monkeypatch):
    monkeypatch.setenv("DATA_BUCKET", "test-bucket")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0")

    s3 = MagicMock()
    s3.get_object.return_value = {
        "Body": io.BytesIO(json.dumps({"executive_summary": "Shipping delays rose 10%."}).encode())
    }
    bedrock = MagicMock()
    bedrock.converse.return_value = {
        "output": {
            "message": {
                "content": [
                    {"text": "Shipping is recovering and delayed orders receive a $15 credit."}
                ]
            }
        }
    }

    lex_event = {
        "inputTranscript": "How is shipping performing?",
        "sessionState": {"intent": {"name": "CheckServiceStatus"}},
    }
    resp = lex_fulfillment.lambda_handler(lex_event, None, s3_client=s3, bedrock_client=bedrock)
    assert resp["sessionState"]["intent"]["state"] == "Fulfilled"
    assert "$15 credit" in resp["messages"][0]["content"]
