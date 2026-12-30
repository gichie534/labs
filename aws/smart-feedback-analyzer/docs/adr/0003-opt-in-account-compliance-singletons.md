# ADR 0003: Opt-In Account Compliance Singletons & Service-Agnostic CloudWatch Monitoring

## Status

Accepted

## Context

Topic 11 calls for CloudWatch observability (Lambda + SageMaker metrics), CloudTrail auditing,
QuickSight executive dashboards, AWS Config compliance rules, and Amazon GuardDuty threat detection.

Two structural risks arise when provisioning these in a disposable practice lab:
1. **Account/region singletons**: AWS permits only one GuardDuty detector and one AWS Config
   configuration recorder per account and region. Provisioning them unconditionally fails in shared
   accounts that already enable them — or destroys an existing security baseline on `task down`.
2. **Monitoring module coupling**: Hardcoding Lambda and SageMaker widgets/alarms inside a catalog
   module creates a non-reusable wrapper tightly coupled to one lab's topology.

## Decision

1. **Service-Agnostic `modules/aws/cloudwatch/monitoring`**: Mirror the repo's existing
   `modules/gcp/monitoring` pattern — the catalog module accepts generic `dashboards`,
   `metric_alarms`, `log_metric_alarms`, and `default_alarm_actions`, keeping all workload-specific
   Lambda, Kinesis, SageMaker, and `SmartFeedback/ML` metric definitions inside the lab's
   `infra/monitoring/terragrunt.hcl`.
2. **Terragrunt `1.2.4` `exclude {}` Blocks for Singletons**: Gate `infra/guardduty` and
   `infra/config-compliance` with `ENABLE_GUARDDUTY` and `ENABLE_AWS_CONFIG` (default `false`),
   excluding `["plan", "apply", "destroy"]` when disabled while keeping `validate` active so CI
   always validates both units.
3. **Zero-Cost Audit & Visualization Companions**:
   - `task audit` queries free 90-day CloudTrail Event History (Bedrock, Comprehend, SageMaker API
     calls) and reports read-only Config/GuardDuty regional posture regardless of flag settings.
   - `task report` uploads a ready-to-import QuickSight S3 manifest (`quicksight/manifest.json`)
     and renders a self-contained HTML executive dashboard locally (`reports/dashboard.html`) with
     zero QuickSight seat cost.

## Consequences

- Shared AWS sandbox accounts stay safe from singleton collisions and unintended baseline charges,
  while empty sandbox accounts can enable full Terraform-managed GuardDuty + Config in `.env`.
- `modules/aws/cloudwatch/monitoring` is immediately reusable across all future AWS labs.
