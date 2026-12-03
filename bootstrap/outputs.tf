output "bucket_name" {
  description = "Put this in the bucket line of ec2/'s backend block."
  value       = aws_s3_bucket.terraform_state.bucket
}

output "bucket_arn" {
  description = "ARN of the state bucket, for IAM policies."
  value       = aws_s3_bucket.terraform_state.arn
}

output "region" {
  description = "Put this in the region line of ec2/'s backend block."
  value       = var.region
}

output "backend_config" {
  description = "A ready-made backend block for ec2/backend.tf."
  value       = <<-EOT
    terraform {
      backend "s3" {
        bucket       = "${aws_s3_bucket.terraform_state.bucket}"
        key          = "${var.project_name}/${var.environment}/terraform.tfstate"
        region       = "${var.region}"
        encrypt      = true
        use_lockfile = true
      }
    }
  EOT
}
