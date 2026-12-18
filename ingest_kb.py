import json
import os
import boto3

AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
bedrock_runtime = boto3.client("bedrock-runtime", region_name=AWS_REGION)
s3 = boto3.client("s3", region_name=AWS_REGION)

BUCKET_NAME = os.environ.get("KB_BUCKET", "")
EMBEDDING_MODEL_ID = os.environ.get("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")

# Documentos da Base de Conhecimento Interna da Empresa
DOCUMENTS = [
    {
        "id": "doc-reembolso",
        "title": "Política de Reembolso de Despesas",
        "content": (
            "Despesas de alimentação em viagens a trabalho têm limite diário de até R$ 120,00 por colaborador. "
            "Todas as notas fiscais devem conter o CNPJ da empresa e ser submetidas no portal interno em até 5 dias úteis "
            "após o retorno da viagem. Despesas com bebidas alcoólicas não são reembolsáveis."
        )
    },
    {
        "id": "doc-remoto",
        "title": "Política de Trabalho Remoto e Flexibilidade",
        "content": (
            "Colaboradores podem trabalhar de forma remota até 3 dias por semana, com alinhamento prévio junto à liderança. "
            "A empresa fornece auxílio home-office mensal de R$ 150,00 para custos de energia e internet. "
            "O horário central de disponibilidade obrigatória para reuniões é das 10h às 16h no fuso de Brasília."
        )
    },
    {
        "id": "doc-suporte",
        "title": "Canais e Horários do Suporte de TI",
        "content": (
            "O Service Desk de TI funciona de segunda a sexta-feira, das 08h às 19h via chamado no portal ou pelo ramal 4004. "
            "Para incidentes críticos fora desse horário (como queda total de sistemas de produção), "
            "o plantão on-call 24x7 deve ser acionado pelo telefone de emergência cadastrado na intranet."
        )
    }
]

def get_embedding(text: str):
    response = bedrock_runtime.invoke_model(
        modelId=EMBEDDING_MODEL_ID,
        contentType="application/json",
        accept="application/json",
        body=json.dumps({"inputText": text, "dimensions": 512, "normalize": True})
    )
    res_body = json.loads(response["body"].read().decode())
    return res_body["embedding"]

def main():
    if not BUCKET_NAME:
        raise SystemExit("Erro: defina a variável de ambiente KB_BUCKET (ex: KB_BUCKET=agent-kb-<account-id>).")
    print(f">> Gerando embeddings para {len(DOCUMENTS)} documentos via {EMBEDDING_MODEL_ID}...")
    knowledge_data = []

    for doc in DOCUMENTS:
        print(f"   Indexando: {doc['title']}")
        embedding = get_embedding(doc["content"])
        knowledge_data.append({
            "id": doc["id"],
            "title": doc["title"],
            "content": doc["content"],
            "embedding": embedding
        })

    json_data = json.dumps(knowledge_data, ensure_ascii=False, indent=2)
    
    print(f">> Enviando índice para s3://{BUCKET_NAME}/knowledge_base.json ...")
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key="knowledge_base.json",
        Body=json_data.encode("utf-8"),
        ContentType="application/json"
    )
    print(">> Sucesso! Base de conhecimento carregada no S3.")

if __name__ == "__main__":
    main()
