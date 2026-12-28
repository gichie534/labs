# Lightweight $0/hr public-only VPC (no NAT gateway) backing the opt-in Amazon SageMaker Studio
# Domain so you can visually browse Feature Store, Model Registry, Pipelines, and Endpoints in the
# Studio UI. Excluded unless ENABLE_SAGEMAKER_STUDIO=true.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/vpc?ref=aws-vpc-v0.1.0"
}

exclude {
  if      = !include.root.locals.enable_sagemaker_studio
  actions = ["plan", "apply", "destroy"]
}

locals {
  region = include.root.locals.region
}

inputs = {
  name                 = "${include.root.locals.lab_prefix}-studio-vpc"
  cidr_block           = "10.44.0.0/16"
  azs                  = ["${local.region}a", "${local.region}b"]
  public_subnet_cidrs  = ["10.44.0.0/20", "10.44.16.0/20"]
  private_subnet_cidrs = ["10.44.128.0/20", "10.44.144.0/20"]
  enable_nat_gateway   = false

  tags = {
    Environment = "lab"
    Component   = "sagemaker-studio"
  }
}
