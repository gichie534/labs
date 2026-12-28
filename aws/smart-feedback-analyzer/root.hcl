# ---------------------------------------------------------------------------------------------------------------------
# ROOT CONFIGURATION for the aws/smart-feedback-analyzer lab.
#
# Uses OpenTofu (1.13.13 via .opentofu-version) + Terragrunt (1.2.4 via .terragrunt-version) with
# S3-native remote state locking (use_lockfile = true). Every unit under infra/ includes this file
# via find_in_parent_folders("root.hcl") and never redefines provider or backend config.
# ---------------------------------------------------------------------------------------------------------------------

terraform_binary = "tofu"

locals {
  region           = get_env("AWS_REGION", "us-east-1")
  state_bucket     = get_env("TF_STATE_BUCKET", "replace-with-state-bucket")
  data_bucket      = get_env("DATA_BUCKET", "replace-with-data-bucket")
  lab_prefix       = get_env("LAB_PREFIX", "smart-feedback")
  offline_validate = lower(get_env("TG_OFFLINE_VALIDATE", "false")) == "true"

  bedrock_model_id       = get_env("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0")
  bedrock_embed_model_id = get_env("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")

  enable_guardduty        = lower(get_env("ENABLE_GUARDDUTY", "false")) == "true"
  enable_aws_config       = lower(get_env("ENABLE_AWS_CONFIG", "false")) == "true"
  enable_sagemaker_studio = lower(get_env("ENABLE_SAGEMAKER_STUDIO", "false")) == "true"
}

generate "provider" {
  path      = "provider.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<-EOF
    provider "aws" {
      region = "${local.region}"

      default_tags {
        tags = {
          Lab       = "smart-feedback-analyzer"
          ManagedBy = "terragrunt"
        }
      }
    }
  EOF
}

remote_state {
  backend = local.offline_validate ? "local" : "s3"
  config = local.offline_validate ? {
    path = "${get_terragrunt_dir()}/.terragrunt-cache/offline-validate.tfstate"
    } : {
    bucket       = local.state_bucket
    key          = "${path_relative_to_include()}/terraform.tfstate"
    region       = local.region
    encrypt      = true
    use_lockfile = true
  }
  generate = {
    path      = "backend.tf"
    if_exists = "overwrite_terragrunt"
  }
}
