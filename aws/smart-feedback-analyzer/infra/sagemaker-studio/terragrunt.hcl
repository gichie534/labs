# Opt-in Amazon SageMaker Studio Domain + `analyst` user profile ($0 idle when no compute spaces are
# running) enabling visual browsing of Feature Store, Model Registry, Pipelines, and Endpoints.
# Run `task open-studio` to open a presigned Studio URL directly in your browser.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  # TODO(release): switch to git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/sagemaker/studio-domain?ref=aws-sagemaker-studio-domain-v0.1.0 after running catalog Terratest.
  source = "${get_repo_root()}/../infrastructure-catalog//modules/aws/sagemaker/studio-domain"
}

exclude {
  if      = !include.root.locals.enable_sagemaker_studio
  actions = ["plan", "apply", "destroy"]
}

dependency "studio_vpc" {
  config_path = "../studio-vpc"

  mock_outputs = {
    vpc_id            = "vpc-00000000000000000"
    public_subnet_ids = ["subnet-00000000000000001", "subnet-00000000000000002"]
  }
}

dependency "data_lake" {
  config_path = "../data-lake"

  mock_outputs = {
    arn = "arn:aws:s3:::mock-data-bucket"
  }
}

inputs = {
  name                      = "${include.root.locals.lab_prefix}-studio"
  vpc_id                    = dependency.studio_vpc.outputs.vpc_id
  subnet_ids                = dependency.studio_vpc.outputs.public_subnet_ids
  app_network_access_type   = "PublicInternetOnly"
  home_efs_retention_policy = "Delete"
  user_profiles             = ["analyst"]
  s3_bucket_arns            = [dependency.data_lake.outputs.arn]

  tags = {
    Environment = "lab"
    Component   = "sagemaker-studio"
  }
}
