#!/usr/bin/env bash

SESSION_ID="${1:-sessao-1}"
PROMPT="${2:-Olá, qual a temperatura em Porto Alegre?}"
API_URL="https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat"

echo ">> Enviando requisição HTTP para o Agente:"
echo "   Endpoint: $API_URL"
echo "   Sessão:   $SESSION_ID"
echo "   Prompt:   $PROMPT"
echo ""

curl -s -X POST "$API_URL" \
  -H "Content-Type: application/json" \
  -d "{\"session_id\": \"$SESSION_ID\", \"prompt\": \"$PROMPT\"}" | jq .
