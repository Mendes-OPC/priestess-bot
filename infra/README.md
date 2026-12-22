# Infraestrutura (AWS CDK em Python)

Decisão registrada no ADR-006. Recursos previstos no MVP: API Gateway, duas Lambdas
(HTTP e agendada), DynamoDB, S3, EventBridge Scheduler, duas filas SQS de falha,
alarmes CloudWatch e parâmetros no SSM.

## Primeira vez

Pré-requisitos: Node.js, credenciais AWS configuradas (`aws sts get-caller-identity` deve responder).

```bash
npm install -g aws-cdk
pip install -r infra/requirements.txt
cd infra
cdk bootstrap      # uma vez por conta e região
cdk synth          # gera o template sem criar nada
```

## Rotina

```bash
cdk diff           # o que vai mudar
cdk deploy         # aplica
```

A stack ainda não tem recursos: o primeiro `cdk deploy` acontece junto com o DynamoDB, após o modelo de dados.
