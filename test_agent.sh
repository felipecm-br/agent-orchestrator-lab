#!/usr/bin/env bash
set -e

SESSION_ID="${1:-sessao-auth-1}"
PROMPT="${2:-Olá, qual a temperatura em Madri hoje?}"
API_URL="https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat"
CLIENT_ID="<COGNITO_APP_CLIENT_ID>"
USERNAME="${COGNITO_USER:-testuser}"
PASSWORD="${COGNITO_PASS:-<COGNITO_USER_PASSWORD>}"

echo ">> 1. Autenticando no Amazon Cognito como '$USERNAME'..."
ID_TOKEN=$(aws cognito-idp initiate-auth \
  --auth-flow USER_PASSWORD_AUTH \
  --client-id "$CLIENT_ID" \
  --auth-parameters USERNAME="$USERNAME",PASSWORD="$PASSWORD" \
  --region us-east-1 \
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
