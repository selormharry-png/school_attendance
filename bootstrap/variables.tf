variable "project_name" {
  description = "Short project name, used in the bucket name and tags."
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
  description = "AWS region for the state bucket. Use the same region as the ec2/ config's backend block."
  type        = string
  default     = "eu-central-1"
}
