# Topic 1: Serverless Amazon Athena workgroup (1 GiB scan cap) with saved SQL queries over the
# Glue Data Catalog tables for analytical comparison against Redshift / Lake Formation.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/athena/workgroup?ref=aws-athena-workgroup-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/athena/workgroup"
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    bucket = "mock-data-bucket"
  }
}

dependency "analytics_glue" {
  config_path = "../analytics-glue"

  mock_outputs = {
    database_name = "mock_feedback_analytics"
  }
}

inputs = {
  name                           = "${include.root.locals.lab_prefix}-analytics"
  description                    = "Sentilytics serverless SQL analytics workgroup with 1 GiB scan cap."
  output_location                = "s3://${dependency.data_lake.outputs.bucket}/athena-results/"
  bytes_scanned_cutoff_per_query = 1073741824
  force_destroy                  = true

  named_queries = {
    sentiment_breakdown = {
      database    = dependency.analytics_glue.outputs.database_name
      description = "Aggregate feedback counts and average negative score by sentiment and channel."
      query       = <<-SQL
        SELECT
          channel,
          sentiment,
          COUNT(*) AS feedback_count,
          ROUND(AVG(negative_score), 4) AS avg_negative_score
        FROM processed_feedback
        GROUP BY channel, sentiment
        ORDER BY feedback_count DESC;
      SQL
    }

    daily_complaint_trend = {
      database    = dependency.analytics_glue.outputs.database_name
      description = "Daily negative feedback counts for forecasting and spike review."
      query       = <<-SQL
        SELECT
          SUBSTR(timestamp, 1, 10) AS event_date,
          COUNT(*) AS total_feedback,
          SUM(CASE WHEN sentiment = 'NEGATIVE' THEN 1 ELSE 0 END) AS negative_count
        FROM processed_feedback
        GROUP BY SUBSTR(timestamp, 1, 10)
        ORDER BY event_date;
      SQL
    }
  }

  tags = {
    Environment = "lab"
    Component   = "analytics-athena"
  }
}
