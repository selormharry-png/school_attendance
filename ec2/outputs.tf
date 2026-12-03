output "portal_ip" {
  description = "Point the domain's A record (e.g. portal.yourschool.edu.gh) here."
  value       = aws_eip.server.public_ip
}

output "instance_id" {
  description = "The server's instance ID."
  value       = aws_instance.server.id
}

output "connect" {
  description = "Open a shell on the server (needs the AWS CLI and the Session Manager plugin)."
  value       = "aws ssm start-session --region ${var.region} --target ${aws_instance.server.id}"
}

output "app_bucket" {
  description = "Bucket for backups/ and releases/ (GitHub variable RELEASE_BUCKET)."
  value       = aws_s3_bucket.app.bucket
}

output "ecr_image" {
  description = "Where the backend image is pushed (GitHub variable ECR_IMAGE)."
  value       = aws_ecr_repository.backend.repository_url
}

output "architecture" {
  description = "Build the backend image for this platform (linux/<architecture>)."
  value       = local.arch
}

output "github_role_arn" {
  description = "GitHub variable AWS_ROLE_ARN (null when github_repo is not set)."
  value       = one(aws_iam_role.github_deploy[*].arn)
}
