variable "project_name" {
  description = "Short project name, used in resource names and tags."
  type        = string
  default     = "school-attendance"
}

variable "environment" {
  description = "Deployment environment."
  type        = string
  default     = "prod"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be dev, staging or prod."
  }
}

variable "region" {
  description = "AWS region. Keep it the same as the region in backend.tf."
  type        = string
  default     = "eu-central-1"
}

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidr" {
  description = "Address range of the public subnet the server sits in."
  type        = string
  default     = "10.0.1.0/24"
}

variable "instance_type" {
  description = "x86_64 instance type (t3.*, t3a.*). The Ubuntu image's architecture follows it. 2 GB of memory is the comfortable minimum for Postgres + backend + Caddy."
  type        = string
  default     = "t3.small"
}

variable "root_volume_size" {
  description = "Disk size in GB. Holds the OS, Docker images, the database and local backups."
  type        = number
  default     = 30
}

variable "snapshot_retain_count" {
  description = "How many daily disk snapshots to keep."
  type        = number
  default     = 7
}

variable "backup_retention_days" {
  description = "Days the database backups copied to S3 are kept. Keep in line with the school's data retention rules."
  type        = number
  default     = 30
}

variable "alarm_email" {
  description = "Email that gets an alert when the server fails a health check. Null for no email (recovery still happens)."
  type        = string
  default     = null
}

variable "operator_users" {
  description = "Existing IAM user names allowed to open a shell on the server (with MFA)."
  type        = list(string)
  default     = []
}

variable "github_repo" {
  description = "GitHub repository allowed to deploy through GitHub Actions, as owner/name. Null to skip the GitHub deploy role."
  type        = string
  default     = null
}

variable "github_sub_prefix" {
  description = "For repositories using GitHub's immutable OIDC subject: the sub_claim_prefix from `gh api repos/OWNER/REPO/actions/oidc/customization/sub`, e.g. repo:owner@123/name@456. Null if the repository uses the plain owner/name form."
  type        = string
  default     = null
}
