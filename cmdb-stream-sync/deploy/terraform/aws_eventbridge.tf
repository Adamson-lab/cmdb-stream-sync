# UNVALIDATED TEMPLATE: AWS Config change notifications -> EventBridge -> SQS (consumed by the pipeline)
resource "aws_sqs_queue" "cmdb_dlq" { name = "cmdb-events-dlq" }
resource "aws_sqs_queue" "cmdb_events" {
  name           = "cmdb-events"
  redrive_policy = jsonencode({ deadLetterTargetArn = aws_sqs_queue.cmdb_dlq.arn, maxReceiveCount = 5 })
}
resource "aws_cloudwatch_event_rule" "config_changes" {
  name = "cmdb-config-item-changes"
  event_pattern = jsonencode({
    source        = ["aws.config"]
    "detail-type" = ["Config Configuration Item Change"]
  })
}
resource "aws_cloudwatch_event_target" "to_sqs" {
  rule = aws_cloudwatch_event_rule.config_changes.name
  arn  = aws_sqs_queue.cmdb_events.arn
}
resource "aws_sqs_queue_policy" "allow_events" {
  queue_url = aws_sqs_queue.cmdb_events.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "events.amazonaws.com" }, Action = "sqs:SendMessage",
                   Resource = aws_sqs_queue.cmdb_events.arn,
                   Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.config_changes.arn } } }]
  })
}
