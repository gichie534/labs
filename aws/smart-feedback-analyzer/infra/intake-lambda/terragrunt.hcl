# Multimodal intake Lambda (Topic 9): triggered by uploads to S3 `intake/forms/` (Textract) and
# `intake/audio/` (Transcribe), extracting text and publishing normalized JSON events onto the
# Kinesis Data Stream.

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
    name = "mock-stream"
    arn  = "arn:aws:kinesis:us-east-1:000000000000:stream/mock-stream"
  }
}

locals {
  lab_root = dirname(find_in_parent_folders("root.hcl"))
}

inputs = {
  name        = "${include.root.locals.lab_prefix}-multimodal-intake"
  filename    = "${local.lab_root}/build/multimodal-intake.zip"
  runtime     = "python3.12"
  handler     = "multimodal_intake.lambda_handler"
  memory_size = 256
  timeout     = 60

  environment_variables = {
    DATA_BUCKET         = dependency.data_lake.outputs.bucket
    KINESIS_STREAM_NAME = dependency.stream.outputs.name
    TRANSCRIBE_PREFIX   = "intake/transcripts/"
  }

  inline_policies = {
    multimodal-ai-and-kinesis = jsonencode({
      Version = "2012-10-17"
      Statement = [
        {
          Effect = "Allow"
          Action = [
            "s3:GetObject",
            "s3:PutObject",
          ]
          Resource = "${dependency.data_lake.outputs.arn}/intake/*"
        },
        {
          Effect = "Allow"
          Action = [
            "textract:AnalyzeDocument",
            "textract:DetectDocumentText",
            "transcribe:StartTranscriptionJob",
            "transcribe:GetTranscriptionJob",
          ]
          Resource = "*"
        },
        {
          Effect   = "Allow"
          Action   = ["kinesis:PutRecord"]
          Resource = dependency.stream.outputs.arn
        }
      ]
    })
  }

  tags = {
    Environment = "lab"
    Component   = "multimodal-intake"
  }
}
