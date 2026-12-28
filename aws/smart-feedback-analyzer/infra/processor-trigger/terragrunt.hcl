# Event source mapping connecting the Kinesis Data Stream to the feedback-processor Lambda.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/lambda/event-source-mapping?ref=aws-lambda-event-source-mapping-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/lambda/event-source-mapping"
}

dependency "stream" {
  config_path = "../stream"

  mock_outputs = {
    arn = "arn:aws:kinesis:us-east-1:000000000000:stream/mock-stream"
  }
}

dependency "processor" {
  config_path = "../processor-lambda"

  mock_outputs = {
    function_name = "mock-processor"
  }
}

inputs = {
  function_name                  = dependency.processor.outputs.function_name
  event_source_arn               = dependency.stream.outputs.arn
  starting_position              = "LATEST"
  batch_size                     = 25
  bisect_batch_on_function_error = true
  maximum_retry_attempts         = 3

  tags = {
    Environment = "lab"
    Component   = "processing"
  }
}
