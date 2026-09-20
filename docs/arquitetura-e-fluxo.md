# Arquitetura e Fluxo do Agente de IA Serverless

Este documento descreve a arquitetura técnica, os recursos AWS envolvidos, a base de conhecimento vetorial (RAG) e os fluxos de execução sequencial do agente inteligente.

---

## 1. Visão Geral da Arquitetura

O agente adota uma arquitetura 100% **Serverless**, orientada a eventos, com autenticação JWT na borda, persistência de memória e busca semântica em documentos via Amazon S3:

```mermaid
flowchart TB
    subgraph Client["Cliente / Interface"]
        CLI["Script CLI / test_agent.sh"]
        HTTP["Frontend / Web / Mobile"]
    end

    subgraph AWS["AWS Cloud (us-east-1)"]
        subgraph Auth["Provedor de Identidade (IdP)"]
            Cognito["Amazon Cognito User Pool\n(agent-users-pool)\nApp Client: agent-app-client"]
        end

        subgraph Ingress["Ponto de Entrada Seguro"]
            APIGW["Amazon API Gateway (HTTP API v2)\nRota: POST /chat\nJWT Authorizer (Cognito)"]
        end

        subgraph Compute["Computação Serverless"]
            Lambda["AWS Lambda\n(weather-agent-demo)\nPython 3.12"]
        end

        subgraph Storage["Armazenamento & Estado"]
            Dynamo["Amazon DynamoDB\n(agent_memory)"]
            S3["Amazon S3\n(agent-kb-<AWS_ACCOUNT_ID>)\nknowledge_base.json"]
        end

        subgraph AI["Inteligência Artificial (Bedrock)"]
            BedrockLLM["Amazon Nova Micro\n(amazon.nova-micro-v1:0)\nRaciocínio & Decisão"]
            BedrockEmbed["Amazon Titan Embeddings V2\n(amazon.titan-embed-text-v2:0)\nVetorização de Queries"]
        end

        subgraph Monitoring["Observabilidade"]
            CW["Amazon CloudWatch Logs"]
        end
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
    Lambda -.->|Logs de Execução| CW
```

---

## 2. Recursos AWS Utilizados

| Recurso | Nome / Identificador | Finalidade | Modelo de Custo |
| :--- | :--- | :--- | :--- |
| **Amazon Cognito** | `agent-users-pool` (`<COGNITO_USER_POOL_ID>`) | Provedor de identidade (IdP), emissão de tokens JWT para usuários. | Free Tier perpétuo: até 50.000 usuários ativos/mês (MAU). |
| **Amazon API Gateway** | `weather-agent-api` (`<API_GATEWAY_ID>`) | Roteamento HTTP, validação de tokens JWT (Authorizer) e bloqueio 401 na borda. | Free Tier: 1 milhão de chamadas gratuitas/mês. |
| **AWS Lambda** | `weather-agent-demo` | Executa a lógica do agente, loop ReAct, similaridade de cosseno e chamadas de tools. | Free Tier: 1 milhão de requisições gratuitas/mês. |
| **Amazon S3** | `agent-kb-<AWS_ACCOUNT_ID>` | Armazenamento de baixo custo do arquivo de índice e vetores da base de conhecimento (`knowledge_base.json`). | Free Tier: 5 GB de armazenamento padrão. |
| **Amazon DynamoDB** | `agent_memory` | Armazena o histórico serializado de turnos de diálogo indexado por `session_id`. | Free Tier perpétuo: até 25 GB de dados e 200M requisições/mês. |
| **Amazon Bedrock (LLM)** | `amazon.nova-micro-v1:0` | Modelo de fundação para raciocínio agêntico e síntese de respostas. | Pay-per-token: frações minúsculas de centavo por milhão de tokens. |
| **Amazon Bedrock (Embeddings)** | `amazon.titan-embed-text-v2:0` | Gera vetores normalizados de 512 dimensões para busca semântica (RAG). | Pay-per-token: ~$0.00002 por 1k tokens. |
| **AWS IAM** | `agent-lambda-role` | Fornece permissões de menor privilégio para Bedrock, S3, DynamoDB e CloudWatch. | Gratuito. |
| **Amazon CloudWatch** | `/aws/lambda/weather-agent-demo` | Logs de execução do agente e rastreamento de invocações. | Free Tier: 5 GB de logs. |

---

## 3. Diagrama de Sequência: Consulta RAG com Memória

```mermaid
sequenceDiagram
    autonumber
    actor User as Usuário / Cliente
    participant APIGW as API Gateway (JWT Authorizer)
    participant Lambda as AWS Lambda (Handler)
    participant Dynamo as DynamoDB (agent_memory)
    participant Bedrock as Bedrock (Nova Micro)
    participant Embed as Bedrock (Titan Embeddings V2)
    participant S3 as Amazon S3 (knowledge_base.json)

    User->>APIGW: POST /chat (Prompt: "Regras de Home Office", Bearer JWT)
    APIGW->>APIGW: Valida assinatura JWT do Cognito
    APIGW->>Lambda: Dispara evento com payload

    Lambda->>Dynamo: GetItem(session_id)
    Dynamo-->>Lambda: Retorna mensagens anteriores
    Lambda->>Lambda: Anexa nova pergunta ao contexto

    Lambda->>Bedrock: converse(messages, toolConfig=[get_weather, search_kb])
    Bedrock-->>Lambda: stopReason = "tool_use" (search_knowledge_base, query="home office")

    rect rgb(240, 255, 240)
        note over Lambda,Embed: Fluxo de RAG Semântico
        Lambda->>Embed: invoke_model(query, dimensions=512)
        Embed-->>Lambda: Retorna vetor da query [0.034, -0.12, ...]
        Lambda->>S3: get_object(knowledge_base.json) (com cache em memória)
        S3-->>Lambda: Retorna documentos e embeddings
        Lambda->>Lambda: Calcula similaridade de cosseno (produto escalar)
        Lambda->>Lambda: Seleciona top 2 documentos mais relevantes
    end

    Lambda->>Bedrock: converse(messages + toolResult com trechos encontrados)
    Bedrock-->>Lambda: Resposta final elaborada (stopReason = "end_turn")

    Lambda->>Dynamo: PutItem(session_id, histórico atualizado)
    Dynamo-->>Lambda: OK

    Lambda-->>APIGW: HTTP 200 { session_id, response }
    APIGW-->>User: Retorna resposta explicativa baseada nas políticas
```
