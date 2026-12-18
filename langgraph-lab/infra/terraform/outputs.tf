output "dynamodb_table_name" {
  value = aws_dynamodb_table.checkpoints.name
}

output "bedrock_guardrail_id" {
  value = aws_bedrock_guardrail.acme_hub.guardrail_id
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "ecs_task_role_arn" {
  value = aws_iam_role.task_role.arn
}
