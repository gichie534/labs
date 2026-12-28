# ADR 0001: 11-Topic Architecture, OpenTofu Toolchain & 2026 AWS Service Deprecations

## Status

Accepted

## Context

The Sentilytics Smart Feedback Analyzer capstone spans 11 AWS ML, MLOps, and GenAI syllabus areas.
Several tools and services referenced in the original course materials either conflict with our
version-pinned IaC conventions (imperative CLI setup, hardcoded bucket names, wildcard IAM) or were
deprecated / closed to new AWS customers between 2024 and July 2026:

1. **Amazon SageMaker Clarify, Model Monitor, and Debugger** were placed into maintenance mode and
   closed to new AWS customers on **July 30, 2026**.
2. **Amazon Forecast** was closed to new customers on **July 29, 2024**.
3. **`anthropic.claude-v2`** and the legacy Bedrock Completions API (`prompt`/`max_tokens_to_sample`)
   are retired.
4. The starter `feedback_processor.py` expected SQS `record["body"]` while `firehose_config.json`
   used `DirectPut`, leaving Kinesis Data Stream disconnected from Firehose and Lambda.

## Decision

1. **OpenTofu `1.13.13` + Terragrunt `1.2.4` via `tenv`**: Pin `.opentofu-version` and
   `.terragrunt-version` at the lab root, enforce `terraform_binary = "tofu"` in `root.hcl`, and use
   S3-native state locking (`use_lockfile = true`).
2. **Service-Grouped Catalog Modules**: Place all 10 new reusable AWS modules under
   `infrastructure-catalog/modules/aws/<service>/<concern>/` and wire them via local relative paths
   pending live sandbox Terratests and semantic git tags.
3. **Kinesis Data Stream Fan-Out**: Route both direct JSON producers and multimodal intake
   (Textract for scanned forms, Transcribe for audio) into a single Kinesis Data Stream fanning out
   to Firehose (`raw/`) and `feedback-processor` Lambda (Comprehend → `processed/`).
4. **Official 2026 Service Replacements**:
   - Replace **SageMaker Clarify** with open-source **`shap`** LinearExplainer attributions + group
     fairness metrics (`CI`, `DPD`, `DI` across `channel`) inside standard SageMaker Pipeline
     evaluation steps, publishing metrics to CloudWatch (`Sentilytics/ML`).
   - Replace **SageMaker Model Monitor / Debugger** with statistical **PSI & Kolmogorov-Smirnov**
     drift detection over S3 prediction logs published to CloudWatch.
   - Replace **Amazon Forecast** with a SageMaker SKLearn time-series complaint forecaster.
   - Replace **`claude-v2`** with the model-agnostic **Bedrock Converse API** (`us.amazon.nova-lite-v1:0`
     default) and **Titan Text Embeddings v2 + `faiss-cpu`** persisted to S3 (avoiding OpenSearch
     Serverless OCU minimums).
   - Use **Glue Python Shell (`0.0625 DPU`) + Athena (1 GiB scan cap)** instead of always-on EMR or
     Redshift clusters, while benchmarking against Lake Formation and Redshift Serverless.

## Consequences

- Every single syllabus capability runs cleanly in a brand-new 2026 AWS account with near-zero idle
  cost and zero reliance on deprecated AWS APIs.
- All Python dependencies and unit tests are reproducible via `uv` (`pyproject.toml` + `uv.lock`).
