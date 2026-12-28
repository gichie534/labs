# Topic 11 (Opt-in): Regional AWS Config recorder, delivery channel, and managed compliance rules.
# Excluded from plan/apply/destroy unless ENABLE_AWS_CONFIG=true in .env so shared accounts with an
# existing recorder are never disrupted. Validation always runs cleanly.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/config/compliance?ref=aws-config-compliance-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/config/compliance"
}

exclude {
  if      = !include.root.locals.enable_aws_config
  actions = ["plan", "apply", "destroy"]
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
    arn    = "arn:aws:s3:::mock-data-bucket"
  }
}

locals {
  prefix = include.root.locals.lab_prefix
}

inputs = {
  name                 = "${local.prefix}-config"
  delivery_bucket_name = dependency.data_lake.outputs.bucket
  delivery_bucket_arn  = dependency.data_lake.outputs.arn
  delivery_prefix      = "aws-config"
  record_all_supported = false
  resource_types = [
    "AWS::S3::Bucket",
    "AWS::Lambda::Function",
  ]

  managed_rules = {
    "${local.prefix}-s3-sse-enabled" = {
      description       = "Verifies S3 buckets enforce server-side encryption."
      source_identifier = "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"
      resource_types    = ["AWS::S3::Bucket"]
    }
    "${local.prefix}-s3-public-read-prohibited" = {
      description       = "Verifies S3 buckets block public read access."
      source_identifier = "S3_BUCKET_PUBLIC_READ_PROHIBITED"
      resource_types    = ["AWS::S3::Bucket"]
    }
  }

  tags = {
    Environment = "lab"
    Component   = "compliance"
  }
}
