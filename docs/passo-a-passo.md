# Guia Passo a Passo: Construção do Agente Serverless no Amazon Bedrock

Este documento detalha todos os passos executados para configurar, construir, fazer o deploy e testar o agente de IA Serverless com suporte a **Tool Calling**, **Memória Conversacional**, **Exposição via HTTP API**, **Autenticação JWT com Amazon Cognito**, **RAG Serverless via Amazon S3** e **Observabilidade & Tracing com Langfuse**.

---

## 1. Configuração e Autenticação no AWS CLI

1. **Criação do Usuário IAM:**
   - Criado usuário IAM (`iam-agent`) no console AWS com permissões para gerenciar Bedrock, Lambda, DynamoDB, API Gateway, Cognito, S3 e CloudWatch.
   - Gerada uma chave de acesso para Command Line Interface (CLI): `AWS_ACCESS_KEY_ID` e `AWS_SECRET_ACCESS_KEY`.

2. **Configuração da Máquina Local:**
   - Executado `aws configure` definindo:
     - **Região:** `us-east-1` (US East - N. Virginia).
     - **Formato de saída:** `json`.

3. **Verificação de Identidade e Acesso:**
   - Executado `aws sts get-caller-identity`.
   - Testada a chamada inicial de inferência no Bedrock usando a API unificada `converse` com o modelo **Amazon Nova Micro** (`amazon.nova-micro-v1:0`).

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

Role: `agent-lambda-role` (entidade de confiança: `lambda.amazonaws.com`).

Políticas anexadas:
- `AWSLambdaBasicExecutionRole` (logs no CloudWatch).
- `AgentBedrockDynamoPolicy`: permissões para `bedrock:InvokeModel` e leitura/escrita na tabela `agent_memory`.
- `AgentS3KnowledgeBasePolicy`: permissões de `s3:GetObject` e `s3:ListBucket` no bucket da base de conhecimento.

---

## 4. Implementação do RAG Serverless via Amazon S3

Para manter o custo em $0 sem utilizar serviços caros como OpenSearch Serverless:

1. **Criação do Bucket S3:**
   ```bash
   aws s3 mb s3://agent-kb-<AWS_ACCOUNT_ID> --region us-east-1
   ```

2. **Script de Ingestão de Documentos (`ingest_kb.py`):**
   - Cria documentos com políticas de trabalho remoto, reembolso e suporte de TI.
   - Gera vetores de embeddings normalizados de 512 dimensões via modelo **Amazon Titan Text Embeddings V2** (`amazon.titan-embed-text-v2:0`).
   - Salva o índice em `s3://agent-kb-<AWS_ACCOUNT_ID>/knowledge_base.json`.

---

## 5. Provedor de Identidade e Autenticação (Amazon Cognito)

1. **Criação do Cognito User Pool:**
   - Pool ID: `<COGNITO_USER_POOL_ID>`
   - Client ID: `<COGNITO_APP_CLIENT_ID>`
2. **Criação de Usuário de Teste:**
   - Usuário: `testuser` com senha permanente definida.

---

## 6. Exposição via Amazon API Gateway com JWT Authorizer

1. **HTTP API v2:** `weather-agent-api` (`<API_GATEWAY_ID>`).
2. **Integração:** `AWS_PROXY` (Payload v2.0) apontando para a Lambda `weather-agent-demo`.
3. **JWT Authorizer:** Conectado ao User Pool do Cognito validando o header `Authorization: Bearer <token>` na borda.
4. **Rota Protegida:** `POST /chat`.

---

## 7. Observabilidade & Tracing com Langfuse

Para rastreamento de custos por token, latência de tools e inspeção do raciocínio agêntico:

1. **Configuração de Variáveis de Ambiente na Lambda:**
   - `LANGFUSE_PUBLIC_KEY`: Chave pública do projeto Langfuse.
   - `LANGFUSE_SECRET_KEY`: Chave secreta do projeto Langfuse.
   - `LANGFUSE_HOST`: Endpoint de ingestão do Langfuse (`https://us.cloud.langfuse.com` ou `https://cloud.langfuse.com`).
   - Configurado via `aws lambda update-function-configuration` (chaves protegidas e fora do Git).

2. **Instalação dos Binários Compatíveis com AWS Lambda:**
   - Instalados os wheels pré-compilados para Linux x86_64:
     ```bash
     pip install --platform manylinux2014_x86_64 --target ./package --implementation cp --python-version 3.12 --only-binary=:all: -q langfuse
     ```

3. **Instrumentação no Código Python ([`lambda_function.py`](../lambda_function.py)):**
   - Propagação de sessão: `with propagate_attributes(session_id=session_id):`
   - Trace raiz: `with langfuse.start_as_current_observation(name="agent-conversation", ...)`
   - Spans de Ferramentas: `with langfuse.start_as_current_observation(name=f"tool-{name}", as_type="span", ...)`
   - Spans de Inferência: `with langfuse.start_as_current_observation(name=f"bedrock-step-{step}", as_type="generation", model="amazon.nova-micro-v1:0", ...)` com detalhamento de tokens.
   - Envio de telemetria síncrono: `langfuse.flush()`.

---

## 8. Testes e Validações

Executados através do script utilitário [`test_agent.sh`](../test_agent.sh):

```bash
./test_agent.sh "sessao-langfuse-final" "Qual é o horário de atendimento do suporte de TI e como aciono o plantão?"
./test_agent.sh "sessao-langfuse-final" "Obrigado! E como está o clima em Fortaleza agora?"
```

- **Resultados:**
  - Autenticação Cognito bem-sucedida.
  - RAG consultado para a política de TI.
  - Clima consultado para Fortaleza.
  - Memória conversacional mantida entre os turnos.
  - **Traces, Spans, contagem de tokens e custos em dólar sincronizados no dashboard do Langfuse Cloud.**
