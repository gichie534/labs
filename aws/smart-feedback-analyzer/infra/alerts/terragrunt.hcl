# SNS topic for CloudWatch alarm notifications and critical negative-sentiment spike alerts.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/sns-topic?ref=aws-sns-topic-v0.1.0"
}

inputs = {
  name         = "${include.root.locals.lab_prefix}-alerts"
  display_name = "Smart Feedback Alerts"

  tags = {
    Environment = "lab"
    Component   = "alerts"
  }
}
