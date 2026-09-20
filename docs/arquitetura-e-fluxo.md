# Arquitetura e Fluxo do Agente de IA Serverless

Este documento descreve a arquitetura técnica, os recursos AWS envolvidos, a base de conhecimento vetorial (RAG), o ecossistema de autenticação, a camada de observabilidade com Langfuse e a governança financeira.

---

## 1. Visão Geral da Arquitetura

O agente adota uma arquitetura 100% **Serverless**, orientada a eventos, com validação criptográfica de tokens JWT na borda, persistência de memória, busca semântica em documentos via Amazon S3 e rastreamento completo de LLM via Langfuse:

```mermaid
flowchart TB
    subgraph Client["Cliente / Interface"]
        CLI["Script CLI / test_agent.sh"]
        HTTP["Frontend / Web / Mobile"]
    end

    subgraph AWS["AWS Cloud (us-east-1)"]
        subgraph Governance["Governança Financeira"]
            Budget["AWS Budgets\nAlerta: >= $0.01 USD\nDestinatário: e-mail"]
        end

        subgraph Auth["Provedor de Identidade (IdP)"]
            Cognito["Amazon Cognito User Pool\n(agent-users-pool)\nApp Client: agent-app-client"]
        end

        subgraph Ingress["Ponto de Entrada Seguro"]
            APIGW["Amazon API Gateway (HTTP API v2)\nRota: POST /chat\nJWT Authorizer (Cognito)"]
        end

        subgraph Compute["Computação Serverless"]
            Lambda["AWS Lambda\n(weather-agent-demo)\nPython 3.12 + Langfuse SDK"]
        end

        subgraph Storage["Armazenamento & Estado"]
            Dynamo["Amazon DynamoDB\n(agent_memory)"]
            S3["Amazon S3\n(agent-kb-<AWS_ACCOUNT_ID>)\nknowledge_base.json"]
        end

        subgraph AI["Inteligência Artificial (Bedrock)"]
            BedrockLLM["Amazon Nova Micro\n(amazon.nova-micro-v1:0)\nRaciocínio & Decisão"]
            BedrockEmbed["Amazon Titan Embeddings V2\n(amazon.titan-embed-text-v2:0)\nVetorização de Queries"]
        end

        subgraph Monitoring["Observabilidade AWS"]
            CW["Amazon CloudWatch Logs"]
        end
    end

    subgraph Observability["Observabilidade LLM Dedicada"]
        LangfuseCloud["Langfuse Cloud\n(cloud.langfuse.com)\nTraces, Spans, Tokens, Custos $"]
    end

    subgraph External["APIs Externas"]
        WeatherAPI["Open-Meteo API\n(Geocoding & Clima)"]
    end

    CLI -->|1. Login USER_PASSWORD_AUTH| Cognito
    Cognito -- Retorna JWT IdToken --> CLI
    CLI -->|2. POST /chat + Bearer JWT| APIGW

    HTTP -->|1. Login OAuth/JWT| Cognito
    Cognito -- Retorna JWT IdToken --> HTTP
    HTTP -->|2. POST /chat + Bearer JWT| APIGW

    APIGW -->|Validação Criptográfica do Token| APIGW
    APIGW -->|Se Válido: AWS_PROXY v2.0| Lambda

    Lambda <-->|Histórico de Diálogo (Sessão)| Dynamo
    Lambda <-->|ReAct Loop / Decisão de Tool| BedrockLLM
    Lambda -->|Geração de Vetor da Dúvida| BedrockEmbed
    Lambda -->|Download do Índice Vetorial| S3
    Lambda -->|Consulta Climática| WeatherAPI
    Lambda -.->|Logs Estruturados| CW
    Lambda -->|Telemetria (Traces, Spans, Tokens)| LangfuseCloud
```

---

## 2. Recursos AWS e Serviços Utilizados

| Recurso | Nome / Identificador | Finalidade | Modelo de Custo |
| :--- | :--- | :--- | :--- |
| **AWS Budgets** | `My Zero-Spend Budget` | Monitoramento contínuo de faturamento com alerta em `$0.01 USD`. | Gratuito (primeiros 2 budgets sem custo). |
| **Amazon Cognito** | `agent-users-pool` (`<COGNITO_USER_POOL_ID>`) | Provedor de identidade (IdP), emissão de tokens JWT para usuários. | Free Tier perpétuo: até 50.000 usuários ativos/mês (MAU). |
| **Amazon API Gateway** | `weather-agent-api` (`<API_GATEWAY_ID>`) | Roteamento HTTP, validação de tokens JWT (Authorizer) e bloqueio 401 na borda. | Free Tier: 1 milhão de chamadas gratuitas/mês. |
| **AWS Lambda** | `weather-agent-demo` | Executa a lógica do agente, loop ReAct, similaridade de cosseno, chamadas de tools e telemetria. | Free Tier: 1 milhão de requisições gratuitas/mês. |
| **Amazon S3** | `agent-kb-<AWS_ACCOUNT_ID>` | Armazenamento de baixo custo do arquivo de índice e vetores da base de conhecimento (`knowledge_base.json`). | Free Tier: 5 GB de armazenamento padrão. |
| **Amazon DynamoDB** | `agent_memory` | Armazena o histórico serializado de turnos de diálogo indexado por `session_id`. | Free Tier perpétuo: até 25 GB de dados e 200M requisições/mês. |
| **Amazon Bedrock (LLM)** | `amazon.nova-micro-v1:0` | Modelo de fundação para raciocínio agêntico e síntese de respostas. | Pay-per-token: frações minúsculas de centavo por milhão de tokens. |
| **Amazon Bedrock (Embeddings)** | `amazon.titan-embed-text-v2:0` | Gera vetores normalizados de 512 dimensões para busca semântica (RAG). | Pay-per-token: ~$0.00002 por 1k tokens. |
| **Langfuse Cloud** | Projeto `agents-poc` | Rastreamento distribuído de LLM, custo por requisição, latência e árvore de chamadas. | Hobby Plan: 50.000 observações/mês gratuitas perpétuas. |
| **AWS IAM** | `agent-lambda-role` | Permissões de menor privilégio para Bedrock, S3, DynamoDB e CloudWatch. | Gratuito. |
| **Amazon CloudWatch** | `/aws/lambda/weather-agent-demo` | Logs de execução do agente e rastreamento de invocações. | Free Tier: 5 GB de logs. |

---

## 3. Diagrama de Sequência Completo (Autenticação + RAG + Telemetria)

```mermaid
sequenceDiagram
    autonumber
    actor User as Usuário / Cliente
    participant Cognito as Amazon Cognito (IdP)
    participant APIGW as API Gateway (JWT Authorizer)
    participant Lambda as AWS Lambda (Handler)
    participant Dynamo as DynamoDB (agent_memory)
    participant Bedrock as Bedrock (Nova Micro)
    participant Embed as Bedrock (Titan Embeddings V2)
    participant S3 as Amazon S3 (knowledge_base.json)
    participant Langfuse as Langfuse Cloud (cloud.langfuse.com)

    Note over User,Cognito: 1. Autenticação Prévia
    User->>Cognito: Inicia sessão (Username + Password)
    Cognito-->>User: Retorna JWT IdToken (RS256)

    Note over User,APIGW: 2. Requisição Segura
    User->>APIGW: POST /chat (Header: Authorization Bearer JWT)
    
    alt Token Ausente ou Inválido
        APIGW-->>User: 401 Unauthorized (bloqueio imediato na borda)
    else Token Válido
        APIGW->>Lambda: Dispara evento AWS_PROXY v2.0
        
        Note over Lambda,Langfuse: Inicia Root Trace (propagate_attributes)
        Lambda->>Dynamo: GetItem(session_id)
        Dynamo-->>Lambda: Retorna mensagens anteriores
        Lambda->>Lambda: Anexa prompt do usuário

        rect rgb(255, 250, 240)
            note over Lambda,Bedrock: Loop ReAct - Decisão
            Lambda->>Bedrock: converse(messages, system, toolConfig)
            Bedrock-->>Lambda: stopReason = "tool_use" (search_knowledge_base)
        end

        rect rgb(240, 255, 240)
            note over Lambda,S3: Execução de Tool (RAG)
            Lambda->>Embed: Gera vetor da pergunta
            Embed-->>Lambda: Vetor 512d
            Lambda->>S3: get_object(knowledge_base.json)
            S3-->>Lambda: Documentos e embeddings
            Lambda->>Lambda: Similaridade de cosseno (Top Chunks)
        end

        rect rgb(255, 250, 240)
            note over Lambda,Bedrock: Síntese Final
            Lambda->>Bedrock: converse(messages + toolResult)
            Bedrock-->>Lambda: stopReason = "end_turn" + contagem de tokens
        end

        Lambda->>Dynamo: PutItem(session_id, histórico atualizado)
        
        Note over Lambda,Langfuse: Flush de Telemetria (Traces, Spans, Tokens, Custos)
        Lambda->>Langfuse: Envio síncrono de observações (langfuse.flush())

        Lambda-->>APIGW: HTTP 200 { session_id, response }
        APIGW-->>User: Resposta JSON final
    end
```

---

## 4. Diagrama da Árvore de Rastreamento (Langfuse Spans)

```mermaid
flowchart TD
    Trace["Trace: agent-conversation\n(session_id: 'sessao-demo', input: prompt, output: resposta final)"]
    
    Trace --> Gen1["Generation: bedrock-step-1\n(Model: amazon.nova-micro-v1:0)\nOutput: toolUse\nUsage: Input/Output Tokens"]
    Trace --> ToolSpan["Span: tool-search_knowledge_base\n(Input: query)\n(Output: top 2 documentos com score)\nLatência de Recuperação"]
    Trace --> Gen2["Generation: bedrock-step-2\n(Model: amazon.nova-micro-v1:0)\nOutput: Resposta final elaborada\nUsage: Input/Output Tokens\nCálculo de Custo em $"]
```
