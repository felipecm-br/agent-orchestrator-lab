terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.70.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# =============================================================================
# 1. DynamoDB Single-Table para Checkpointer LangGraph (PAY_PER_REQUEST + TTL)
# =============================================================================
resource "aws_dynamodb_table" "checkpoints" {
  name         = var.dynamodb_table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  tags = {
    Project = var.project_name
    Managed = "terraform"
  }
}

# =============================================================================
# 2. Amazon Bedrock Guardrail (Prompt Attack + PII Anonymization)
# =============================================================================
resource "aws_bedrock_guardrail" "acme_hub" {
  name                      = "${var.project_name}-guardrail"
  blocked_input_messaging   = "Requisição bloqueada pela política de segurança do Acme Hub."
  blocked_outputs_messaging = "Resposta bloqueada pela política de segurança do Acme Hub."

  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }

  sensitive_information_policy_config {
    pii_entities_config {
      type   = "EMAIL"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "BLOCK"
    }
  }
}

# =============================================================================
# 3. ECR + IAM Task Role (Least Privilege — sem dynamodb:Scan!)
# =============================================================================
resource "aws_ecr_repository" "app" {
  name                 = var.project_name
  image_tag_mutability = "MUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

data "aws_iam_policy_document" "ecs_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "task_role" {
  name               = "${var.project_name}-ecs-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume_role.json
}

data "aws_iam_policy_document" "task_permissions" {
  statement {
    sid = "DynamoDBCheckpointerScoped"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:Query",
    ]
    resources = [aws_dynamodb_table.checkpoints.arn]
  }

  statement {
    sid = "BedrockInferenceAndGuardrails"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
      "bedrock:ApplyGuardrail",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "task_policy" {
  name   = "${var.project_name}-least-privilege"
  role   = aws_iam_role.task_role.id
  policy = data.aws_iam_policy_document.task_permissions.json
}

# =============================================================================
# 4. FinOps — AWS Budget de Proteção de Créditos ($5/mês)
# =============================================================================
resource "aws_budgets_budget" "monthly_guard" {
  count        = var.budget_alert_email != "" ? 1 : 0
  name         = "${var.project_name}-monthly-budget"
  budget_type  = "COST"
  limit_amount = var.monthly_budget_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}
