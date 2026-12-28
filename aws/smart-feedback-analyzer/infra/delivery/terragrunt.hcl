# Kinesis Data Firehose archiving every raw event from the Kinesis stream to S3 under `raw/`.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/kinesis-firehose?ref=aws-kinesis-firehose-v0.1.0"
}

dependency "stream" {
  config_path = "../stream"

  mock_outputs = {
    arn = "arn:aws:kinesis:us-east-1:000000000000:stream/mock-stream"
  }
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    arn = "arn:aws:s3:::mock-data-bucket"
  }
}

inputs = {
  name                       = "${include.root.locals.lab_prefix}-raw-delivery"
  source_kinesis_stream_arn  = dependency.stream.outputs.arn
  destination_bucket_arn     = dependency.data_lake.outputs.arn
  prefix                     = "raw/"
  error_output_prefix        = "errors/"
  buffering_interval_seconds = 60
  buffering_size_mb          = 1
  compression_format         = "UNCOMPRESSED"

  tags = {
    Environment = "lab"
    Component   = "ingestion"
  }
}
