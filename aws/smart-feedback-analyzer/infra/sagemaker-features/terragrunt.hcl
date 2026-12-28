# Topic 2: Amazon SageMaker Feature Store group holding normalized, outlier-checked feedback
# features in an S3 offline store (with automatic Glue Data Catalog registration).

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/sagemaker/feature-group?ref=aws-sagemaker-feature-group-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/sagemaker/feature-group"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
  }
}

dependency "sagemaker_registry" {
  config_path = "../sagemaker-registry"

  mock_outputs = {
    execution_role_arn = "arn:aws:iam::000000000000:role/mock-sagemaker-exec"
  }
}

inputs = {
  name                           = "${include.root.locals.lab_prefix}-features"
  description                    = "Engineered Sentilytics customer feedback features for training and drift baselines."
  role_arn                       = dependency.sagemaker_registry.outputs.execution_role_arn
  record_identifier_feature_name = "feedback_id"
  event_time_feature_name        = "event_time"
  offline_store_s3_uri           = "s3://${dependency.data_lake.outputs.bucket}/feature-store/"
  enable_online_store            = false

  features = [
    { name = "feedback_id", type = "String" },
    { name = "event_time", type = "String" },
    { name = "feedback_length_norm", type = "Fractional" },
    { name = "contains_positive_words", type = "Integral" },
    { name = "contains_negative_words", type = "Integral" },
    { name = "channel_web", type = "Integral" },
    { name = "channel_email", type = "Integral" },
    { name = "comprehend_negative_score", type = "Fractional" },
    { name = "is_outlier", type = "Integral" },
    { name = "label", type = "Integral" },
  ]

  tags = {
    Environment = "lab"
    Component   = "feature-store"
  }
}
