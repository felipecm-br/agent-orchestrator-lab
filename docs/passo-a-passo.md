# Guia Passo a Passo: Construção do Agente Serverless no Amazon Bedrock

Este documento detalha todos os passos executados para configurar, construir, proteger, monitorar e testar o agente de IA Serverless com suporte a:
- **Tool Calling & Loop ReAct** (Amazon Bedrock Nova Micro).
- **Memória Conversacional** (Amazon DynamoDB).
- **Exposição Segura via HTTP API** (Amazon API Gateway v2).
- **Autenticação JWT** (Amazon Cognito User Pool).
- **RAG Serverless com Custo Zero** (Amazon S3 + Bedrock Titan Embeddings V2).
- **Observabilidade & Tracing de LLM** (Langfuse Cloud).
- **Trava de Segurança Financeira** (AWS Budgets).

---

## 1. Configuração e Autenticação no AWS CLI

1. **Criação do Usuário IAM:**
   - Criado usuário IAM (`iam-agent`) no console AWS com permissões para gerenciar Bedrock, Lambda, DynamoDB, API Gateway, Cognito, S3, CloudWatch e Budgets.
   - Gerada uma chave de acesso para Command Line Interface (CLI): `AWS_ACCESS_KEY_ID` e `AWS_SECRET_ACCESS_KEY`.

2. **Configuração da Máquina Local:**
   - Executado `aws configure` definindo:
     - **Região:** `us-east-1` (US East - N. Virginia), por ter o maior catálogo de modelos e menor custo de inferência.
     - **Formato de saída:** `json`.

3. **Verificação de Identidade e Teste de Modelo:**
   - Executado `aws sts get-caller-identity`.
   - Testada a chamada inicial de inferência no Bedrock usando a API unificada `converse` com o modelo **Amazon Nova Micro** (`amazon.nova-micro-v1:0`):
     ```bash
     aws bedrock-runtime converse \
       --model-id "amazon.nova-micro-v1:0" \
       --messages '[{"role": "user", "content": [{"text": "Olá!"}]}]' \
       --region us-east-1
     ```

---

## 2. Configuração do Orçamento de Segurança (AWS Budgets)

Para garantir proteção absoluta contra cobranças inesperadas:
- **Orçamento:** `My Zero-Spend Budget`
- **Limite:** `$1.00 USD/mês`
- **Threshold de Alarme:** `$0.01 USD` (dispara notificação por e-mail no primeiro centavo de gasto real).
- **Destinatário:** Notificação configurada para `<SEU_EMAIL>`.

---

## 3. Provisionamento da Tabela de Memória (Amazon DynamoDB)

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

## 4. Configuração de Permissões (AWS IAM Role)

Role: `agent-lambda-role` (entidade de confiança: `lambda.amazonaws.com`).

Políticas anexadas:
- `AWSLambdaBasicExecutionRole` (gravação de logs no CloudWatch).
- `AgentBedrockDynamoPolicy`: permissões para `bedrock:InvokeModel` e leitura/escrita na tabela `agent_memory`.
- `AgentS3KnowledgeBasePolicy`: permissões de `s3:GetObject` e `s3:ListBucket` no bucket `agent-kb-<AWS_ACCOUNT_ID>`.

---

## 5. Implementação do RAG Serverless via Amazon S3

Substituindo bancos vetoriais caros (como OpenSearch Serverless) por cálculo de cosseno direto na Lambda com custo $0:

1. **Criação do Bucket S3:**
   ```bash
   aws s3 mb s3://agent-kb-<AWS_ACCOUNT_ID> --region us-east-1
   ```

2. **Ingestão e Vetorização de Documentos (`ingest_kb.py`):**
   - Cria documentos com políticas de trabalho remoto, reembolso e suporte de TI.
   - Gera vetores normalizados de 512 dimensões via **Amazon Titan Text Embeddings V2** (`amazon.titan-embed-text-v2:0`).
   - Salva o índice em `s3://$KB_BUCKET/knowledge_base.json` (configure `KB_BUCKET=agent-kb-<AWS_ACCOUNT_ID>` no ambiente local e nas variáveis da Lambda).

---

## 6. Provedor de Identidade e Autenticação (Amazon Cognito)

1. **Criação do Cognito User Pool:**
   - Pool ID: `<COGNITO_USER_POOL_ID>`
   - Client ID: `<COGNITO_APP_CLIENT_ID>` (sem segredo para SPAs, CLI e Mobile).
2. **Criação de Usuário de Teste:**
   - Usuário: `testuser` com senha permanente definida.

---

## 7. Exposição via Amazon API Gateway com JWT Authorizer

1. **HTTP API v2:** `weather-agent-api` (`<API_GATEWAY_ID>`).
2. **Integração:** `AWS_PROXY` (Payload v2.0) apontando para a Lambda `weather-agent-demo`.
3. **JWT Authorizer:** Conectado ao User Pool do Cognito validando o header `Authorization: Bearer <token>` na borda.
4. **Rota Protegida:** `POST /chat`. Chamadas sem token recebem `HTTP 401 Unauthorized` na borda sem invocar a Lambda.

---

## 8. Observabilidade & Tracing com Langfuse Cloud

1. **Armazenamento Seguro de Segredos:**
   - As chaves de API (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`) ficam salvas no `.env` local protegido pelo `.gitignore`.
   - Injetadas nas Variáveis de Ambiente da Lambda via AWS CLI.
   - Configurada a URL correta da região Global/Europa: `LANGFUSE_BASE_URL="https://cloud.langfuse.com"`.

2. **Empacotamento de Binários Compatíveis com Linux Lambda:**
   - Baixados wheels compatíveis com `manylinux2014_x86_64` para Python 3.12:
     ```bash
     pip install --platform manylinux2014_x86_64 --target ./package --implementation cp --python-version 3.12 --only-binary=:all: -q langfuse
     ```

3. **Instrumentação Idiomática Langfuse v3 no Código ([`lambda_function.py`](../lambda_function.py)):**
   - Propagação de contexto: `with propagate_attributes(session_id=session_id):`
   - Trace raiz: `with langfuse.start_as_current_observation(name="agent-conversation", ...)`
   - Spans de Ferramentas: `with langfuse.start_as_current_observation(name=f"tool-{name}", as_type="span", ...)`
   - Spans de Inferência: `with langfuse.start_as_current_observation(name=f"bedrock-step-{step}", as_type="generation", ...)`
   - Despacho da telemetria: `langfuse.flush()`.

---

## 9. Testes e Validações de Ponta a Ponta

Executados através do script utilitário [`test_agent.sh`](../test_agent.sh), fornecendo as configurações via variáveis de ambiente:

```bash
export API_URL="https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat"
export COGNITO_CLIENT_ID="<COGNITO_APP_CLIENT_ID>"
export COGNITO_USER="testuser"
export COGNITO_PASS="<SUA_SENHA>"

# 1. Consulta RAG (Home Office)
./test_agent.sh "sessao-demo" "Quantos dias por semana posso fazer home office?"

# 2. Consulta RAG com Memória (Reembolso de Despesas)
./test_agent.sh "sessao-demo" "E quanto a reembolso de almoço em viagem?"

# 3. Consulta de Clima na mesma sessão (Multi-Tool)
./test_agent.sh "sessao-demo" "Como está o clima em Manaus agora?"
```

- **Resultados Validados:**
  - `HTTP 200 OK` para todas as requisições autenticadas.
  - Bloqueio imediato `HTTP 401` para requisições sem JWT válido.
  - Memória de conversação contextual preservada entre múltiplos turnos.
  - Painel do Langfuse Cloud recebendo traces, spans de tools, contagem de tokens de entrada/saída e custos em dólares sem nenhum erro.
