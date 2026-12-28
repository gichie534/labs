# Topic 8: Fulfillment Lambda backing the Amazon Lex V2 bot — answers service-status and FAQ
# questions using recent processed feedback, S3 summaries, RAG FAQ context, and Bedrock Converse.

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

locals {
  lab_root = dirname(find_in_parent_folders("root.hcl"))
}

inputs = {
  name        = "${include.root.locals.lab_prefix}-lex-fulfillment"
  filename    = "${local.lab_root}/build/lex-fulfillment.zip"
  runtime     = "python3.12"
  handler     = "lex_fulfillment.lambda_handler"
  memory_size = 256
  timeout     = 30

  environment_variables = {
    DATA_BUCKET      = dependency.data_lake.outputs.bucket
    BEDROCK_MODEL_ID = include.root.locals.bedrock_model_id
  }

  inline_policies = {
    s3-and-bedrock = jsonencode({
      Version = "2012-10-17"
      Statement = [
        {
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = dependency.data_lake.outputs.arn
        },
        {
          Effect = "Allow"
          Action = ["s3:GetObject"]
          Resource = [
            "${dependency.data_lake.outputs.arn}/processed/*",
            "${dependency.data_lake.outputs.arn}/summaries/*",
            "${dependency.data_lake.outputs.arn}/rag/*",
          ]
        },
        {
          Effect = "Allow"
          Action = [
            "bedrock:InvokeModel",
          ]
          Resource = "*"
        }
      ]
    })
  }

  tags = {
    Environment = "lab"
    Component   = "genai-lex"
  }
}
