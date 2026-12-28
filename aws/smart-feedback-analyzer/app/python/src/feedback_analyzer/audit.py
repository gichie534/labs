"""Topic 11: Compliance & API audit across CloudTrail Event History, AWS Config, and GuardDuty."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import boto3

from feedback_analyzer.config import LabConfig

AUDITED_EVENT_SOURCES = (
    "bedrock.amazonaws.com",
    "comprehend.amazonaws.com",
    "sagemaker.amazonaws.com",
)


def query_cloudtrail_ai_events(
    cfg: LabConfig,
    *,
    hours: int = 24,
    cloudtrail_client: Any | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Query built-in free CloudTrail Event History for Bedrock, Comprehend, and SageMaker calls."""
    ct = cloudtrail_client or boto3.client("cloudtrail", region_name=cfg.region)
    start_time = datetime.now(UTC) - timedelta(hours=hours)
    events_by_source: dict[str, list[dict[str, Any]]] = {}

    for src in AUDITED_EVENT_SOURCES:
        resp = ct.lookup_events(
            LookupAttributes=[{"AttributeKey": "EventSource", "AttributeValue": src}],
            StartTime=start_time,
            MaxResults=10,
        )
        events_by_source[src] = [
            {
                "event_name": ev.get("EventName"),
                "event_time": str(ev.get("EventTime")),
                "username": ev.get("Username"),
            }
            for ev in resp.get("Events", [])
        ]
    return events_by_source


def check_security_posture(
    cfg: LabConfig,
    *,
    config_client: Any | None = None,
    guardduty_client: Any | None = None,
) -> dict[str, Any]:
    """Read-only posture inspection of regional AWS Config recorders/rules and GuardDuty detectors."""
    cfg_cli = config_client or boto3.client("config", region_name=cfg.region)
    gd_cli = guardduty_client or boto3.client("guardduty", region_name=cfg.region)

    config_status: dict[str, Any] = {"enabled": False, "recorders": [], "rules": []}
    try:
        recorders = cfg_cli.describe_configuration_recorders().get("ConfigurationRecorders", [])
        statuses = cfg_cli.describe_configuration_recorder_status().get(
            "ConfigurationRecordersStatus", []
        )
        rules = cfg_cli.describe_config_rules().get("ConfigRules", [])
        config_status = {
            "enabled": any(s.get("recording") for s in statuses),
            "recorders": [r["name"] for r in recorders],
            "rules": [r["ConfigRuleName"] for r in rules],
        }
    except Exception as exc:
        config_status["error"] = str(exc)

    gd_status: dict[str, Any] = {"enabled": False, "detector_ids": []}
    try:
        detectors = gd_cli.list_detectors().get("DetectorIds", [])
        gd_status = {"enabled": len(detectors) > 0, "detector_ids": detectors}
    except Exception as exc:
        gd_status["error"] = str(exc)

    return {
        "region": cfg.region,
        "env_opt_in": {
            "ENABLE_AWS_CONFIG": cfg.enable_aws_config,
            "ENABLE_GUARDDUTY": cfg.enable_guardduty,
        },
        "aws_config": config_status,
        "guardduty": gd_status,
    }


def run_full_audit(
    cfg: LabConfig,
    *,
    cloudtrail_client: Any | None = None,
    config_client: Any | None = None,
    guardduty_client: Any | None = None,
) -> dict[str, Any]:
    return {
        "cloudtrail_ai_events_24h": query_cloudtrail_ai_events(
            cfg, cloudtrail_client=cloudtrail_client
        ),
        "security_posture": check_security_posture(
            cfg, config_client=config_client, guardduty_client=guardduty_client
        ),
    }
