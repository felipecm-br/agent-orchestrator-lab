variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "project_name" {
  type    = string
  default = "acme-hub-orchestrator"
}

variable "dynamodb_table_name" {
  type    = string
  default = "acme_hub_checkpoints"
}

variable "monthly_budget_usd" {
  type    = string
  default = "5.0"
}

variable "budget_alert_email" {
  type        = string
  default     = ""
  description = "E-mail para alerta do AWS Budgets (opcional; deixe vazio para não criar alarme)."
}
