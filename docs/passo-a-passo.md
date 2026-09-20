# Guia Passo a Passo: Construção do Agente Serverless no Amazon Bedrock

Este documento detalha todos os passos executados para configurar, construir, fazer o deploy e testar o agente de IA Serverless com suporte a **Tool Calling**, **Memória Conversacional**, **Exposição via HTTP API**, **Autenticação JWT com Amazon Cognito** e **RAG Serverless via Amazon S3 + Titan Embeddings V2**.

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

3. **Execução da Ingestão:**
   ```bash
   python3 ingest_kb.py
   ```

---

## 5. Desenvolvimento do Código do Agente (Python)

Arquivo principal: [`lambda_function.py`](../lambda_function.py)

Componentes implementados:
- **Ferramenta `get_weather`:** Consulta previsão do tempo em tempo real via [Open-Meteo](https://open-meteo.com/).
- **Ferramenta `search_knowledge_base` (RAG):**
  - Recebe a dúvida do usuário.
  - Gera o embedding da query via `amazon.titan-embed-text-v2:0`.
  - Baixa e faz cache em memória dos vetores do S3.
  - Calcula a similaridade de cosseno via produto escalar vetorial e retorna os top 2 trechos mais aderentes.
- **Gerenciamento de Memória:** Carrega e persiste turnos de mensagens no DynamoDB (janela deslizante de 20 mensagens).
- **Loop Agêntico ReAct:** Orquestra ferramentas e raciocínio com o Amazon Nova Micro.

---

## 6. Provedor de Identidade e Autenticação (Amazon Cognito)

1. **Criação do Cognito User Pool:**
   - Pool ID: `<COGNITO_USER_POOL_ID>`
   - Client ID: `<COGNITO_APP_CLIENT_ID>` (sem segredo para SPAs/CLI).
2. **Criação de Usuário de Teste:**
   - Usuário: `testuser` com senha permanente.

---

## 7. Exposição via Amazon API Gateway com JWT Authorizer

1. **HTTP API v2:** `weather-agent-api` (`<API_GATEWAY_ID>`).
2. **Integração:** `AWS_PROXY` (Payload v2.0) apontando para a Lambda `weather-agent-demo`.
3. **JWT Authorizer:** Conectado ao User Pool do Cognito validando o header `Authorization: Bearer <token>` na borda.
4. **Rota Protegida:** `POST /chat`.

---

## 8. Testes e Validações

Executados através do script automatizado [`test_agent.sh`](../test_agent.sh):

1. **RAG (Trabalho Remoto):**
   - Pergunta: *"Quantos dias por semana eu posso fazer home office e qual o valor do auxílio?"*
   - Resposta: O agente consultou `search_knowledge_base` e respondeu com exatidão: até 3 dias por semana e R$ 150,00 de auxílio.
2. **RAG (Reembolso de Despesas):**
   - Pergunta: *"E quanto a refeição em viagens? Posso pedir reembolso de cerveja?"*
   - Resposta: O agente buscou as regras e informou que bebidas alcoólicas não são reembolsáveis.
3. **Multi-Tool (Clima na mesma sessão):**
   - Pergunta: *"Mudando de assunto, como está o clima em Manaus agora?"*
   - Resposta: O agente mudou para a tool `get_weather` e retornou a temperatura e umidade de Manaus.
