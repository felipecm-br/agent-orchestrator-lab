# Guia Passo a Passo: Construção do Agente Serverless no Amazon Bedrock

Este documento detalha todos os passos executados para configurar, construir, fazer o deploy e testar o agente de IA Serverless com suporte a **Tool Calling**, **Memória Conversacional**, **Exposição via HTTP API** e **Autenticação JWT com Amazon Cognito** utilizando serviços da AWS com foco em custo mínimo.

---

## 1. Configuração e Autenticação no AWS CLI

1. **Criação do Usuário IAM:**
   - Criado usuário IAM (`iam-agent`) no console AWS com permissões para gerenciar Bedrock, Lambda, DynamoDB, API Gateway, Cognito e CloudWatch.
   - Gerada uma chave de acesso para Command Line Interface (CLI): `AWS_ACCESS_KEY_ID` e `AWS_SECRET_ACCESS_KEY`.

2. **Configuração da Máquina Local:**
   - Executado `aws configure` definindo:
     - **Região:** `us-east-1` (US East - N. Virginia).
     - **Formato de saída:** `json`.

3. **Verificação de Identidade e Acesso:**
   - Executado `aws sts get-caller-identity`.
   - Testada a chamada inicial de inferência no Bedrock usando a API unificada `converse` com o modelo **Amazon Nova Micro** (`amazon.nova-micro-v1:0`):
     ```bash
     aws bedrock-runtime converse \
       --model-id "amazon.nova-micro-v1:0" \
       --messages '[{"role": "user", "content": [{"text": "Olá!"}]}]' \
       --region us-east-1
     ```

---

## 2. Provisionamento da Tabela de Memória (Amazon DynamoDB)

- **Tabela:** `agent_memory`
- **Partition Key:** `session_id` (String)
- **Modo de faturamento:** `PAY_PER_REQUEST` (On-demand, sem custo fixo mensal)
- **Comando executado:**
  ```bash
  aws dynamodb create-table \
    --table-name agent_memory \
    --attribute-definitions AttributeName=session_id,AttributeType=S \
    --key-schema AttributeName=session_id,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST \
    --region us-east-1
  ```

---

## 3. Configuração de Permissões (AWS IAM Role)

1. **Criação da Role:**
   - Nome: `agent-lambda-role`
   - Entidade de confiança: `lambda.amazonaws.com`.

2. **Anexação de Políticas:**
   - `AWSLambdaBasicExecutionRole` (para escrita de logs).
   - Política inline `AgentBedrockDynamoPolicy`:
     - `bedrock:InvokeModel` e `bedrock:InvokeModelWithResponseStream` em `*`.
     - `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem` na tabela `arn:aws:dynamodb:us-east-1:*:table/agent_memory`.

---

## 4. Desenvolvimento do Código do Agente (Python)

Arquivo principal: [`lambda_function.py`](../lambda_function.py)

Componentes:
- **Ferramenta `get_weather`:** Consulta geocodificação e clima via [Open-Meteo](https://open-meteo.com/) usando `urllib.request`.
- **Gerenciamento de Memória:** Carrega e persiste turnos de mensagens no DynamoDB (janela deslizante de 20 mensagens).
- **Loop Agêntico ReAct (Reason + Act):** Envia mensagens e especificação de ferramentas para `bedrock_client.converse`. Quando `stopReason == "tool_use"`, executa a função local e devolve `toolResult` até `end_turn`.

---

## 5. Empacotamento e Deploy (AWS Lambda)

1. **Compactação:**
   ```bash
   zip -q function.zip lambda_function.py
   ```

2. **Criação da Função:**
   ```bash
   aws lambda create-function \
     --function-name weather-agent-demo \
     --runtime python3.12 \
     --role arn:aws:iam::<AWS_ACCOUNT_ID>:role/agent-lambda-role \
     --handler lambda_function.lambda_handler \
     --zip-file fileb://function.zip \
     --timeout 30 \
     --memory-size 256 \
     --region us-east-1
   ```

---

## 6. Provedor de Identidade e Autenticação (Amazon Cognito)

Para emitir tokens JWT e proteger os endpoints contra acessos não autorizados:

1. **Criação do Cognito User Pool:**
   ```bash
   aws cognito-idp create-user-pool \
     --pool-name "agent-users-pool" \
     --policies '{"PasswordPolicy":{"MinimumLength":8,"RequireUppercase":true,"RequireLowercase":true,"RequireNumbers":true,"RequireSymbols":false}}' \
     --auto-verified-attributes email \
     --region us-east-1
   ```
   *ID gerado:* `<COGNITO_USER_POOL_ID>`

2. **Criação do App Client (sem secret, para SPA / CLI / Mobile):**
   ```bash
   aws cognito-idp create-user-pool-client \
     --user-pool-id "<COGNITO_USER_POOL_ID>" \
     --client-name "agent-app-client" \
     --no-generate-secret \
     --explicit-auth-flows "ALLOW_USER_PASSWORD_AUTH" "ALLOW_REFRESH_TOKEN_AUTH" "ALLOW_USER_SRP_AUTH" \
     --region us-east-1
   ```
   *Client ID gerado:* `<COGNITO_APP_CLIENT_ID>`

3. **Criação do Usuário de Teste:**
   ```bash
   aws cognito-idp admin-create-user \
     --user-pool-id "<COGNITO_USER_POOL_ID>" \
     --username "testuser" \
     --user-attributes Name=email,Value="testuser@example.com" Name=email_verified,Value=true \
     --message-action SUPPRESS \
     --region us-east-1

   aws cognito-idp admin-set-user-password \
     --user-pool-id "<COGNITO_USER_POOL_ID>" \
     --username "testuser" \
     --password "<COGNITO_USER_PASSWORD>" \
     --permanent \
     --region us-east-1
   ```

---

## 7. Exposição via Amazon API Gateway com JWT Authorizer

1. **Criação da HTTP API:**
   ```bash
   aws apigatewayv2 create-api \
     --name "weather-agent-api" \
     --protocol-type HTTP \
     --cors-configuration '{"AllowOrigins":["*"],"AllowMethods":["POST","GET","OPTIONS"],"AllowHeaders":["content-type","authorization"]}' \
     --region us-east-1
   ```
   *API ID:* `<API_GATEWAY_ID>`

2. **Criação da Integração AWS_PROXY com a Lambda:**
   ```bash
   aws apigatewayv2 create-integration \
     --api-id <API_GATEWAY_ID> \
     --integration-type AWS_PROXY \
     --integration-uri arn:aws:lambda:us-east-1:<AWS_ACCOUNT_ID>:function:weather-agent-demo \
     --payload-format-version "2.0" \
     --region us-east-1
   ```

3. **Criação do JWT Authorizer vinculado ao Cognito:**
   ```bash
   aws apigatewayv2 create-authorizer \
     --api-id <API_GATEWAY_ID> \
     --name "CognitoJWTAuthorizer" \
     --authorizer-type JWT \
     --identity-source '$request.header.Authorization' \
     --jwt-configuration '{"Audience":["<COGNITO_APP_CLIENT_ID>"],"Issuer":"https://cognito-idp.us-east-1.amazonaws.com/<COGNITO_USER_POOL_ID>"}' \
     --region us-east-1
   ```

4. **Criação da Rota `POST /chat` Protegida com o Authorizer:**
   ```bash
   aws apigatewayv2 create-route \
     --api-id <API_GATEWAY_ID> \
     --route-key "POST /chat" \
     --target "integrations/q26mcy5" \
     --authorization-type JWT \
     --authorizer-id "qa8l1p" \
     --region us-east-1

   aws apigatewayv2 create-stage \
     --api-id <API_GATEWAY_ID> \
     --stage-name '$default' \
     --auto-deploy \
     --region us-east-1
   ```

5. **Permissão de Invocação:**
   ```bash
   aws lambda add-permission \
     --function-name weather-agent-demo \
     --statement-id "ApiGatewayInvoke" \
     --action "lambda:InvokeFunction" \
     --principal "apigateway.amazonaws.com" \
     --source-arn "arn:aws:execute-api:us-east-1:<AWS_ACCOUNT_ID>:<API_GATEWAY_ID>/*/*/chat" \
     --region us-east-1
   ```

---

## 8. Testes e Validações de Segurança

Endpoint: `POST https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat`

### Cenário 1: Chamada sem Token (Bloqueio na Borda)
```bash
curl -i -X POST https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id": "teste", "prompt": "Qual o clima em Madrid?"}'
```
- **Resultado:** Retorno imediato `HTTP/2 401 Unauthorized` sem invocar a Lambda nem gerar custos de computação.

### Cenário 2: Chamada Autenticada via [`test_agent.sh`](../test_agent.sh)
```bash
./test_agent.sh "sessao-auth-demo" "Qual a temperatura em Roma?"
./test_agent.sh "sessao-auth-demo" "E em Madri? Qual das duas capitais está mais quente?"
```
- **Resultado:** Autenticação automática no Cognito, emissão do JWT, autorização no API Gateway (`HTTP 200`), invocação de tool e preservação da memória comparativa.
