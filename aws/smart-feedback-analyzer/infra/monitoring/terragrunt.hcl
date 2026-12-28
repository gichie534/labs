# Topic 11: Service-agnostic CloudWatch monitoring module wired with workload-specific widgets and
# alarms for Kinesis, Firehose, Lambda, SageMaker, and custom Sentilytics/ML drift & fairness metrics.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/cloudwatch/monitoring?ref=aws-cloudwatch-monitoring-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/cloudwatch/monitoring"
}

dependency "alerts" {
  config_path = "../alerts"

  mock_outputs = {
    arn = "arn:aws:sns:us-east-1:000000000000:mock-alerts"
  }
}

dependency "stream" {
  config_path = "../stream"

  mock_outputs = {
    name = "mock-stream"
  }
}

dependency "processor" {
  config_path = "../processor-lambda"

  mock_outputs = {
    function_name  = "mock-processor"
    log_group_name = "/aws/lambda/mock-processor"
  }
}

dependency "intake" {
  config_path = "../intake-lambda"

  mock_outputs = {
    function_name = "mock-intake"
  }
}

dependency "lex_lambda" {
  config_path = "../lex-lambda"

  mock_outputs = {
    function_name = "mock-lex-fulfillment"
  }
}

locals {
  region        = include.root.locals.region
  prefix        = include.root.locals.lab_prefix
  endpoint_name = "${local.prefix}-endpoint"
}

inputs = {
  default_alarm_actions = [dependency.alerts.outputs.arn]

  dashboards = {
    "${local.prefix}-ops" = jsonencode({
      widgets = [
        {
          type   = "metric"
          x      = 0
          y      = 0
          width  = 12
          height = 6
          properties = {
            region = local.region
            title  = "Kinesis Stream Ingestion & Consumer Lag"
            metrics = [
              ["AWS/Kinesis", "IncomingRecords", "StreamName", dependency.stream.outputs.name, { stat = "Sum" }],
              [".", "GetRecords.IteratorAgeMilliseconds", ".", ".", { stat = "Maximum", yAxis = "right" }],
            ]
          }
        },
        {
          type   = "metric"
          x      = 12
          y      = 0
          width  = 12
          height = 6
          properties = {
            region = local.region
            title  = "Lambda Invocations & Errors (Processor / Intake / Lex)"
            metrics = [
              ["AWS/Lambda", "Invocations", "FunctionName", dependency.processor.outputs.function_name],
              [".", "Errors", ".", "."],
              [".", "Invocations", ".", dependency.intake.outputs.function_name],
              [".", "Invocations", ".", dependency.lex_lambda.outputs.function_name],
            ]
          }
        },
        {
          type   = "metric"
          x      = 0
          y      = 6
          width  = 12
          height = 6
          properties = {
            region = local.region
            title  = "SageMaker Endpoint Invocations & Model Latency"
            metrics = [
              ["AWS/SageMaker", "Invocations", "EndpointName", local.endpoint_name, "VariantName", "AllTraffic", { stat = "Sum" }],
              [".", "ModelLatency", ".", ".", ".", ".", { stat = "Average", yAxis = "right" }],
            ]
          }
        },
        {
          type   = "metric"
          x      = 12
          y      = 6
          width  = 12
          height = 6
          properties = {
            region = local.region
            title  = "Sentilytics ML Quality: Drift (PSI) & Fairness (DPD)"
            metrics = [
              ["Sentilytics/ML", "PredictionDriftPSI", "Pipeline", local.prefix, { stat = "Maximum" }],
              [".", "DemographicParityDiff", ".", ".", { stat = "Maximum" }],
              [".", "ValidationF1", ".", ".", { stat = "Average" }],
            ]
          }
        },
      ]
    })
  }

  metric_alarms = {
    "${local.prefix}-processor-errors" = {
      description = "Alerts when feedback-processor Lambda records one or more execution errors."
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = { FunctionName = dependency.processor.outputs.function_name }
      threshold   = 1
    }

    "${local.prefix}-sagemaker-5xx" = {
      description = "Alerts on SageMaker endpoint 5xx invocation errors."
      namespace   = "AWS/SageMaker"
      metric_name = "Invocation5XXErrors"
      dimensions = {
        EndpointName = local.endpoint_name
        VariantName  = "AllTraffic"
      }
      threshold = 1
    }

    "${local.prefix}-ml-drift-psi" = {
      description = "Alerts when Population Stability Index (PSI) exceeds 0.25 (significant distribution drift)."
      namespace   = "Sentilytics/ML"
      metric_name = "PredictionDriftPSI"
      dimensions  = { Pipeline = local.prefix }
      statistic   = "Maximum"
      threshold   = 0.25
    }
  }

  log_metric_alarms = {
    "${local.prefix}-processor-exceptions" = {
      description      = "Alerts when unhandled Python exceptions appear in feedback-processor Lambda logs."
      log_group_name   = dependency.processor.outputs.log_group_name
      pattern          = "ERROR"
      metric_namespace = "Sentilytics/Logs"
      metric_name      = "ProcessorLogErrors"
      threshold        = 1
    }
  }

  tags = {
    Environment = "lab"
    Component   = "monitoring"
  }
}
