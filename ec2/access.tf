# Who can open a shell on the server, and a record of what they did.
#
#   1. Session Manager preferences: every session is recorded in CloudWatch Logs and
#      starts as the normal user "ssm-user" (use sudo for admin commands).
#   2. "operators" group: its members can open a session on this server only, and only
#      after signing in with MFA.

# ------------------------------------------------------------ session recording

resource "aws_cloudwatch_log_group" "sessions" {
  name              = "/aws/ssm/${local.name}/sessions"
  retention_in_days = 90 # stays well inside the 5 GB/month CloudWatch free tier
}

# The settings every Session Manager session in this account and region uses.
# The name is fixed by AWS. If it already exists (it is created when Session Manager
# preferences are saved in the AWS console), import it first:
#   terraform import aws_ssm_document.session_preferences SSM-SessionManagerRunShell
resource "aws_ssm_document" "session_preferences" {
  name            = "SSM-SessionManagerRunShell"
  document_type   = "Session"
  document_format = "JSON"

  content = jsonencode({
    schemaVersion = "1.0"
    description   = "Session Manager preferences: record sessions run as ssm-user"
    sessionType   = "Standard_Stream"
    inputs = {
      # Record every command typed and its output.
      cloudWatchLogGroupName      = aws_cloudwatch_log_group.sessions.name
      cloudWatchStreamingEnabled  = true
      cloudWatchEncryptionEnabled = false # true needs a KMS-encrypted log group; logs are encrypted at rest anyway
      s3BucketName                = ""
      s3KeyPrefix                 = ""
      s3EncryptionEnabled         = true
      kmsKeyId                    = ""

      # Start as the normal user, not root.
      runAsEnabled     = true
      runAsDefaultUser = "ssm-user"

      # Close forgotten sessions.
      idleSessionTimeout = "20" # minutes without input
      maxSessionDuration = "120"

      shellProfile = {
        linux   = "cd ~ && exec bash"
        windows = ""
      }
    }
  })
}

# ------------------------------------------------------------ operators

resource "aws_iam_group" "operators" {
  name = "${local.name}-operators"
}

resource "aws_iam_group_policy" "operators" {
  name  = "server-sessions"
  group = aws_iam_group.operators.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "OpenSessionOnPortalServer"
        Effect = "Allow"
        Action = "ssm:StartSession"
        Resource = [
          aws_instance.server.arn,
          aws_ssm_document.session_preferences.arn,
        ]
        Condition = {
          Bool = { "aws:MultiFactorAuthPresent" = "true" }
        }
      },
      {
        # Without this, a broader permission (e.g. AdministratorAccess) would still let
        # a member in without MFA. An explicit Deny always wins.
        Sid      = "NoSessionWithoutMfa"
        Effect   = "Deny"
        Action   = "ssm:StartSession"
        Resource = "*"
        Condition = {
          BoolIfExists = { "aws:MultiFactorAuthPresent" = "false" }
        }
      },
      {
        Sid    = "EndOwnSessions"
        Effect = "Allow"
        Action = ["ssm:TerminateSession", "ssm:ResumeSession"]
        Resource = [
          "arn:aws:ssm:*:*:session/$${aws:username}-*",
          "arn:aws:ssm:*:*:session/$${aws:userid}-*",
        ]
      },
      {
        Sid    = "SeeServerStatus"
        Effect = "Allow"
        Action = [
          "ssm:DescribeSessions",
          "ssm:GetConnectionStatus",
          "ssm:DescribeInstanceInformation",
          "ec2:DescribeInstances",
        ]
        Resource = "*"
      },
    ]
  })
}

# Adds the listed IAM users to the group (other members added by hand are left alone).
resource "aws_iam_user_group_membership" "operators" {
  for_each = toset(var.operator_users)

  user   = each.value
  groups = [aws_iam_group.operators.name]
}
