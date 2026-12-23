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

## Plano 1 (22–28/12/2026): concluído em 23/12

Arkdle de ponta a ponta na AWS: domínio, repositórios DynamoDB com teste de concorrência, Lambda HTTP,
agendador com filas de falha e alarmes, temporada, `/ranking`, documento v0.5 e README. Detalhes no
histórico do git (commits de 22 e 23/12).

## Plano 2 (24–29/12/2026, ~3–4 h/dia): fechar o Arkdle

Meta: o Arkdle sem nenhuma etapa manual de operação. Depois disso, Guess Who.

8. (24/12) Base do proprietário e `/temporada criar|listar`. ID do proprietário conferido no backend;
   comandos do proprietário registrados só no servidor de teste. Cadastro valida a cronologia e cria um
   agendamento único (`at(...)`) no Scheduler para o fim. **Feito** em 23/12
   (`application/seasons.py`, `handlers/seasons.py`, `adapters/aws_scheduler/`); no ar.
9. (25/12) Transição de temporada (seção 6.4, passos 2–4): o fim encerra sessões ativas com revelação,
   anuncia em #ranking e processa transições perdidas em ordem. Sem temporada, o proprietário é avisado.
   **Feito** em 23/12 (`application/season_end.py`, `application/owner.py`); no ar.
10. (26/12) Ciclo de vida da Guild: webhook event de instalação dispara o setup assíncrono; 403/404 do
    servidor inteiro marca a Guild como inativa, e a reinstalação reativa.
    **Feito** em 23/12 (`application/installs.py`, rota `/events`); no ar, webhook só com
    "Aplicativo autorizado".
11. (27/12) Comandos do catálogo: `/catalogo enviar` (anexo JSON validado por `parse_catalog`, gravado
    no S3 versionado) e `/catalogo status`.
    **Feito** em 23/12 (`application/catalog_admin.py`, `adapters/s3/catalog_store.py`); no ar.
12. (28/12) Operação: usuário IAM de deploy no lugar do root, `cdk synth` no CI, deploy e teste do zero
    num segundo servidor (instalação, rodada, ranking, fim de uma temporada curta).
    **No ar** em 23/12 (grupo `Operators` na stack, job `synth` no CI, `docs/operacao.md`); a CLI
    usa o perfil `priestess` (usuário do grupo), não a root. Falta rodar o roteiro de teste.
13. (29/12) Folga e fechamento: correções do teste, seções 6.3, 6.4, 9, 12 e 15 do documento, README.
    Decisões do usuário: autor, direitos autorais, janela de repetição de 7 dias, "Desconhecido" como dica.
    **Decidido** em 23/12: projeto de fã sem fins comerciais (seção 15 e README), janela de 7 dias
    mantida, "Desconhecido" é dica válida (teste em `test_arkdle.py`). Autor: Gabriel Mendes (documento v0.6).

Regra: uma seção do documento só fecha depois que o código correspondente existir.
