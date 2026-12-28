# Primary Kinesis Data Stream fanning out customer feedback events to both Firehose (raw archival)
# and the feedback-processor Lambda (real-time Comprehend enrichment).

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/kinesis-stream?ref=aws-kinesis-stream-v0.1.0"
}

inputs = {
  name        = "${include.root.locals.lab_prefix}-stream"
  shard_count = 1

  shard_level_metrics = [
    "WriteProvisionedThroughputExceeded",
    "IteratorAgeMilliseconds",
  ]

  enforce_consumer_deletion = true

  tags = {
    Environment = "lab"
    Component   = "ingestion"
  }
}
