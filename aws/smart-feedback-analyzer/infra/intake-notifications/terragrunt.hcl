# S3 bucket event notifications routing scanned forms (`intake/forms/`), voice recordings
# (`intake/audio/`), and completed Transcribe transcripts (`intake/transcripts/`) to the
# multimodal-intake Lambda.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/s3/bucket-notifications?ref=aws-s3-bucket-notifications-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/s3/bucket-notifications"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
    arn    = "arn:aws:s3:::mock-data-bucket"
  }
}

dependency "intake_lambda" {
  config_path = "../intake-lambda"

  mock_outputs = {
    function_name = "mock-intake"
    function_arn  = "arn:aws:lambda:us-east-1:000000000000:function:mock-intake"
  }
}

inputs = {
  bucket_id  = dependency.data_lake.outputs.bucket
  bucket_arn = dependency.data_lake.outputs.arn

  lambda_notifications = {
    scanned_forms = {
      function_name = dependency.intake_lambda.outputs.function_name
      function_arn  = dependency.intake_lambda.outputs.function_arn
      filter_prefix = "intake/forms/"
    }
    audio_recordings = {
      function_name = dependency.intake_lambda.outputs.function_name
      function_arn  = dependency.intake_lambda.outputs.function_arn
      filter_prefix = "intake/audio/"
    }
    transcripts_ready = {
      function_name = dependency.intake_lambda.outputs.function_name
      function_arn  = dependency.intake_lambda.outputs.function_arn
      filter_prefix = "intake/transcripts/"
      filter_suffix = ".json"
    }
  }
}
