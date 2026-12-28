# Topic 3, 4 & 10: SageMaker execution IAM role (scoped to data-lake S3, Feature Store, Pipelines,
# and CloudWatch) plus the `SentimentModels` Model Package Group.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/sagemaker/model-registry?ref=aws-sagemaker-model-registry-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/sagemaker/model-registry"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    arn = "arn:aws:s3:::mock-data-bucket"
  }
}

inputs = {
  name                        = "${include.root.locals.lab_prefix}-sentiment-models"
  description                 = "Versioned sentiment classifiers and complaint volume forecasters for Sentilytics."
  s3_bucket_arns              = [dependency.data_lake.outputs.arn]
  enable_feature_store_access = true

  tags = {
    Environment = "lab"
    Component   = "sagemaker-mlops"
  }
}
