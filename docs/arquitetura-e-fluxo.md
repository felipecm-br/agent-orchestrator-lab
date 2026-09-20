# Arquitetura e Fluxo do Agente de IA Serverless

Este documento descreve a arquitetura técnica, os recursos AWS envolvidos e os fluxos de execução sequencial e de decisão do agente inteligente.

---

## 1. Visão Geral da Arquitetura

O agente adota uma arquitetura 100% **Serverless**, orientada a eventos e sob demanda (*pay-as-you-go*):

```mermaid
flowchart TB
    subgraph Client["Cliente / Interface"]
        CLI["Script CLI / test_agent.sh"]
        HTTP["Frontend / Web / Postman / cURL"]
    end

    subgraph AWS["AWS Cloud (us-east-1)"]
        subgraph Ingress["Ponto de Entrada"]
            APIGW["Amazon API Gateway\n(HTTP API v2: weather-agent-api)\nPOST /chat"]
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

    CLI -->|POST /chat| APIGW
    HTTP -->|POST /chat| APIGW
    APIGW -->|AWS_PROXY Payload v2.0| Lambda
    Lambda <-->|Leitura e Escrita de Sessão| Dynamo
    Lambda <-->|Tool Calling / Inferência| Bedrock
    Lambda -->|Consulta Climática| WeatherAPI
    Lambda -.->|Logs de Execução| CW
```

---

## 2. Recursos AWS Utilizados

| Recurso | Nome / Identificador | Finalidade | Modelo de Custo |
| :--- | :--- | :--- | :--- |
| **Amazon API Gateway** | `weather-agent-api` (`<API_GATEWAY_ID>`) | Roteamento HTTP, tratamento de CORS e exposição do endpoint `POST /chat`. | Free Tier: 1 milhão de chamadas gratuitas/mês. |
| **AWS Lambda** | `weather-agent-demo` | Executa o código Python, orquestra o loop ReAct, chama APIs e gerencia estado. | Free Tier: 1 milhão de requisições gratuitas/mês. |
| **Amazon DynamoDB** | `agent_memory` | Armazena o histórico serializado de turnos de diálogo indexado por `session_id`. | Free Tier perpétuo: até 25 GB de dados e 200M requisições/mês. |
| **Amazon Bedrock** | `amazon.nova-micro-v1:0` | Modelo de fundação responsável pelo raciocínio, decisão de chamar tools e geração de resposta. | Pay-per-token: frações minúsculas de centavo por milhão de tokens. |
| **AWS IAM** | `agent-lambda-role` | Fornece permissões de menor privilégio para a Lambda acessar Bedrock, DynamoDB e CloudWatch. | Gratuito. |
| **Amazon CloudWatch** | `/aws/lambda/weather-agent-demo` | Registro de logs estruturados e depuração das chamadas de ferramentas e prompts. | Free Tier: 5 GB de ingestão e arquivamento de logs. |

---

## 3. Diagrama de Sequência do Agente

O diagrama abaixo ilustra todo o ciclo de vida de uma requisição HTTP até a resposta final com chamada de ferramenta e preservação de memória:

```mermaid
sequenceDiagram
    autonumber
    actor User as Cliente (cURL / Frontend)
    participant APIGW as API Gateway (POST /chat)
    participant Lambda as AWS Lambda (Handler)
    participant Dynamo as Amazon DynamoDB (agent_memory)
    participant Bedrock as Amazon Bedrock (Nova Micro)
    participant OpenMeteo as API Externa (Open-Meteo)

    User->>APIGW: POST /chat { session_id, prompt }
    APIGW->>Lambda: Dispara evento AWS_PROXY
    
    rect rgb(240, 248, 255)
        note over Lambda,Dynamo: 1. Recuperação de Contexto
        Lambda->>Dynamo: GetItem(session_id)
        Dynamo-->>Lambda: Retorna histórico de mensagens
        Lambda->>Lambda: Concatena novo prompt ao histórico
    end

    rect rgb(255, 250, 240)
        note over Lambda,Bedrock: 2. Raciocínio Inicial (ReAct Loop)
        Lambda->>Bedrock: converse(messages, system, toolConfig)
        Bedrock-->>Lambda: Resposta com stopReason = "tool_use" (get_weather, { city: "..." })
    end

    rect rgb(245, 255, 245)
        note over Lambda,OpenMeteo: 3. Execução da Ferramenta
        Lambda->>OpenMeteo: Geocoding (obter lat/lon da cidade)
        OpenMeteo-->>Lambda: Retorna coordenadas
        Lambda->>OpenMeteo: Previsão atual (lat, lon)
        OpenMeteo-->>Lambda: Retorna temperatura e umidade
        Lambda->>Lambda: Formata toolResult
    end

    rect rgb(255, 250, 240)
        note over Lambda,Bedrock: 4. Síntese da Resposta
        Lambda->>Bedrock: converse(messages + toolResult)
        Bedrock-->>Lambda: Resposta final com stopReason = "end_turn"
    end

    rect rgb(240, 248, 255)
        note over Lambda,Dynamo: 5. Persistência de Memória
        Lambda->>Dynamo: PutItem(session_id, histórico atualizado)
        Dynamo-->>Lambda: OK
    end

    Lambda-->>APIGW: HTTP 200 { session_id, response }
    APIGW-->>User: Retorna resposta JSON
```

---

## 4. Fluxo de Decisão do Loop ReAct

```mermaid
flowchart TD
    Start(["Início: Requisição HTTP POST"]) --> ParseReq["API Gateway repassa evento para a Lambda"]
    ParseReq --> LoadMem["Carregar Histórico do DynamoDB (session_id)"]
    LoadMem --> AppendUser["Adicionar Prompt do Usuário ao Histórico"]
    AppendUser --> CallBedrock["Invocar Bedrock Converse API"]
    
    CallBedrock --> CheckStop{"stopReason é 'tool_use'?"}
    
    CheckStop -- Sim --> ParseTool["Identificar Ferramenta e Argumentos"]
    ParseTool --> ExecTool["Executar Ferramenta (Open-Meteo API)"]
    ExecTool --> AppendResult["Adicionar toolResult ao Histórico"]
    AppendResult --> CallBedrock
    
    CheckStop -- Não ("end_turn") --> SaveMem["Salvar Histórico Atualizado no DynamoDB"]
    SaveMem --> ReturnHTTP(["Retornar Resposta HTTP 200 ao Cliente"])
```
