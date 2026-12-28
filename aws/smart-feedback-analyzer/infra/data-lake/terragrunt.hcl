# Central S3 data lake bucket holding raw Firehose archives, Comprehend-enriched processed JSON,
# multimodal intake uploads, Glue curated datasets, Feature Store offline Parquet, SageMaker
# artifacts, FAISS RAG indices, Bedrock summaries, Athena results, and QuickSight manifests.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/s3-bucket?ref=aws-s3-bucket-v0.3.0"
}

inputs = {
  bucket_name   = include.root.locals.data_bucket
  force_destroy = true

  lifecycle_rules = [
    {
      id                                     = "abort-incomplete-multipart"
      abort_incomplete_multipart_upload_days = 7
    },
    {
      id              = "expire-athena-scratch"
      prefix          = "athena-results/"
      expiration_days = 14
    },
  ]

  tags = {
    Environment = "lab"
    Component   = "data-lake"
  }
}
