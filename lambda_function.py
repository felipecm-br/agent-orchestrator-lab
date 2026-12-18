import json
import os
import boto3
import urllib.request
import urllib.parse
from typing import List, Dict, Any
from langfuse import Langfuse, propagate_attributes

# Inicialização do Langfuse com fallback explícito
langfuse = Langfuse(
    public_key=os.environ.get("LANGFUSE_PUBLIC_KEY"),
    secret_key=os.environ.get("LANGFUSE_SECRET_KEY"),
    base_url=os.environ.get("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")
)

# Inicialização dos clientes AWS
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
bedrock_client = boto3.client("bedrock-runtime", region_name=AWS_REGION)
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
s3 = boto3.client("s3", region_name=AWS_REGION)

table = dynamodb.Table(os.environ.get("MEMORY_TABLE", "agent_memory"))
KB_BUCKET = os.environ.get("KB_BUCKET", "")
KB_KEY = os.environ.get("KB_KEY", "knowledge_base.json")
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-micro-v1:0")
EMBEDDING_MODEL_ID = os.environ.get("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")

_CACHED_KB = None

# --- DEFINIÇÃO DAS TOOLS ---
TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "get_weather",
                "description": "Obtém a temperatura atual e as condições do clima para uma cidade fornecida.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "city": {
                                "type": "string",
                                "description": "Nome da cidade (ex: 'São Paulo', 'Rio de Janeiro', 'London')"
                            }
                        },
                        "required": ["city"]
                    }
                }
            }
        },
        {
            "toolSpec": {
                "name": "search_knowledge_base",
                "description": (
                    "Pesquisa na base de conhecimento interna da empresa sobre políticas de trabalho remoto, "
                    "reembolso de despesas, horários de atendimento, benefícios e suporte técnico."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "A dúvida ou termo de busca semântica para pesquisar nos documentos."
                            }
                        },
                        "required": ["query"]
                    }
                }
            }
        }
    ]
}

# --- IMPLEMENTAÇÃO DA TOOL DE CLIMA ---
def execute_get_weather(city: str) -> Dict[str, Any]:
    try:
        geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=1&language=pt&format=json"
        req = urllib.request.Request(geo_url, headers={"User-Agent": "AwsAgentPoc/1.0"})
        with urllib.request.urlopen(req, timeout=5) as response:
            geo_data = json.loads(response.read().decode())

        if not geo_data.get("results"):
            return {"error": f"Cidade '{city}' não encontrada."}

        location = geo_data["results"][0]
        lat = location["latitude"]
        lon = location["longitude"]
        city_name = location.get("name", city)
        country = location.get("country", "")

        weather_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,weather_code&timezone=auto"
        req_w = urllib.request.Request(weather_url, headers={"User-Agent": "AwsAgentPoc/1.0"})
        with urllib.request.urlopen(req_w, timeout=5) as resp_w:
            weather_data = json.loads(resp_w.read().decode())

        current = weather_data.get("current", {})
        return {
            "city": city_name,
            "country": country,
            "temperature_celsius": current.get("temperature_2m"),
            "humidity_percent": current.get("relative_humidity_2m")
        }
    except Exception as e:
        return {"error": f"Falha ao consultar clima: {str(e)}"}

# --- IMPLEMENTAÇÃO DA TOOL DE RAG (S3 + TITAN EMBEDDINGS) ---
def get_query_embedding(text: str) -> List[float]:
    response = bedrock_client.invoke_model(
        modelId=EMBEDDING_MODEL_ID,
        contentType="application/json",
        accept="application/json",
        body=json.dumps({"inputText": text, "dimensions": 512, "normalize": True})
    )
    res_body = json.loads(response["body"].read().decode())
    return res_body["embedding"]

def load_kb_from_s3() -> List[Dict[str, Any]]:
    global _CACHED_KB
    if _CACHED_KB is not None:
        return _CACHED_KB
    if not KB_BUCKET:
        print("Erro: variável de ambiente KB_BUCKET não configurada.")
        return []
    try:
        obj = s3.get_object(Bucket=KB_BUCKET, Key=KB_KEY)
        data = json.loads(obj["Body"].read().decode("utf-8"))
        _CACHED_KB = data
        return data
    except Exception as e:
        print(f"Erro ao carregar KB do S3: {e}")
        return []

def execute_search_knowledge_base(query: str) -> Dict[str, Any]:
    try:
        kb_docs = load_kb_from_s3()
        if not kb_docs:
            return {"error": "Base de conhecimento vazia ou indisponível."}

        query_vector = get_query_embedding(query)
        scored_docs = []

        for doc in kb_docs:
            doc_vec = doc.get("embedding", [])
            similarity = sum(a * b for a, b in zip(query_vector, doc_vec))
            scored_docs.append({
                "title": doc.get("title"),
                "content": doc.get("content"),
                "score": round(similarity, 4)
            })

        scored_docs.sort(key=lambda x: x["score"], reverse=True)
        top_results = scored_docs[:2]

        return {
            "query": query,
            "results": top_results
        }
    except Exception as e:
        return {"error": f"Falha na busca da base de conhecimento: {str(e)}"}

def call_tool(tool_name: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
    if tool_name == "get_weather":
        return execute_get_weather(tool_input.get("city", ""))
    elif tool_name == "search_knowledge_base":
        return execute_search_knowledge_base(tool_input.get("query", ""))
    return {"error": f"Ferramenta desconhecida: {tool_name}"}

# --- GERENCIAMENTO DE MEMÓRIA (DYNAMODB) ---
def load_memory(session_id: str) -> List[Dict[str, Any]]:
    try:
        res = table.get_item(Key={"session_id": session_id})
        item = res.get("Item", {})
        messages_json = item.get("messages", "[]")
        return json.loads(messages_json)
    except Exception as e:
        print(f"Erro ao carregar memória: {e}")
        return []

def save_memory(session_id: str, messages: List[Dict[str, Any]]):
    try:
        truncated_history = messages[-20:]
        table.put_item(
            Item={
                "session_id": session_id,
                "messages": json.dumps(truncated_history)
            }
        )
    except Exception as e:
        print(f"Erro ao salvar memória: {e}")

# --- HANDLER DA LAMBDA ---
def lambda_handler(event, context):
    print("Received event:", json.dumps(event))
    
    body = event
    if "body" in event and event["body"]:
        if isinstance(event["body"], str):
            body = json.loads(event["body"])
        else:
            body = event["body"]

    session_id = body.get("session_id", "default-session")
    user_prompt = body.get("prompt", "")

    if not user_prompt:
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "O campo 'prompt' é obrigatório."})
        }

    system_prompts = [
        {
            "text": (
                "Você é um assistente inteligente e prestativo com capacidades agênticas. "
                "Você possui acesso a ferramentas em tempo real para responder com precisão.\n"
                "- Quando o usuário perguntar sobre clima ou temperatura de alguma cidade, use get_weather.\n"
                "- Quando o usuário perguntar sobre políticas da empresa, trabalho remoto, reembolso de despesas, "
                "benefícios ou suporte de TI, use obrigatoriamente a ferramenta search_knowledge_base para consultar os documentos oficiais.\n"
                "Responda sempre com base nas ferramentas consultadas de forma clara, educada e concisa em português."
            )
        }
    ]

    final_response_text = ""

    # Tracing com Langfuse v3 usando propagate_attributes e start_as_current_observation
    with propagate_attributes(session_id=session_id):
        with langfuse.start_as_current_observation(name="agent-conversation", input={"prompt": user_prompt}) as root_obs:
            # 1. Carrega histórico de memória
            messages = load_memory(session_id)

            # 2. Adiciona a nova mensagem do usuário
            messages.append({
                "role": "user",
                "content": [{"text": user_prompt}]
            })

            # 3. Loop ReAct Agêntico
            max_steps = 5
            step = 0

            while step < max_steps:
                step += 1
                
                with langfuse.start_as_current_observation(
                    name=f"bedrock-step-{step}",
                    as_type="generation",
                    model=MODEL_ID,
                    input=messages[-2:],
                    model_parameters={"temperature": 0.3, "maxTokens": 1000}
                ) as gen_obs:
                    response = bedrock_client.converse(
                        modelId=MODEL_ID,
                        messages=messages,
                        system=system_prompts,
                        toolConfig=TOOL_CONFIG,
                        inferenceConfig={"temperature": 0.3, "maxTokens": 1000}
                    )

                    output_msg = response["output"]["message"]
                    messages.append(output_msg)

                    stop_reason = response.get("stopReason")
                    usage = response.get("usage", {})

                    gen_obs.update(
                        output=output_msg,
                        usage_details={
                            "input": usage.get("inputTokens", 0),
                            "output": usage.get("outputTokens", 0),
                            "total": usage.get("totalTokens", 0)
                        }
                    )

                if stop_reason == "tool_use":
                    tool_content = output_msg.get("content", [])
                    tool_results = []
                    
                    for content_block in tool_content:
                        if "toolUse" in content_block:
                            tool_use = content_block["toolUse"]
                            tool_id = tool_use["toolUseId"]
                            tool_name = tool_use["name"]
                            tool_args = tool_use.get("input", {})
                            
                            print(f"[Tool Call] Executando {tool_name} com args: {tool_args}")
                            
                            with langfuse.start_as_current_observation(
                                name=f"tool-{tool_name}",
                                as_type="span",
                                input=tool_args
                            ) as tool_obs:
                                result_data = call_tool(tool_name, tool_args)
                                print(f"[Tool Result] {result_data}")
                                tool_obs.update(output=result_data)

                            tool_results.append({
                                "toolResult": {
                                    "toolUseId": tool_id,
                                    "content": [{"json": result_data}]
                                }
                            })

                    messages.append({
                        "role": "user",
                        "content": tool_results
                    })
                else:
                    for block in output_msg.get("content", []):
                        if "text" in block:
                            final_response_text += block["text"]
                    break

            # 4. Salva a conversa atualizada na memória
            save_memory(session_id, messages)

            # 5. Finaliza a observação raiz
            root_obs.update(output={"response": final_response_text})

    # 6. Flush síncrono da telemetria
    try:
        langfuse.flush()
    except Exception as e:
        print(f"Erro no flush do Langfuse: {e}")

    return {
        "statusCode": 200,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*"
        },
        "body": json.dumps({
            "session_id": session_id,
            "response": final_response_text
        }, ensure_ascii=False)
    }
