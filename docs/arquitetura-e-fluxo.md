# Arquitetura e Fluxo do Agente de IA Serverless

Este documento descreve a arquitetura técnica, os recursos AWS envolvidos e os fluxos de execução sequencial e de autenticação do agente inteligente.

---

## 1. Visão Geral da Arquitetura

O agente adota uma arquitetura 100% **Serverless**, orientada a eventos, com validação criptográfica de tokens JWT na borda da rede:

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

        subgraph Storage["Persistência de Memória"]
            Dynamo["Amazon DynamoDB\n(agent_memory)"]
        end

        subgraph AI["Inteligência / LLM"]
            Bedrock["Amazon Bedrock\n(amazon.nova-micro-v1:0)\nConverse API"]
        end

        subgraph Monitoring["Observabilidade"]
            CW["Amazon CloudWatch Logs"]
        end
    end

    subgraph External["Serviços Externos"]
        WeatherAPI["Open-Meteo API\n(Geocoding & Forecast)"]
    end

    CLI -->|1. Login (USER_PASSWORD_AUTH)| Cognito
    Cognito -- Retorna JWT IdToken --> CLI
    CLI -->|2. POST /chat + Bearer JWT| APIGW

    HTTP -->|1. Autenticação OAuth/JWT| Cognito
    Cognito -- Retorna JWT IdToken --> HTTP
    HTTP -->|2. POST /chat + Bearer JWT| APIGW

    APIGW -->|Valida Assinatura JWT na Borda| APIGW
    APIGW -->|Se Válido: AWS_PROXY v2.0| Lambda
    Lambda <-->|Leitura e Escrita de Sessão| Dynamo
    Lambda <-->|Tool Calling / Inferência| Bedrock
    Lambda -->|Consulta Climática| WeatherAPI
    Lambda -.->|Logs de Execução| CW
```

---

## 2. Recursos AWS Utilizados

| Recurso | Nome / Identificador | Finalidade | Modelo de Custo |
| :--- | :--- | :--- | :--- |
| **Amazon Cognito** | `agent-users-pool` (`<COGNITO_USER_POOL_ID>`) | Provedor de identidade (IdP), emissão e assinatura de tokens JWT para usuários. | Free Tier perpétuo: até 50.000 usuários ativos/mês (MAU). |
| **Amazon API Gateway** | `weather-agent-api` (`<API_GATEWAY_ID>`) | Roteamento HTTP, validação de tokens JWT (Authorizer) e bloqueio 401 na borda. | Free Tier: 1 milhão de chamadas gratuitas/mês. |
| **AWS Lambda** | `weather-agent-demo` | Executa a lógica do agente, loop ReAct, chamadas de tools e persistência. | Free Tier: 1 milhão de requisições gratuitas/mês. |
| **Amazon DynamoDB** | `agent_memory` | Armazena o histórico serializado de turnos de diálogo indexado por `session_id`. | Free Tier perpétuo: até 25 GB de dados e 200M requisições/mês. |
| **Amazon Bedrock** | `amazon.nova-micro-v1:0` | Modelo de fundação responsável pelo raciocínio, decisão de chamar tools e resposta final. | Pay-per-token: frações minúsculas de centavo por milhão de tokens. |
| **AWS IAM** | `agent-lambda-role` | Fornece permissões de menor privilégio para a Lambda acessar Bedrock, DynamoDB e CloudWatch. | Gratuito. |
| **Amazon CloudWatch** | `/aws/lambda/weather-agent-demo` | Registro de logs estruturados e depuração das chamadas de ferramentas e prompts. | Free Tier: 5 GB de ingestão e arquivamento de logs. |

---

## 3. Diagrama de Sequência com Autenticação JWT

O fluxo abaixo demonstra a autenticação prévia junto ao Cognito e a subsequente autorização na requisição ao agente:

```mermaid
sequenceDiagram
    autonumber
    actor User as Usuário / Cliente
    participant Cognito as Amazon Cognito (IdP)
    participant APIGW as API Gateway (JWT Authorizer)
    participant Lambda as AWS Lambda (Handler)
    participant Dynamo as Amazon DynamoDB (agent_memory)
    participant Bedrock as Amazon Bedrock (Nova Micro)
    participant OpenMeteo as API Externa (Open-Meteo)

    Note over User,Cognito: Fase 1: Autenticação
    User->>Cognito: Inicia sessão (Username + Password)
    Cognito-->>User: Retorna JWT IdToken assinado (RS256)

    Note over User,APIGW: Fase 2: Requisição Segura
    User->>APIGW: POST /chat (Header: Authorization Bearer JWT)
    
    alt Token Ausente ou Inválido
        APIGW-->>User: 401 Unauthorized (bloqueio imediato na borda)
    else Token Válido
        APIGW->>Lambda: Dispara evento AWS_PROXY
        
        rect rgb(240, 248, 255)
            note over Lambda,Dynamo: Recuperação de Contexto
            Lambda->>Dynamo: GetItem(session_id)
            Dynamo-->>Lambda: Retorna mensagens anteriores
            Lambda->>Lambda: Anexa novo prompt ao histórico
        end

        rect rgb(255, 250, 240)
            note over Lambda,Bedrock: Raciocínio Inicial (ReAct)
            Lambda->>Bedrock: converse(messages, system, toolConfig)
            Bedrock-->>Lambda: stopReason = "tool_use" (get_weather, { city: "..." })
        end

        rect rgb(245, 255, 245)
            note over Lambda,OpenMeteo: Execução de Tool
            Lambda->>OpenMeteo: Consulta API de Clima
            OpenMeteo-->>Lambda: Retorna dados meteorológicos
            Lambda->>Lambda: Formata toolResult
        end

        rect rgb(255, 250, 240)
            note over Lambda,Bedrock: Síntese da Resposta
            Lambda->>Bedrock: converse(messages + toolResult)
            Bedrock-->>Lambda: stopReason = "end_turn"
        end

        rect rgb(240, 248, 255)
            note over Lambda,Dynamo: Persistência de Memória
            Lambda->>Dynamo: PutItem(session_id, histórico atualizado)
            Dynamo-->>Lambda: OK
        end

        Lambda-->>APIGW: HTTP 200 { session_id, response }
        APIGW-->>User: Resposta JSON final
    end
```
