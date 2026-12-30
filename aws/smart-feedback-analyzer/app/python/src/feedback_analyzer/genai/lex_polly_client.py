"""Topic 8 & 9: Amazon Lex V2 chat client, Amazon Polly voice synthesis, and multimodal generators."""

from __future__ import annotations

import io
import time
import uuid
from pathlib import Path
from typing import Any

import boto3
from PIL import Image, ImageDraw

from feedback_analyzer.config import LabConfig, lab_root


def render_sample_feedback_form_png(text_lines: list[str] | None = None) -> bytes:
    """Render a clean scanned-paper feedback form PNG for Amazon Textract OCR testing."""
    lines = text_lines or [
        "CUSTOMER FEEDBACK FORM",
        "Customer ID: CUST-FORM-901",
        "Channel: Paper Mail-In",
        "Rating: 2 / 5",
        "Comments: The new dashboard UI is slow when loading quarterly charts,",
        "and express shipping arrived two days late.",
    ]
    img = Image.new("RGB", (900, 320), color=(252, 252, 250))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(15, 15), (885, 305)], outline=(40, 40, 40), width=2)
    y = 40
    for line in lines:
        draw.text((35, y), line, fill=(20, 20, 20))
        y += 40

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def synthesize_polly_mp3(
    text: str,
    *,
    region: str = "us-east-1",
    voice_id: str = "Joanna",
    polly_client: Any | None = None,
) -> bytes:
    """Synthesize spoken MP3 audio using Amazon Polly neural engine."""
    polly = polly_client or boto3.client("polly", region_name=region)
    resp = polly.synthesize_speech(
        Text=text,
        OutputFormat="mp3",
        VoiceId=voice_id,
        Engine="neural",
    )
    return resp["AudioStream"].read()


def ingest_multimodal_samples(
    cfg: LabConfig,
    *,
    s3_client: Any | None = None,
    polly_client: Any | None = None,
) -> dict[str, str]:
    """Generate and upload both a scanned form PNG (`intake/forms/`) and a Polly voice complaint
    MP3 (`intake/audio/`) to trigger the Textract + Transcribe intake Lambda end-to-end."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)
    run_tag = uuid.uuid4().hex[:8]

    form_key = f"intake/forms/sample-form-{run_tag}.png"
    form_png = render_sample_feedback_form_png()
    s3.put_object(Bucket=cfg.data_bucket, Key=form_key, Body=form_png, ContentType="image/png")

    audio_key = f"intake/audio/sample-voice-{run_tag}.mp3"
    voice_mp3 = synthesize_polly_mp3(
        "Hello customer support, I love the product quality, but my express shipment was "
        "delayed by three days and I need an update.",
        region=cfg.region,
        polly_client=polly_client,
    )
    s3.put_object(Bucket=cfg.data_bucket, Key=audio_key, Body=voice_mp3, ContentType="audio/mpeg")

    return {
        "form_s3_uri": f"s3://{cfg.data_bucket}/{form_key}",
        "audio_s3_uri": f"s3://{cfg.data_bucket}/{audio_key}",
    }


def ensure_lex_locale_ready(
    cfg: LabConfig,
    bot_id: str,
    *,
    bot_alias_id: str = "TSTALIASID",
    locale_id: str = "en_US",
    lex_models_client: Any | None = None,
    lambda_client: Any | None = None,
    poll_interval_seconds: float = 3.0,
    max_polls: int = 40,
) -> dict[str, Any]:
    """Attach the fulfillment Lambda to the test alias (if missing) and build the DRAFT locale.

    OpenTofu/Terraform creates `aws_lexv2models_bot`, `bot_locale`, and `intent` resources in
    `NotBuilt` state and does not bind the Lambda code hook onto `TSTALIASID`. Lex V2 rejects
    `RecognizeText` with `ResourceNotFoundException` until the locale reaches `Built`.
    """
    lex_models = lex_models_client or boto3.client("lexv2-models", region_name=cfg.region)
    lam = lambda_client or boto3.client("lambda", region_name=cfg.region)

    alias = lex_models.describe_bot_alias(botId=bot_id, botAliasId=bot_alias_id)
    locale_settings = dict(alias.get("botAliasLocaleSettings") or {})
    cur_locale = dict(locale_settings.get(locale_id) or {"enabled": True})
    lambda_attached = bool((cur_locale.get("codeHookSpecification") or {}).get("lambdaCodeHook"))

    if not lambda_attached:
        fn_arn = lam.get_function(FunctionName=cfg.lex_fulfillment_lambda_name)["Configuration"][
            "FunctionArn"
        ]
        cur_locale["enabled"] = True
        cur_locale["codeHookSpecification"] = {
            "lambdaCodeHook": {"lambdaARN": fn_arn, "codeHookInterfaceVersion": "1.0"}
        }
        locale_settings[locale_id] = cur_locale
        lex_models.update_bot_alias(
            botId=bot_id,
            botAliasId=bot_alias_id,
            botAliasName=alias["botAliasName"],
            botVersion=alias.get("botVersion", "DRAFT"),
            botAliasLocaleSettings=locale_settings,
        )
        lambda_attached = True

    locale = lex_models.describe_bot_locale(botId=bot_id, botVersion="DRAFT", localeId=locale_id)
    status = locale.get("botLocaleStatus", "NotBuilt")
    if status != "Built":
        if status in {"NotBuilt", "ReadyExpressTesting", "Failed"}:
            lex_models.build_bot_locale(botId=bot_id, botVersion="DRAFT", localeId=locale_id)
        for _ in range(max_polls):
            time.sleep(poll_interval_seconds)
            locale = lex_models.describe_bot_locale(
                botId=bot_id, botVersion="DRAFT", localeId=locale_id
            )
            status = locale.get("botLocaleStatus", "")
            if status == "Built":
                break
            if status == "Failed":
                reasons = locale.get("failureReasons") or ["unknown failure"]
                raise RuntimeError(f"Lex V2 locale '{locale_id}' build failed: {reasons}")
        if status != "Built":
            raise RuntimeError(
                f"Lex V2 locale '{locale_id}' did not reach Built status (last={status})."
            )

    return {"locale_status": status, "lambda_attached": lambda_attached}


def chat_with_lex_and_polly(
    cfg: LabConfig,
    user_text: str,
    *,
    bot_id: str | None = None,
    bot_alias_id: str = "TSTALIASID",
    lex_models_client: Any | None = None,
    lex_runtime_client: Any | None = None,
    lambda_client: Any | None = None,
    polly_client: Any | None = None,
) -> dict[str, Any]:
    """Send text to Amazon Lex V2 (`recognize_text`) and save spoken Amazon Polly MP3 reply."""
    lex_models = lex_models_client or boto3.client("lexv2-models", region_name=cfg.region)
    lex_rt = lex_runtime_client or boto3.client("lexv2-runtime", region_name=cfg.region)

    resolved_bot_id = bot_id
    if not resolved_bot_id:
        bots = lex_models.list_bots().get("botSummaries", [])
        match = next((b for b in bots if b["botName"] == cfg.lex_bot_name), None)
        if not match:
            raise RuntimeError(f"Lex V2 bot '{cfg.lex_bot_name}' not found — run `task up` first.")
        resolved_bot_id = match["botId"]

    ensure_lex_locale_ready(
        cfg,
        resolved_bot_id,
        bot_alias_id=bot_alias_id,
        locale_id="en_US",
        lex_models_client=lex_models,
        lambda_client=lambda_client,
    )

    resp = lex_rt.recognize_text(
        botId=resolved_bot_id,
        botAliasId=bot_alias_id,
        localeId="en_US",
        sessionId=f"session-{uuid.uuid4().hex[:8]}",
        text=user_text,
    )
    messages = [m.get("content", "") for m in resp.get("messages", [])]
    reply = " ".join(m for m in messages if m).strip() or "No message returned from Lex."

    out_audio: Path = lab_root() / "build" / "bot_reply.mp3"
    out_audio.parent.mkdir(parents=True, exist_ok=True)
    mp3_bytes = synthesize_polly_mp3(reply, region=cfg.region, polly_client=polly_client)
    out_audio.write_bytes(mp3_bytes)

    return {
        "bot_id": resolved_bot_id,
        "intent": resp.get("sessionState", {}).get("intent", {}).get("name"),
        "reply": reply,
        "audio_path": str(out_audio),
    }
