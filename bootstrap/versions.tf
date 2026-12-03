terraform {
  # 1.10+ so the ec2/ config can lock its state with use_lockfile = true (no DynamoDB table).
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Intentionally local state: this config only exists to create the bucket that
  # the ec2/ config's remote state lives in, so it cannot keep its own state there.
}
