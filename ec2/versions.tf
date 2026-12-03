terraform {
  # 1.16.0+ for S3 state locking with use_lockfile (no DynamoDB table).
  required_version = ">= 1.16.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
