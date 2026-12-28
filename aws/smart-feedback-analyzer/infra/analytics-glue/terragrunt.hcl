# Topic 1 & 2: AWS Glue Data Catalog database, external tables over raw/processed/curated/predictions
# prefixes, and a lightweight Glue Python Shell ETL job (0.0625 DPU) for cleaning, outlier flagging,
# normalization, and SageMaker Feature Store ingestion.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/glue/etl?ref=aws-glue-etl-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/glue/etl"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
    arn    = "arn:aws:s3:::mock-data-bucket"
  }
}

dependency "sagemaker_features" {
  config_path = "../sagemaker-features"

  mock_outputs = {
    name = "mock-features"
    arn  = "arn:aws:sagemaker:us-east-1:000000000000:feature-group/mock-features"
  }
}

locals {
  db_name = "${replace(include.root.locals.lab_prefix, "-", "_")}_analytics"
}

inputs = {
  database_name        = local.db_name
  database_description = "Sentilytics feedback lakehouse tables (raw, processed, curated, predictions)."
  s3_bucket_arns       = [dependency.data_lake.outputs.arn]

  tables = {
    raw_feedback = {
      description = "Raw customer feedback records archived by Firehose."
      location    = "s3://${dependency.data_lake.outputs.bucket}/raw/"
      columns = [
        { name = "customer_id", type = "string" },
        { name = "feedback", type = "string" },
        { name = "channel", type = "string" },
        { name = "timestamp", type = "string" },
      ]
    }

    processed_feedback = {
      description = "Comprehend-enriched feedback JSON records written by feedback-processor Lambda."
      location    = "s3://${dependency.data_lake.outputs.bucket}/processed/"
      columns = [
        { name = "feedback_id", type = "string" },
        { name = "customer_id", type = "string" },
        { name = "channel", type = "string" },
        { name = "timestamp", type = "string" },
        { name = "feedback", type = "string" },
        { name = "sentiment", type = "string" },
        { name = "positive_score", type = "double" },
        { name = "negative_score", type = "double" },
        { name = "neutral_score", type = "double" },
        { name = "key_phrases", type = "array<string>" },
        { name = "entities", type = "array<string>" },
      ]
    }

    predictions = {
      description = "Inference prediction logs emitted by SageMaker endpoint invocations."
      location    = "s3://${dependency.data_lake.outputs.bucket}/predictions/"
      columns = [
        { name = "prediction_id", type = "string" },
        { name = "timestamp", type = "string" },
        { name = "model_name", type = "string" },
        { name = "predicted_label", type = "int" },
        { name = "probability", type = "double" },
        { name = "feedback_length", type = "double" },
      ]
    }
  }

  additional_inline_policies = {
    feature-store-put = jsonencode({
      Version = "2012-10-17"
      Statement = [
        {
          Effect   = "Allow"
          Action   = ["sagemaker:PutRecord"]
          Resource = dependency.sagemaker_features.outputs.arn
        }
      ]
    })
  }

  job = {
    name            = "${include.root.locals.lab_prefix}-clean-etl"
    description     = "Imputes missing values, flags IQR outliers, normalizes features, writes curated CSV, and ingests into Feature Store."
    script_location = "s3://${dependency.data_lake.outputs.bucket}/scripts/glue_clean_etl.py"
    command_name    = "pythonshell"
    python_version  = "3.9"
    glue_version    = "3.0"
    max_capacity    = 0.0625
    timeout         = 15
    default_arguments = {
      "--DATA_BUCKET"        = dependency.data_lake.outputs.bucket
      "--INPUT_PREFIX"       = "processed/"
      "--OUTPUT_PREFIX"      = "curated/"
      "--FEATURE_GROUP_NAME" = dependency.sagemaker_features.outputs.name
    }
  }

  tags = {
    Environment = "lab"
    Component   = "analytics-etl"
  }
}
