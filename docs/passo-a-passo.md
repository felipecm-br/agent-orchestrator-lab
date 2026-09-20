# Guia Passo a Passo: Construção do Agente Serverless no Amazon Bedrock

Este documento detalha todos os passos executados para configurar, construir, fazer o deploy e testar o agente de IA Serverless com suporte a **Tool Calling**, **Memória Conversacional** e **Exposição via HTTP API** utilizando serviços da AWS com foco em custo mínimo.

---

## 1. Configuração e Autenticação no AWS CLI

1. **Criação do Usuário IAM:**
   - Criado usuário IAM (`iam-agent`) no console AWS com permissões para gerenciar Bedrock, Lambda, DynamoDB, API Gateway e CloudWatch.
   - Gerada uma chave de acesso para Command Line Interface (CLI): `AWS_ACCESS_KEY_ID` e `AWS_SECRET_ACCESS_KEY`.

2. **Configuração da Máquina Local:**
   - Executado `aws configure` definindo:
     - **Região:** `us-east-1` (US East - N. Virginia), escolhida pela maior disponibilidade de modelos e menores custos de inferência.
     - **Formato de saída:** `json`.

3. **Verificação de Identidade e Acesso:**
   - Executado `aws sts get-caller-identity` para confirmar que o perfil local estava autenticado.
   - Testada a chamada inicial de inferência no Bedrock usando a API unificada `converse` com o modelo **Amazon Nova Micro** (`amazon.nova-micro-v1:0`):
     ```bash
     aws bedrock-runtime converse \
       --model-id "amazon.nova-micro-v1:0" \
       --messages '[{"role": "user", "content": [{"text": "Olá!"}]}]' \
       --region us-east-1
     ```

---

## 2. Provisionamento da Tabela de Memória (Amazon DynamoDB)

Para persistir o histórico da conversa entre turnos por sessão:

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

A função Lambda precisa de permissões para interagir com Bedrock, DynamoDB e CloudWatch:

1. **Criação da Role:**
   - Nome: `agent-lambda-role`
   - Entidade de confiança: `lambda.amazonaws.com`.

2. **Anexação de Políticas:**
   - Política gerenciada `AWSLambdaBasicExecutionRole` (para escrita de logs).
   - Política inline `AgentBedrockDynamoPolicy`:
     - `bedrock:InvokeModel` e `bedrock:InvokeModelWithResponseStream` em `*`.
     - `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem` na tabela `arn:aws:dynamodb:us-east-1:*:table/agent_memory`.

---

## 4. Desenvolvimento do Código do Agente (Python)

Arquivo principal: [`lambda_function.py`](../lambda_function.py)

Componentes implementados:
- **Ferramenta `get_weather`:**
  - Consulta geocodificação e previsão de tempo em tempo real consumindo a API aberta da [Open-Meteo](https://open-meteo.com/) usando a biblioteca padrão do Python (`urllib.request`), sem dependências externas adicionais.
- **Gerenciamento de Memória:**
  - Carrega mensagens anteriores da chave `session_id` no DynamoDB.
  - Trunca as mensagens mais antigas (limite em 20 mensagens) para otimizar custo e janela de contexto.
  - Grava o estado atualizado após cada rodada de resposta.
- **Loop Agêntico ReAct (Reason + Act):**
  - Envia mensagens e especificação de ferramentas para `bedrock_client.converse`.
  - Quando o modelo retorna `stopReason == "tool_use"`, a Lambda executa a função Python correspondente e devolve o `toolResult` ao modelo.
  - O loop itera até que o modelo conclua o raciocínio com a resposta final ao usuário (`end_turn`).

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

## 6. Exposição Pública via Amazon API Gateway (HTTP API v2)

Para permitir que qualquer cliente HTTP (web, mobile, curl) se conecte ao agente com CORS habilitado:

1. **Criação da HTTP API:**
   ```bash
   aws apigatewayv2 create-api \
     --name "weather-agent-api" \
     --protocol-type HTTP \
     --cors-configuration '{"AllowOrigins":["*"],"AllowMethods":["POST","GET","OPTIONS"],"AllowHeaders":["content-type"]}' \
     --region us-east-1
   ```

2. **Criação da Integração AWS_PROXY com a Lambda:**
   ```bash
   aws apigatewayv2 create-integration \
     --api-id <API_GATEWAY_ID> \
     --integration-type AWS_PROXY \
     --integration-uri arn:aws:lambda:us-east-1:<AWS_ACCOUNT_ID>:function:weather-agent-demo \
     --payload-format-version "2.0" \
     --region us-east-1
   ```

3. **Criação da Rota `POST /chat` e Stage `$default`:**
   ```bash
   aws apigatewayv2 create-route \
     --api-id <API_GATEWAY_ID> \
     --route-key "POST /chat" \
     --target "integrations/q26mcy5" \
     --region us-east-1

   aws apigatewayv2 create-stage \
     --api-id <API_GATEWAY_ID> \
     --stage-name '$default' \
     --auto-deploy \
     --region us-east-1
   ```

4. **Permissão para o API Gateway Invocar a Lambda:**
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

## 7. Testes e Validações

Endpoint HTTP de Produção:  
`POST https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat`

Utilizando o script utilitário [`test_agent.sh`](../test_agent.sh) ou `curl`:

```bash
curl -X POST https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "sessao-web-1",
    "prompt": "Qual é a temperatura em Belo Horizonte agora?"
  }'
```

### Casos de teste validados com sucesso:
1. **Invocação de Tool via HTTP:**
   - Pergunta: *"Qual é a temperatura em Belo Horizonte agora?"*
   - Resposta: O agente consultou a Open-Meteo e retornou **22,9°C** com umidade de 54%.
2. **Continuidade de Memória:**
   - Pergunta: *"E no Rio de Janeiro? Qual está mais quente?"*
   - Resposta: O agente recuperou o contexto de Belo Horizonte do DynamoDB, buscou os dados do Rio de Janeiro (**23,8°C**) e respondeu que o Rio de Janeiro estava mais quente.
