# Real-time feedback processor Lambda: consumes Kinesis records (or direct test payloads), enriches
# each message with Amazon Comprehend (sentiment, entities, key phrases), writes JSON to S3
# `processed/`, and publishes high-confidence negative spikes to SNS.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/lambda?ref=aws-lambda-v0.3.0"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
    arn    = "arn:aws:s3:::mock-data-bucket"
  }
}

dependency "stream" {
  config_path = "../stream"

  mock_outputs = {
    arn = "arn:aws:kinesis:us-east-1:000000000000:stream/mock-stream"
  }
}

dependency "alerts" {
  config_path = "../alerts"

  mock_outputs = {
    arn = "arn:aws:sns:us-east-1:000000000000:mock-alerts"
  }
}

locals {
  lab_root = dirname(find_in_parent_folders("root.hcl"))
}

inputs = {
  name        = "${include.root.locals.lab_prefix}-processor"
  filename    = "${local.lab_root}/build/feedback-processor.zip"
  runtime     = "python3.12"
  handler     = "feedback_processor.lambda_handler"
  memory_size = 256
  timeout     = 30

  environment_variables = {
    DATA_BUCKET        = dependency.data_lake.outputs.bucket
    PROCESSED_PREFIX   = "processed/"
    ALERT_TOPIC_ARN    = dependency.alerts.outputs.arn
    NEGATIVE_ALERT_MIN = "0.85"
  }

  inline_policies = {
    kinesis-read = jsonencode({
      Version = "2012-10-17"
      Statement = [
        {
          Effect = "Allow"
          Action = [
            "kinesis:GetRecords",
            "kinesis:GetShardIterator",
            "kinesis:DescribeStream",
            "kinesis:DescribeStreamSummary",
            "kinesis:ListShards",
          ]
          Resource = dependency.stream.outputs.arn
        }
      ]
    })

    comprehend-and-s3 = jsonencode({
      Version = "2012-10-17"
      Statement = [
        {
          Effect = "Allow"
          Action = [
            "comprehend:DetectSentiment",
            "comprehend:DetectEntities",
            "comprehend:DetectKeyPhrases",
          ]
          Resource = "*"
        },
        {
          Effect   = "Allow"
          Action   = ["s3:PutObject"]
          Resource = "${dependency.data_lake.outputs.arn}/processed/*"
        },
        {
          Effect   = "Allow"
          Action   = ["sns:Publish"]
          Resource = dependency.alerts.outputs.arn
        }
      ]
    })
  }

  tags = {
    Environment = "lab"
    Component   = "processing"
  }
}
