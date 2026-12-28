# aws/smart-feedback-analyzer

Self-contained, OpenTofu (`1.13.13`) + Terragrunt (`1.2.4`) + `uv`-managed Python lab implementing
the full 11-topic **Sentilytics Smart Feedback Analyzer** ML, MLOps, and GenAI capstone on AWS —
from streaming and multimodal ingestion (Kinesis, Firehose, Lambda, Comprehend, Textract,
Transcribe) through serverless analytics and ETL (Glue, Athena, SageMaker Feature Store),
classification/forecasting/SHAP fairness/drift (SageMaker Pipelines, Model Registry, Serverless &
Multi-Model Endpoints), generative AI (Bedrock Converse, few-shot prompts, Titan v2 + FAISS RAG,
Amazon Lex V2 + Polly), and observability/compliance (CloudWatch, QuickSight manifest + HTML
dashboard, CloudTrail, opt-in AWS Config & GuardDuty).

## Architecture

```text
Text JSON (`task produce`) ─────────────────────────────────────────┐
Scanned Form PNG + Polly Audio (`task ingest-multimodal`)           ▼
  └─► S3 intake/ ─► multimodal-intake Lambda (Textract / Transcribe) ─► Kinesis Data Stream
                                                                         ├──► Firehose (60s) ─► S3 raw/
                                                                         └──► feedback-processor Lambda
                                                                               (Comprehend Sentiment/Entities/KeyPhrases)
                                                                                 └─► S3 processed/ (+ SNS spike alert)
                                                                                      │
     ┌───────────────────────────────┬────────────────────────────────────────────────┼────────────────────────────┐
     ▼                               ▼                                                ▼                            ▼
Glue Catalog + Athena         Glue ETL + Feature Store                     SageMaker ML & MLOps             Bedrock + FAISS + Lex/Polly
- Serverless SQL ($5/TB)      - Impute, IQR outliers, normalize            - Classifier (P/R/F1)            - Converse API weekly summary
- Compare vs Redshift /       - Offline S3 Feature Group                   - Forecaster (MAE/RMSE)          - Few-shot prompt eval
  Lake Formation                (`feedback-features`)                      - SHAP + Fairness (DPD/DI/CI)    - Titan v2 + FAISS FAQ RAG
                                                                           - Pipeline -> Model Registry     - Lex V2 + Polly voice bot
                                                                           - Serverless / MME + PSI drift
     └───────────────────────────────┴────────────────────────────────────────────────┴────────────────────────────┘
                                                                                      ▼
                     CloudWatch Dashboard/Alarms -> SNS  |  QuickSight manifest + HTML report  |  CloudTrail + Opt-in Config/GuardDuty
```

## 11-Topic Syllabus Coverage

| Topic | Syllabus Area | Task Command(s) | Key AWS Services / Implementation |
| :---: | :--- | :--- | :--- |
| 1 | Data Storage & Ingestion | `task produce`, `task compare-analytics` | Kinesis Data Stream, Firehose (`raw/`), S3, Glue Catalog + Athena vs Lake Formation / Redshift comparison |
| 2 | Data Analysis & Processing | `task etl` | Glue Python Shell ETL (`0.0625 DPU`: impute, IQR outliers, normalize) + SageMaker Feature Store |
| 3 | ML Fundamentals | `task train`, `task notebook` | SKLearn `1.2-1` Binary Classifier (P/R/F1/AUC) + Complaint Forecaster (MAE/RMSE/MAPE) + `notebooks/sagemaker_train.ipynb` |
| 4 | Evaluation & Deployment | `task deploy-model`, `task predict`, `task check-drift` | Serverless (`$0` idle) or Multi-Model Endpoint + `DataCaptureConfig`; PSI & KS drift → CloudWatch |
| 5 | Generative AI | `task summarize` | Amazon Bedrock Converse API (`us.amazon.nova-lite-v1:0`) weekly summary + top-3 complaint email replies |
| 6 | Foundation Models | `task build-rag`, `task ask-faq`, `task compare-fm` | Bedrock Titan Text Embeddings v2 + `faiss-cpu` S3 vector index + Fine-Tuning vs RAG matrix |
| 7 | Prompt Engineering | `task eval-prompts
task open-studio       # opens 1-click SageMaker Studio URL (requires ENABLE_SAGEMAKER_STUDIO=true)` | Versioned zero-shot vs few-shot prompts (summarize, classify, recommend) with Pydantic JSON validation |
| 8 | AWS GenAI Services | `task chat-bot` | Amazon Lex V2 (`SentilyticsAssistant`) + Amazon Polly neural voice (`Joanna`) + Bedrock fulfillment Lambda |
| 9 | Managed AI Services | `task produce`, `task ingest-multimodal` | Comprehend (sentiment, entities, key phrases), Textract (scanned forms), Transcribe (audio) |
| 10 | SageMaker & MLOps | `task mlops-pipeline` | SageMaker Pipeline (Train → Evaluate + open-source **SHAP & fairness** → Condition Gate → Model Registry) |
| 11 | Monitoring & Compliance | `task report`, `task audit` | CloudWatch Dashboard/Alarms, QuickSight S3 manifest + local HTML dashboard, CloudTrail Event History, opt-in Config & GuardDuty |

## Quickstart

Run all commands from inside `labs/aws/smart-feedback-analyzer/`:

```bash
# 1. Initialize .env and fill in TF_STATE_BUCKET and DATA_BUCKET
task init-env

# 2. Cost-free verification gate ($0 cloud cost)
task build
task test
task fmt
task lint
task validate
task plan

# 3. Provision infrastructure (bootstrap S3 state bucket once)
task state-bootstrap
task up

# 4. Run the full 11-topic workflow (or individual topic tasks)
task e2e
task ingest-multimodal
task mlops-pipeline
task eval-prompts
task open-studio       # opens 1-click SageMaker Studio URL (requires ENABLE_SAGEMAKER_STUDIO=true)
task ask-faq QUESTION="What is your refund policy?"
task chat-bot TEXT="How is shipping performing this week?"

# 5. Tear down everything cleanly (deletes SDK-managed SageMaker endpoints/pipelines first)
task down
```

## Pinned Catalog Modules & Release TODOs

### Already Pinned (`?ref=` git tags)
- `modules/aws/s3-bucket` — `aws-s3-bucket-v0.3.0` (`infra/data-lake`)
- `modules/aws/sns-topic` — `aws-sns-topic-v0.1.0` (`infra/alerts`)
- `modules/aws/kinesis-stream` — `aws-kinesis-stream-v0.1.0` (`infra/stream`)
- `modules/aws/kinesis-firehose` — `aws-kinesis-firehose-v0.1.0` (`infra/delivery`)
- `modules/aws/lambda` — `aws-lambda-v0.3.0` (`infra/processor-lambda`, `infra/intake-lambda`, `infra/lex-lambda`)
- `modules/aws/vpc` — `aws-vpc-v0.1.0` (`infra/studio-vpc`, opt-in when `ENABLE_SAGEMAKER_STUDIO=true`)

### New Service-Grouped Catalog Modules (Local Paths — TODO Release After Terratest)
> These 10 modules live in `infrastructure-catalog/modules/aws/<service>/<concern>/` and pass `task check`. Once you run live sandbox Terratest (`task test MODULE=aws/<service>/<concern>`) and tag/push in `infrastructure-catalog`, switch each unit's `source` from `${get_repo_root()}/../infrastructure-catalog//...` to the pinned `?ref=` tag below:

| Unit | Catalog Path | Target Tag (`TODO(release)`) |
| :--- | :--- | :--- |
| `infra/processor-trigger` | `modules/aws/lambda/event-source-mapping` | `aws-lambda-event-source-mapping-v0.1.0` |
| `infra/intake-notifications` | `modules/aws/s3/bucket-notifications` | `aws-s3-bucket-notifications-v0.1.0` |
| `infra/analytics-glue` | `modules/aws/glue/etl` | `aws-glue-etl-v0.1.0` |
| `infra/analytics-athena` | `modules/aws/athena/workgroup` | `aws-athena-workgroup-v0.1.0` |
| `infra/sagemaker-registry` | `modules/aws/sagemaker/model-registry` | `aws-sagemaker-model-registry-v0.1.0` |
| `infra/sagemaker-features` | `modules/aws/sagemaker/feature-group` | `aws-sagemaker-feature-group-v0.1.0` |
| `infra/sagemaker-studio` | `modules/aws/sagemaker/studio-domain` | `aws-sagemaker-studio-domain-v0.1.0` |
| `infra/lex-bot` | `modules/aws/lex/v2-bot` | `aws-lex-v2-bot-v0.1.0` |
| `infra/monitoring` | `modules/aws/cloudwatch/monitoring` | `aws-cloudwatch-monitoring-v0.1.0` |
| `infra/guardduty` | `modules/aws/guardduty/detector` | `aws-guardduty-detector-v0.1.0` |
| `infra/config-compliance` | `modules/aws/config/compliance` | `aws-config-compliance-v0.1.0` |

## Cost Profile

- `fmt`, `validate`, `lint`, `plan`, `build`, `test`: **\$0**.
- `up` (idle): ~\$0.015/hr (1 Kinesis shard ≈ \$0.36/day); S3, Firehose, Lambda, Glue Catalog, Athena, SageMaker Feature Store (offline-only), Lex V2, Polly, and Serverless Inference are **\$0 idle**.
- `SAGEMAKER_ENDPOINT_MODE=multi-model-realtime` provisions 1× `ml.m5.large` (~\$0.115/hr) while deployed — always run `task destroy-model` or `task down`.
- `ENABLE_GUARDDUTY` and `ENABLE_AWS_CONFIG` default to `false` to prevent singleton conflicts and baseline charges in shared accounts.

## Architecture Decision Records

- [ADR 0001: 11-Topic Architecture, OpenTofu Toolchain & 2026 AWS Service Deprecations](docs/adr/0001-eleven-topic-architecture-and-2026-deprecations.md)
- [ADR 0002: SageMaker Serverless vs Multi-Model Endpoint & Safe Teardown](docs/adr/0002-sagemaker-serverless-vs-mme-and-teardown.md)
- [ADR 0003: Opt-In Account Compliance Singletons & Service-Agnostic CloudWatch Monitoring](docs/adr/0003-opt-in-account-compliance-singletons.md)
