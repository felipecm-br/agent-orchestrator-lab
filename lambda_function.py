import json
import boto3
import urllib.request
import urllib.parse
from typing import List, Dict, Any

# Inicialização dos clientes AWS
bedrock_client = boto3.client("bedrock-runtime", region_name="us-east-1")
dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
table = dynamodb.Table("agent_memory")

MODEL_ID = "amazon.nova-micro-v1:0"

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
        }
    ]
}

def execute_get_weather(city: str) -> Dict[str, Any]:
    """Consulta geolocalização e clima em tempo real via Open-Meteo (gratuito)"""
    try:
        # 1. Obter latitude e longitude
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

        # 2. Obter clima atual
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

def call_tool(tool_name: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
    if tool_name == "get_weather":
        return execute_get_weather(tool_input.get("city", ""))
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
        # Mantém apenas as últimas 20 mensagens para economizar contexto e tokens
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
    
    # Suporte tanto a invocação direta quanto via Function URL (HTTP)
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

    # 1. Carrega histórico de memória
    messages = load_memory(session_id)

    # 2. Adiciona a nova mensagem do usuário
    messages.append({
        "role": "user",
        "content": [{"text": user_prompt}]
    })

    system_prompts = [
        {
            "text": (
                "Você é um assistente inteligente e prestativo com capacidades agênticas. "
                "Você possui acesso a ferramentas em tempo real para responder com precisão. "
                "Sempre que o usuário perguntar sobre o clima ou temperatura de algum lugar, "
                "use obrigatoriamente a ferramenta get_weather para obter os dados atualizados antes de responder. "
                "Responda sempre de forma clara e amigável em português."
            )
        }
    ]

    # 3. Loop ReAct Agêntico
    max_steps = 5
    step = 0
    final_response_text = ""

    while step < max_steps:
        step += 1
        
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

        if stop_reason == "tool_use":
            # O modelo decidiu acionar uma ou mais tools
            tool_content = output_msg.get("content", [])
            tool_results = []
            
            for content_block in tool_content:
                if "toolUse" in content_block:
                    tool_use = content_block["toolUse"]
                    tool_id = tool_use["toolUseId"]
                    tool_name = tool_use["name"]
                    tool_args = tool_use.get("input", {})
                    
                    print(f"[Tool Call] Executando {tool_name} com args: {tool_args}")
                    result_data = call_tool(tool_name, tool_args)
                    print(f"[Tool Result] {result_data}")

                    tool_results.append({
                        "toolResult": {
                            "toolUseId": tool_id,
                            "content": [{"json": result_data}]
                        }
                    })

            # Envia a resposta da tool de volta para o agente
            messages.append({
                "role": "user",
                "content": tool_results
            })
        else:
            # O agente concluiu a resposta final
            for block in output_msg.get("content", []):
                if "text" in block:
                    final_response_text += block["text"]
            break

    # 4. Salva a conversa atualizada na memória
    save_memory(session_id, messages)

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
