# ADR 0002: SageMaker Serverless vs Multi-Model Endpoint & Safe Teardown

## Status

Accepted

## Context

Topic 3 and Topic 4 require training both a binary sentiment classifier and a complaint-volume
forecaster, registering versioned models in SageMaker Model Registry, supporting an interactive
training notebook alongside reproducible automation, and demonstrating both inference deployment
and Multi-Model Endpoint (MME) + prediction logging.

Two operational constraints apply:
1. Real-time SageMaker endpoints (`ml.m5.large` ≈ \$0.115/hr) are billed continuously when idle, and
   AWS SageMaker Serverless Inference does not natively support `Mode = "MultiModel"` or
   `DataCaptureConfig`.
2. Endpoints and SageMaker Pipelines created dynamically by SDK/CLI workflows are outside OpenTofu
   state; if `task down` runs `terragrunt run --all destroy` directly, orphaned endpoints continue
   billing or block IAM role deletion.

## Decision

1. **Dual-Mode Endpoint Deployment (`SAGEMAKER_ENDPOINT_MODE`)**:
   - **`serverless` (default)**: Deploys `sentiment-classifier.tar.gz` to SageMaker Serverless
     Inference (`2048 MB`, `MaxConcurrency = 2`, \$0 idle) and logs all predictions to
     `s3://<DATA_BUCKET>/predictions/` for PSI/KS drift analysis.
   - **`multi-model-realtime` (opt-in)**: Deploys a single `ml.m5.large` Multi-Model Endpoint
     pointing at `s3://<DATA_BUCKET>/models/mme/` (serving both `sentiment-classifier.tar.gz` and
     `complaint-forecaster.tar.gz` via `TargetModel`) with 100% `DataCaptureConfig` enabled.
2. **CLI + Interactive Notebook Companion (Alt B)**:
   - Automate training, SHAP/fairness evaluation, and Model Registry registration via `task train`
     and `task mlops-pipeline`, and ship `notebooks/sagemaker_train.ipynb` calling the exact same
     tested library modules.
3. **Guaranteed Teardown Hook in `Taskfile.yml`**:
   - `task down` always executes `feedback-analyzer cleanup-sagemaker` (idempotently deleting any
     active endpoint, endpoint configs, models, and pipeline) *before* running
     `terragrunt run --all destroy`.

## Consequences

- Default workflows stay \$0 idle while preserving full hands-on access to Multi-Model Endpoints and
  `DataCaptureConfig` via one `.env` variable.
- `task down` reliably leaves zero orphaned SageMaker billing resources.
