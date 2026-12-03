# State lives in the bucket created by ../bootstrap (apply that first).
terraform {
  backend "s3" {
    bucket       = "school-attendance-prod-tfstate-933613018590"
    key          = "school-attendance/prod/terraform.tfstate"
    region       = "eu-central-1"
    encrypt      = true
    use_lockfile = true
  }
}
