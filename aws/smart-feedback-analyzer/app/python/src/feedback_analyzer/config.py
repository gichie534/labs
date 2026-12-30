"""Runtime configuration loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LabConfig:
    region: str
    data_bucket: str
    lab_prefix: str
    bedrock_model_id: str
    bedrock_embed_model_id: str
    sagemaker_endpoint_mode: str
    sagemaker_training_instance: str
    sagemaker_realtime_instance: str
    enable_guardduty: bool
    enable_aws_config: bool
    sagemaker_processing_instance: str = "ml.t3.medium"

    @property
    def stream_name(self) -> str:
        return f"{self.lab_prefix}-stream"

    @property
    def glue_database(self) -> str:
        return f"{self.lab_prefix.replace('-', '_')}_analytics"

    @property
    def glue_job_name(self) -> str:
        return f"{self.lab_prefix}-clean-etl"

    @property
    def athena_workgroup(self) -> str:
        return f"{self.lab_prefix}-analytics"

    @property
    def model_package_group(self) -> str:
        return f"{self.lab_prefix}-sentiment-models"

    @property
    def feature_group_name(self) -> str:
        return f"{self.lab_prefix}-features"

    @property
    def endpoint_name(self) -> str:
        return f"{self.lab_prefix}-endpoint"

    @property
    def pipeline_name(self) -> str:
        return f"{self.lab_prefix}-retraining-pipeline"

    @property
    def lex_bot_name(self) -> str:
        return f"{self.lab_prefix}-assistant"

    @property
    def lex_fulfillment_lambda_name(self) -> str:
        return f"{self.lab_prefix}-lex-fulfillment"

    @property
    def sagemaker_role_name(self) -> str:
        return f"{self.model_package_group}-sagemaker-exec"

    @classmethod
    def from_env(cls) -> LabConfig:
        return cls(
            region=os.environ.get("AWS_REGION", "us-east-1"),
            data_bucket=os.environ.get("DATA_BUCKET", ""),
            lab_prefix=os.environ.get("LAB_PREFIX", "smart-feedback"),
            bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0"),
            bedrock_embed_model_id=os.environ.get(
                "BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"
            ),
            sagemaker_endpoint_mode=os.environ.get("SAGEMAKER_ENDPOINT_MODE", "serverless"),
            sagemaker_training_instance=os.environ.get(
                "SAGEMAKER_TRAINING_INSTANCE", "ml.g5.2xlarge"
            ),
            sagemaker_processing_instance=os.environ.get(
                "SAGEMAKER_PROCESSING_INSTANCE", "ml.t3.medium"
            ),
            sagemaker_realtime_instance=os.environ.get(
                "SAGEMAKER_REALTIME_INSTANCE", "ml.m5.large"
            ),
            enable_guardduty=os.environ.get("ENABLE_GUARDDUTY", "false").lower() == "true",
            enable_aws_config=os.environ.get("ENABLE_AWS_CONFIG", "false").lower() == "true",
        )


def repo_app_root() -> Path:
    return Path(__file__).resolve().parents[2]


def lab_root() -> Path:
    return Path(__file__).resolve().parents[4]
