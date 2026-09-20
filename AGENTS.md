# Agent Guidelines & Operational Instructions (`AGENTS.md`)

This repository contains a serverless, cost-optimized AI Agent built on AWS (Amazon Bedrock, AWS Lambda, Amazon DynamoDB, and Amazon API Gateway).

Whenever you (the autonomous AI agent or contributor) work on this repository, you **MUST** strictly adhere to the standards, workflows, and rules described below.

---

## 1. Golden Rule: Mandatory Commit on Change

> [!IMPORTANT]
> **Every single modification, bug fix, refactor, or feature implementation MUST be committed to Git.**
> - Do not batch unrelated tasks without intermediate commits.
> - Ensure tests/validations are performed before committing.
> - Use conventional commit messages (e.g., `feat:`, `fix:`, `docs:`, `refactor:`, `chore:`).

---

## 2. Documentation Synchronization (`docs/`)

Whenever changes are made to the architecture, infrastructure, flow, or code:
1. Update [`docs/passo-a-passo.md`](./docs/passo-a-passo.md) with the exact technical commands and steps taken.
2. Update [`docs/arquitetura-e-fluxo.md`](./docs/arquitetura-e-fluxo.md) to keep diagrams (Mermaid) and resource tables aligned with reality.
3. Commit documentation updates alongside the code change.

---

## 3. Architecture & Design Principles

### 3.1. Cost Optimization ($0 Target / Free Tier First)
- Keep foundational model costs minimal: default to **Amazon Nova Micro** (`amazon.nova-micro-v1:0`) or lightweight models.
- Utilize Serverless components:
  - **AWS Lambda:** Free tier eligible (1M invocations/month).
  - **Amazon DynamoDB:** On-demand (`PAY_PER_REQUEST`) or provisioned within the 25 GB perpetual free tier.
  - **Amazon API Gateway:** HTTP API v2 for ultra-low latency and 1M free requests/month.
- Avoid persistent compute instances (EC2, ECS always-on) unless explicitly requested.

### 3.2. Native Bedrock Converse API
- Always prefer Bedrock's unified `converse` API (`bedrock-runtime`) over legacy vendor-specific payload structures (`invoke-model`).
- Implement the **ReAct (Reason + Act)** pattern via native Tool Calling (`toolConfig`, `toolResult`, `stopReason == "tool_use"`).

### 3.3. Memory & Session Isolation
- Conversations must remain isolated and identified by `session_id`.
- Maintain a sliding window (e.g., last 20 messages) when saving to DynamoDB to prevent unbounded token expansion and latency spikes.

---

## 4. Code & Deployment Workflow

### 4.1. Local Testing & Verification
- Use [`test_agent.sh`](./test_agent.sh) to test HTTP interactions and memory preservation:
  ```bash
  ./test_agent.sh "<session-id>" "<prompt>"
  ```
- Validate both single-turn tool invocation and multi-turn contextual memory before deploying updates.

### 4.2. Lambda Deployment Routine
When updating [`lambda_function.py`](./lambda_function.py):
1. Package the code:
   ```bash
   zip -q function.zip lambda_function.py
   ```
2. Update the Lambda function code:
   ```bash
   aws lambda update-function-code \
     --function-name weather-agent-demo \
     --zip-file fileb://function.zip \
     --region us-east-1
   ```
3. Test against the live API Gateway endpoint:
   `https://<API_GATEWAY_ID>.execute-api.us-east-1.amazonaws.com/chat`
4. Commit the changes:
   ```bash
   git add <modified-files>
   git commit -m "<type>: <brief description>"
   ```
