"""Cost-free unit tests for Topics 1, 5, 6, 7, 9, and 11 (Prompts, Bedrock, FAISS RAG, Reporting, Audit)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import numpy as np

from feedback_analyzer.analytics_compare import analytics_comparison_matrix
from feedback_analyzer.audit import run_full_audit
from feedback_analyzer.config import LabConfig
from feedback_analyzer.genai.bedrock_service import (
    evaluate_zero_vs_few_shot,
    summarize_feedback_and_draft_replies,
)
from feedback_analyzer.genai.lex_polly_client import (
    ensure_lex_locale_ready,
    render_sample_feedback_form_png,
)
from feedback_analyzer.genai.prompts import (
    ClassificationOutput,
    build_classification_prompt,
    extract_json_object,
)
from feedback_analyzer.genai.rag_faiss import (
    build_faiss_index,
    fine_tuning_vs_rag_matrix,
    search_faiss_index,
)
from feedback_analyzer.reporting import build_quicksight_manifest, render_executive_html


def _cfg() -> LabConfig:
    return LabConfig(
        region="us-east-1",
        data_bucket="demo-bucket",
        lab_prefix="smart-feedback",
        bedrock_model_id="us.amazon.nova-lite-v1:0",
        bedrock_embed_model_id="amazon.titan-embed-text-v2:0",
        sagemaker_endpoint_mode="serverless",
        sagemaker_training_instance="ml.m5.large",
        sagemaker_realtime_instance="ml.m5.large",
        enable_guardduty=False,
        enable_aws_config=False,
    )


def test_prompts_and_bedrock_summary_schema():
    p_few = build_classification_prompt("Shipping was late", few_shot=True)
    p_zero = build_classification_prompt("Shipping was late", few_shot=False)
    assert "Examples:" in p_few
    assert "Examples:" not in p_zero

    obj = extract_json_object(
        '```json\n{"sentiment": "NEGATIVE", "category": "shipping", "urgency": "high", "rationale": "Delayed order"}\n```'
    )
    parsed = ClassificationOutput.model_validate(obj)
    assert parsed.category == "shipping"

    bedrock = MagicMock()
    bedrock.converse.return_value = {
        "output": {
            "message": {
                "content": [
                    {
                        "text": json.dumps(
                            {
                                "executive_summary": "Shipping delays drove negative sentiment.",
                                "top_issues": ["Shipping delays"],
                                "recommended_actions": ["Issue $15 delay credits"],
                                "email_replies": [
                                    {
                                        "issue_theme": "Shipping delays",
                                        "subject": "Your delivery update",
                                        "body": "We apologize and applied a $15 credit.",
                                    }
                                ],
                            }
                        )
                    }
                ]
            }
        }
    }
    s3 = MagicMock()
    res = summarize_feedback_and_draft_replies(
        _cfg(),
        feedback_list=["Shipping was two days late."],
        s3_client=s3,
        bedrock_client=bedrock,
    )
    assert res["schema_valid"] is True
    assert res["top_issues"] == ["Shipping delays"]
    s3.put_object.assert_called_once()


def test_prompt_eval_harness():
    bedrock = MagicMock()
    bedrock.converse.side_effect = [
        {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '{"sentiment":"NEGATIVE","category":"dashboard","urgency":"high","rationale":"UI freeze"}'
                        }
                    ]
                }
            }
        },
        {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '{"sentiment":"POSITIVE","category":"shipping","urgency":"low","rationale":"Early delivery"}'
                        }
                    ]
                }
            }
        },
        {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '{"sentiment":"NEGATIVE","category":"billing","urgency":"high","rationale":"Duplicate invoice"}'
                        }
                    ]
                }
            }
        },
        {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '{"sentiment":"POSITIVE","category":"support","urgency":"low","rationale":"Fast reply"}'
                        }
                    ]
                }
            }
        },
    ] * 2

    ev = evaluate_zero_vs_few_shot(_cfg(), bedrock_client=bedrock)
    assert ev["results"]["few_shot"]["schema_valid_rate"] == 1.0
    assert ev["results"]["few_shot"]["sentiment_accuracy"] == 1.0


def test_faiss_vector_search_and_fm_matrix():
    vecs = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    meta = [
        {"id": "faq-shipping", "question": "Shipping?"},
        {"id": "faq-refunds", "question": "Refunds?"},
        {"id": "faq-billing", "question": "Billing?"},
    ]
    index = build_faiss_index(vecs)
    hits = search_faiss_index(index, np.array([0.05, 0.99, 0.0], dtype=np.float32), meta, top_k=2)
    assert hits[0]["id"] == "faq-refunds"
    assert hits[0]["similarity"] > 0.95
    assert len(fine_tuning_vs_rag_matrix()) == 4
    assert len(analytics_comparison_matrix()) == 3


def test_multimodal_png_reporting_and_audit():
    png = render_sample_feedback_form_png()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")

    manifest = build_quicksight_manifest("demo-bucket")
    assert manifest["fileLocations"][0]["URIPrefixes"] == ["s3://demo-bucket/processed/"]

    html_doc = render_executive_html(
        processed_records=[
            {
                "timestamp": "2026-12-26T10:00:00Z",
                "sentiment": "NEGATIVE",
                "key_phrases": ["slow dashboard"],
            },
            {
                "timestamp": "2026-12-26T11:00:00Z",
                "sentiment": "POSITIVE",
                "key_phrases": ["great quality"],
            },
        ],
        summary={"executive_summary": "Mixed week.", "top_issues": ["Dashboard speed"]},
        forecast={
            "forecast": [{"date": "2026-12-27", "predicted_complaints": 22.5, "spike_alert": False}]
        },
        fairness={
            "demographic_parity_diff_dpd": 0.02,
            "disparate_impact_di": 0.98,
            "shap_mean_abs_importance": {"comprehend_negative_score": 1.42},
        },
        drift={"psi": 0.04, "drift_severity": "NONE"},
    )
    assert "Smart Feedback Analyzer" in html_doc
    assert "slow dashboard" in html_doc
    assert "22.5" in html_doc

    ct = MagicMock()
    ct.lookup_events.return_value = {
        "Events": [{"EventName": "InvokeModel", "EventTime": "2026-12-26", "Username": "dev"}]
    }
    cfg_cli = MagicMock()
    cfg_cli.describe_configuration_recorders.return_value = {"ConfigurationRecorders": []}
    cfg_cli.describe_configuration_recorder_status.return_value = {
        "ConfigurationRecordersStatus": []
    }
    cfg_cli.describe_config_rules.return_value = {"ConfigRules": []}
    gd = MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": []}

    audit = run_full_audit(_cfg(), cloudtrail_client=ct, config_client=cfg_cli, guardduty_client=gd)
    assert len(audit["cloudtrail_ai_events_24h"]["bedrock.amazonaws.com"]) == 1
    assert audit["security_posture"]["guardduty"]["enabled"] is False


def test_ensure_lex_locale_ready_attaches_lambda_and_builds():
    lex_models = MagicMock()
    lex_models.describe_bot_alias.return_value = {
        "botAliasName": "TestBotAlias",
        "botVersion": "DRAFT",
        "botAliasLocaleSettings": {"en_US": {"enabled": True}},
    }
    lex_models.describe_bot_locale.side_effect = [
        {"botLocaleStatus": "NotBuilt"},
        {"botLocaleStatus": "Built"},
    ]
    lam = MagicMock()
    lam.get_function.return_value = {
        "Configuration": {
            "FunctionArn": "arn:aws:lambda:us-east-1:123456789012:function:smart-feedback-lex-fulfillment"
        }
    }

    res = ensure_lex_locale_ready(
        _cfg(),
        "BOT123",
        lex_models_client=lex_models,
        lambda_client=lam,
        poll_interval_seconds=0.0,
    )
    assert res == {"locale_status": "Built", "lambda_attached": True}
    lex_models.update_bot_alias.assert_called_once()
    lex_models.build_bot_locale.assert_called_once_with(
        botId="BOT123", botVersion="DRAFT", localeId="en_US"
    )
