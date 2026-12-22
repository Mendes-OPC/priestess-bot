# Priestess Bot

Bot de jogos para Discord (tema Arknights): Arkdle, Guess Who e Musiquiz.
Arquitetura serverless na AWS (API Gateway, Lambda, DynamoDB, S3, EventBridge).

Documentação de arquitetura: `docs/` (ver o Documento de Arquitetura).

## Desenvolvimento

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
ruff check .
pytest -q
```

## Estrutura

```
src/priestess/
  domain/        regras puras (sem AWS, sem Discord)
  application/   casos de uso
  ports/         interfaces
  adapters/      DynamoDB, S3, Discord
  handlers/      pontos de entrada das Lambdas (HTTP e agendada)
infra/           infraestrutura como código
tools/           scripts offline
tests/
```

Regra de dependência: `handlers -> application -> domain`. Protegida por `tests/unit/test_architecture.py`.

## Segredos

Nunca versionar tokens. Segredos vão no SSM Parameter Store; o `.gitignore` bloqueia `.env`.
