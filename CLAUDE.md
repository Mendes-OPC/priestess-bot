# Priestess Bot

Bot de jogos para Discord (tema Arknights): Arkdle, Guess Who e Musiquiz. Reescrita do zero de um bot
legado, feita por uma pessoa, também como projeto de portfólio. As escolhas técnicas precisam ser
justificáveis em entrevista.

## Documentos

- **Documento de Arquitetura** (fonte da verdade do "como"): Claude Docs,
  https://claude.ai/artifact/VaRX3cmyvAdHtPRDUx1osc (editável pelo conector Claude Docs).
- **Documento Mestre de Requisitos** v6.0 (o "o quê", até a Pergunta 459): arquivo
  `Priestess Bot Documentação.docx`, fora do repositório. Muito do Mestre está fora do escopo: vale o
  recorte da seção 2 do Documento de Arquitetura.

## Escopo (seção 2 da arquitetura)

- **MVP:** os três jogos, multi-Guild com setup automático de canais, temporadas, rankings, comandos do
  proprietário para o catálogo, retentativas e DLQ do agendador.
- **v2:** perfil e histórico, exportações, reconciliação de agendamentos.
- **Futuro:** painel web, Legal Hold, RBAC, backup avançado. Não propor nada disso no MVP.

## Decisões aceitas

- ADR-002: monólito modular, duas Lambdas (HTTP e agendada) a partir do mesmo pacote.
- ADR-006: AWS CDK em Python (`infra/`). Bootstrap feito em `sa-east-1`. Stack `PriestessBot` no ar desde
  23/12.
- ADR-007: falhas do agendador em duas camadas (RetryPolicy/DLQ no Scheduler e destino OnFailure na
  Lambda), duas filas SQS com alarme, reprocessamento manual. Idade máxima curta na abertura.
- Python 3.12; segredos no SSM Parameter Store (SecureString), nunca em arquivo.
- Comandos com subcomandos (`/arkdle palpite`), com um catálogo único de comandos que gera o registro e
  o roteamento.

## Código

- Camadas: `handlers -> application -> domain`; adapters implementam ports. `domain`, `application` e
  `ports` não importam boto3, requests, PyNaCl, adapters nem handlers. Isso é verificado por
  `tests/unit/test_architecture.py`.
- `DomainError` (regra de negócio) e `InfrastructureError` (dependência falhou, nunca vira "não
  encontrado") ficam em `domain/errors.py`.
- O domínio usa a porta `Clock`, nunca `datetime.now()`.
- Testes de persistência usam moto ou DynamoDB Local, nunca a tabela real.

```powershell
ruff check .
pytest -q
cd infra; cdk synth --output C:\Users\user\.cdk-out\priestess
```

O `cdk.out` fica fora do OneDrive: a sincronização trava a renomeação dos assets (erro EPERM).

## Plano de 7 dias (22–28/12/2026, ~3–4 h/dia)

Meta: Arkdle de ponta a ponta na AWS, com ranking e rodadas agendadas. Guess Who e Musiquiz ficam para a
semana 2.

1. Fundação: repositório (github.com/Mendes-OPC/priestess-bot), CI, CDK. **Feito** (CI verde em 22/12).
2. Seção 7 (modelo de dados) e domínio puro do Arkdle. **Feito** (`domain/arkdle.py`,
   `domain/selection.py`, `domain/text.py`). O legado fica em `legacy/`, fora do git.
3. Fluxos 6.x, S3 (8), segurança (9), ADRs 001/003/004/005. Só documentação. **Feito** em 23/12
   (documento v0.3). Trabalho lento sai da interação via invocação assíncrona da Lambda agendada.
4. Repositórios DynamoDB e teste de concorrência. **Feito** em 23/12
   (`adapters/dynamodb/arkdle_repository.py`, testes em `tests/integration/` com moto).
5. Primeiro deploy: handler HTTP (Ed25519, deferido), API Gateway, Lambda, DynamoDB. **Feito** em 23/12:
   stack `PriestessBot` em sa-east-1, comandos registrados no servidor de teste e `/arkdle` testado no
   Discord. Até o Dia 6 a rodada é aberta com `tools/open_round.py`.
6. Agendador, DLQs, alarmes, temporada e `/ranking`. **Feito** em 23/12 (`application/rounds.py`,
   `setup.py`, `ranking.py`, `handlers/scheduled.py`); no ar, temporada `beta-2026-12`. Pendentes:
   `/temporada criar` com agendamento de fim, webhook de instalação e detecção de bot removido.
7. Diagrama, custos, revisão do documento, README. **Feito** em 23/12 (documento v0.5, `README.md`,
   `docs/arquitetura.png`). Em aberto no documento: autor e posição sobre direitos autorais.

Regra: uma seção do documento só fecha depois que o código correspondente existir.
