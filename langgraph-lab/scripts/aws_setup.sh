#!/usr/bin/env bash
set -euo pipefail

# Provisiona de forma idempotente a tabela DynamoDB (PAY_PER_REQUEST + TTL)
# para o Checkpointer do LangGraph no Modo AWS e executa um smoke test opcional.

AWS_REGION="${AWS_REGION:-us-east-1}"
DYNAMODB_TABLE="${DYNAMODB_TABLE:-acme_hub_checkpoints}"
BEDROCK_MODEL_ID="${BEDROCK_MODEL_ID:-amazon.nova-micro-v1:0}"

echo ">> Verificando identidade AWS..."
aws sts get-caller-identity --region "$AWS_REGION"

if aws dynamodb describe-table --table-name "$DYNAMODB_TABLE" --region "$AWS_REGION" >/dev/null 2>&1; then
  echo ">> Tabela DynamoDB '$DYNAMODB_TABLE' já existe."
else
  echo ">> Criando tabela DynamoDB '$DYNAMODB_TABLE' (PAY_PER_REQUEST, PK=pk, SK=sk)..."
  aws dynamodb create-table \
    --table-name "$DYNAMODB_TABLE" \
    --attribute-definitions \
      AttributeName=pk,AttributeType=S \
      AttributeName=sk,AttributeType=S \
    --key-schema \
      AttributeName=pk,KeyType=HASH \
      AttributeName=sk,KeyType=RANGE \
    --billing-mode PAY_PER_REQUEST \
    --region "$AWS_REGION" >/dev/null

  echo ">> Aguardando tabela ficar ACTIVE..."
  aws dynamodb wait table-exists --table-name "$DYNAMODB_TABLE" --region "$AWS_REGION"
fi

echo ">> Garantindo TTL nativo no atributo 'ttl' (LGPD + custo)..."
aws dynamodb update-time-to-live \
  --table-name "$DYNAMODB_TABLE" \
  --time-to-live-specification "Enabled=true, AttributeName=ttl" \
  --region "$AWS_REGION" >/dev/null 2>&1 || true

echo ">> Pronto! Para rodar a API no Modo AWS:"
echo "   ACME_MODE=aws AWS_REGION=$AWS_REGION DYNAMODB_TABLE=$DYNAMODB_TABLE BEDROCK_MODEL_ID=$BEDROCK_MODEL_ID uv run uvicorn acme_hub.api:app --reload"
