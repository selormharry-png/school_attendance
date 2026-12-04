# Optional: lets GitHub Actions deploy without AWS keys stored in GitHub (OIDC).
# Created only when var.github_repo is set.
#
# Only one GitHub OIDC provider can exist per AWS account. If the account already
# has one, import it: terraform import 'aws_iam_openid_connect_provider.github[0]' <its ARN>

locals {
  github = var.github_repo == null ? 0 : 1
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = local.github
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

resource "aws_iam_role" "github_deploy" {
  count = local.github
  name  = "${local.name}-github-deploy"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github[0].arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          # Only jobs of this repository running in its "production" environment.
          # Newer repositories send the "immutable" form with account and repo ids
          # (var.github_sub_prefix); both forms are accepted.
          "token.actions.githubusercontent.com:sub" = compact([
            "repo:${var.github_repo}:environment:production",
            var.github_sub_prefix == null ? null : "${var.github_sub_prefix}:environment:production",
          ])
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "github_deploy" {
  count = local.github
  name  = "deploy"
  role  = aws_iam_role.github_deploy[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "EcrLogin"
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Sid      = "EcrPush"
        Effect   = "Allow"
        Resource = aws_ecr_repository.backend.arn
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:BatchGetImage",
          "ecr:CompleteLayerUpload",
          "ecr:InitiateLayerUpload",
          "ecr:PutImage",
          "ecr:UploadLayerPart",
        ]
      },
      {
        Sid      = "UploadReleaseFiles"
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.app.arn}/releases/*"
      },
      {
        Sid    = "RunDeployOnServer"
        Effect = "Allow"
        Action = "ssm:SendCommand"
        Resource = [
          aws_instance.server.arn,
          "arn:aws:ssm:${var.region}::document/AWS-RunShellScript",
        ]
      },
      {
        Sid      = "ReadDeployResult"
        Effect   = "Allow"
        Action   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]
        Resource = "*"
      },
    ]
  })
}
