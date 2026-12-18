#!/usr/bin/env bash
set -euo pipefail

SESSION_ID="${1:-sessao-auth-1}"
PROMPT="${2:-Olá, qual a temperatura em Madri hoje?}"
AWS_REGION="${AWS_REGION:-us-east-1}"
API_URL="${API_URL:?Defina API_URL (ex: https://<api-id>.execute-api.us-east-1.amazonaws.com/chat)}"
CLIENT_ID="${COGNITO_CLIENT_ID:?Defina COGNITO_CLIENT_ID com o App Client ID do Cognito}"
USERNAME="${COGNITO_USER:?Defina COGNITO_USER com o usuário de teste do Cognito}"
PASSWORD="${COGNITO_PASS:?Defina COGNITO_PASS com a senha do usuário no Cognito}"

echo ">> 1. Autenticando no Amazon Cognito como '$USERNAME'..."
ID_TOKEN=$(aws cognito-idp initiate-auth \
  --auth-flow USER_PASSWORD_AUTH \
  --client-id "$CLIENT_ID" \
  --auth-parameters USERNAME="$USERNAME",PASSWORD="$PASSWORD" \
  --region "$AWS_REGION" \
  --query 'AuthenticationResult.IdToken' \
  --output text)

if [ -z "$ID_TOKEN" ] || [ "$ID_TOKEN" == "None" ]; then
  echo "Erro: Falha ao obter token do Cognito."
  exit 1
fi
echo "   Token JWT obtido com sucesso!"

echo ""
echo ">> 2. Enviando requisição autenticada para o Agente:"
echo "   Endpoint: $API_URL"
echo "   Sessão:   $SESSION_ID"
echo "   Prompt:   $PROMPT"
echo ""

curl -s -X POST "$API_URL" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -d "{\"session_id\": \"$SESSION_ID\", \"prompt\": \"$PROMPT\"}" | jq .
