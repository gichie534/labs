"""Lambda handler (Topic 9): Multimodal S3 intake via Amazon Textract and Amazon Transcribe.

Triggered by S3 ObjectCreated events:
  - `intake/forms/*`       -> Amazon Textract extracts printed/form text -> publishes to Kinesis.
  - `intake/audio/*`       -> Amazon Transcribe starts async transcription job to `intake/transcripts/`.
  - `intake/transcripts/*` -> Reads completed Transcribe JSON -> publishes transcript to Kinesis.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

import boto3

FORMS_PREFIX = "intake/forms/"
AUDIO_PREFIX = "intake/audio/"
DEFAULT_TRANSCRIPTS_PREFIX = "intake/transcripts/"
SUPPORTED_AUDIO_FORMATS = frozenset({"mp3", "mp4", "wav", "flac", "ogg", "webm"})
DEFAULT_AUDIO_FORMAT = "mp3"
DEFAULT_OBJECT_STEM = "multimodal"


@dataclass(frozen=True)
class S3ObjectRef:
    bucket: str
    key: str


@dataclass(frozen=True)
class IntakeContext:
    stream_name: str
    transcript_prefix: str
    s3: Any
    textract: Any
    transcribe: Any
    kinesis: Any


def parse_s3_object_ref(record: dict[str, Any]) -> S3ObjectRef:
    """Extract the bucket and URL-decoded object key from a single S3 event record."""
    bucket = record["s3"]["bucket"]["name"]
    key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
    return S3ObjectRef(bucket=bucket, key=key)


def extract_filename_stem(s3_key: str) -> str:
    """Return the bare filename without directory prefixes or extension (e.g. 'a/b/scan1.png' -> 'scan1')."""
    if not s3_key or s3_key.endswith("/"):
        return DEFAULT_OBJECT_STEM
    return PurePosixPath(s3_key).stem or DEFAULT_OBJECT_STEM


def detect_audio_format(s3_key: str) -> str:
    """Infer an Amazon Transcribe MediaFormat from an S3 key's extension, defaulting to mp3."""
    ext = PurePosixPath(s3_key).suffix.lstrip(".").lower()
    return ext if ext in SUPPORTED_AUDIO_FORMATS else DEFAULT_AUDIO_FORMAT


def build_transcription_job_name(stem: str) -> str:
    return f"sentilytics-{stem}-{uuid.uuid4().hex[:8]}"


def build_transcript_output_key(prefix: str, job_name: str) -> str:
    return f"{prefix.rstrip('/')}/{job_name}.json"


def is_scanned_form(s3_key: str) -> bool:
    return s3_key.startswith(FORMS_PREFIX)


def is_audio_recording(s3_key: str) -> bool:
    return s3_key.startswith(AUDIO_PREFIX)


def is_completed_transcript(
    s3_key: str, transcript_prefix: str = DEFAULT_TRANSCRIPTS_PREFIX
) -> bool:
    normalized_prefix = f"{transcript_prefix.rstrip('/')}/"
    return s3_key.startswith(normalized_prefix) and s3_key.endswith(".json")


def extract_textract_lines(response: dict[str, Any]) -> str:
    """Concatenate LINE blocks returned by Textract DetectDocumentText / AnalyzeDocument."""
    lines = [
        block["Text"].strip()
        for block in response.get("Blocks", [])
        if block.get("BlockType") == "LINE" and block.get("Text")
    ]
    return " ".join(lines).strip()


def extract_transcript_text(transcript_doc: dict[str, Any]) -> str:
    """Extract combined transcript text from an Amazon Transcribe output JSON document."""
    transcripts = transcript_doc.get("results", {}).get("transcripts", [])
    return " ".join(t.get("transcript", "").strip() for t in transcripts).strip()


def read_s3_json(s3_client: Any, obj: S3ObjectRef) -> dict[str, Any]:
    raw = s3_client.get_object(Bucket=obj.bucket, Key=obj.key)["Body"].read().decode("utf-8")
    return json.loads(raw)


def publish_to_kinesis(
    kinesis_client: Any,
    stream_name: str,
    *,
    feedback_text: str,
    channel: str,
    customer_id: str,
    source_key: str,
) -> dict[str, Any]:
    event_payload = {
        "feedback_id": uuid.uuid4().hex,
        "customer_id": customer_id,
        "channel": channel,
        "feedback": feedback_text,
        "source_key": source_key,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    kinesis_client.put_record(
        StreamName=stream_name,
        Data=json.dumps(event_payload).encode("utf-8"),
        PartitionKey=customer_id,
    )
    return event_payload


def process_scanned_form(obj: S3ObjectRef, ctx: IntakeContext) -> dict[str, Any] | None:
    """Run Amazon Textract OCR on an uploaded form and stream extracted feedback to Kinesis."""
    response = ctx.textract.detect_document_text(
        Document={"S3Object": {"Bucket": obj.bucket, "Name": obj.key}}
    )
    extracted_text = extract_textract_lines(response)
    if not extracted_text:
        return None

    stem = extract_filename_stem(obj.key)
    payload = publish_to_kinesis(
        ctx.kinesis,
        ctx.stream_name,
        feedback_text=extracted_text,
        channel="paper-form",
        customer_id=f"form-{stem}",
        source_key=obj.key,
    )
    return {"kind": "textract", "key": obj.key, "feedback_id": payload["feedback_id"]}


def start_audio_transcription(obj: S3ObjectRef, ctx: IntakeContext) -> dict[str, Any]:
    """Kick off an async Amazon Transcribe job that writes its JSON output to `transcript_prefix`."""
    stem = extract_filename_stem(obj.key)
    job_name = build_transcription_job_name(stem)
    ctx.transcribe.start_transcription_job(
        TranscriptionJobName=job_name,
        LanguageCode="en-US",
        MediaFormat=detect_audio_format(obj.key),
        Media={"MediaFileUri": f"s3://{obj.bucket}/{obj.key}"},
        OutputBucketName=obj.bucket,
        OutputKey=build_transcript_output_key(ctx.transcript_prefix, job_name),
    )
    return {"kind": "transcribe_started", "key": obj.key, "job_name": job_name}


def publish_completed_transcript(obj: S3ObjectRef, ctx: IntakeContext) -> dict[str, Any] | None:
    """Read a finished Amazon Transcribe JSON artifact and publish its transcript to Kinesis."""
    transcript_doc = read_s3_json(ctx.s3, obj)
    transcript_text = extract_transcript_text(transcript_doc)
    if not transcript_text:
        return None

    stem = extract_filename_stem(obj.key)
    payload = publish_to_kinesis(
        ctx.kinesis,
        ctx.stream_name,
        feedback_text=transcript_text,
        channel="audio",
        customer_id=f"voice-{stem[:16]}",
        source_key=obj.key,
    )
    return {"kind": "transcribe_published", "key": obj.key, "feedback_id": payload["feedback_id"]}


def route_intake_object(obj: S3ObjectRef, ctx: IntakeContext) -> dict[str, Any] | None:
    """Dispatch an uploaded S3 object to the matching multimodal intake pipeline."""
    if is_scanned_form(obj.key):
        return process_scanned_form(obj, ctx)
    if is_audio_recording(obj.key):
        return start_audio_transcription(obj, ctx)
    if is_completed_transcript(obj.key, ctx.transcript_prefix):
        return publish_completed_transcript(obj, ctx)
    return None


def build_intake_context(
    *,
    s3_client: Any | None = None,
    textract_client: Any | None = None,
    transcribe_client: Any | None = None,
    kinesis_client: Any | None = None,
) -> IntakeContext:
    return IntakeContext(
        stream_name=os.environ["KINESIS_STREAM_NAME"],
        transcript_prefix=os.environ.get("TRANSCRIBE_PREFIX", DEFAULT_TRANSCRIPTS_PREFIX),
        s3=s3_client or boto3.client("s3"),
        textract=textract_client or boto3.client("textract"),
        transcribe=transcribe_client or boto3.client("transcribe"),
        kinesis=kinesis_client or boto3.client("kinesis"),
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    s3_client: Any | None = None,
    textract_client: Any | None = None,
    transcribe_client: Any | None = None,
    kinesis_client: Any | None = None,
) -> dict[str, Any]:
    intake_ctx = build_intake_context(
        s3_client=s3_client,
        textract_client=textract_client,
        transcribe_client=transcribe_client,
        kinesis_client=kinesis_client,
    )
    objects = [parse_s3_object_ref(record) for record in event.get("Records", [])]
    actions = [
        action for obj in objects if (action := route_intake_object(obj, intake_ctx)) is not None
    ]
    return {"statusCode": 200, "actions": actions}
