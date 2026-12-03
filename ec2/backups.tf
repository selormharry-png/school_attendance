# Two safety nets on top of the nightly database dumps copied to S3:
#   - a daily snapshot of the whole disk (restore the server in minutes)
#   - automatic recovery when the instance or its host fails a health check

# ------------------------------------------------------------ daily disk snapshots

resource "aws_iam_role" "dlm" {
  name = "${local.name}-dlm"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "daily" {
  description        = "${local.name} daily disk snapshots"
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]

    target_tags = {
      Backup = "daily"
    }

    schedule {
      name      = "daily"
      copy_tags = true

      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["03:00"] # UTC, after the 02:00 database dump
      }

      retain_rule {
        count = var.snapshot_retain_count
      }
    }
  }
}

# ------------------------------------------------------------ health alarms

resource "aws_sns_topic" "alerts" {
  count = var.alarm_email == null ? 0 : 1
  name  = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  count     = var.alarm_email == null ? 0 : 1
  topic_arn = aws_sns_topic.alerts[0].arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

locals {
  alert_actions = var.alarm_email == null ? [] : [aws_sns_topic.alerts[0].arn]
}

# AWS hardware or host problem: move the instance to healthy hardware. Same
# instance ID, Elastic IP and disk, so nothing else changes.
resource "aws_cloudwatch_metric_alarm" "system_check" {
  alarm_name          = "${local.name}-system-check"
  alarm_description   = "Host failed its status check: recovering the instance."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_System"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  alarm_actions       = concat(["arn:aws:automate:${var.region}:ec2:recover"], local.alert_actions)
}

# The operating system stopped responding (out of memory, kernel problem): reboot.
resource "aws_cloudwatch_metric_alarm" "instance_check" {
  alarm_name          = "${local.name}-instance-check"
  alarm_description   = "Instance failed its status check: rebooting."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_Instance"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  alarm_actions       = concat(["arn:aws:automate:${var.region}:ec2:reboot"], local.alert_actions)
}
