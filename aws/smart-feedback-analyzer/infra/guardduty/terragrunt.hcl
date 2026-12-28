# Topic 11 (Opt-in): Regional Amazon GuardDuty threat detector.
# Excluded from plan/apply/destroy unless ENABLE_GUARDDUTY=true in .env so shared accounts with an
# existing detector are never disrupted. Validation always runs cleanly.

include "root" {
  path   = find_in_parent_folders("root.hcl")
  expose = true
}

terraform {
  source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/aws/guardduty/detector?ref=aws-guardduty-detector-v0.1.0"
}

exclude {
  if      = !include.root.locals.enable_guardduty
  actions = ["plan", "apply", "destroy"]
}

inputs = {
  enable                       = true
  finding_publishing_frequency = "SIX_HOURS"
  enable_s3_logs               = true

  tags = {
    Environment = "lab"
    Component   = "compliance"
  }
}
