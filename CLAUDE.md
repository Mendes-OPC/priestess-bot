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
- ADR-008: histórico por índice esparso (GSI2), sem contadores. ADR-009: exportação como anexo na
  DM, cópia por 24 h. ADR-010: reconciliação de hora em hora (abertura até 16h, encerramento sem
  prazo).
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

## Plano 3 (24/12/2026–02/01/2027, ~3–4 h/dia): Guess Who

Meta: o Guess Who no ar nos dois servidores, com as garantias do Arkdle (multi-Guild, snapshot,
idempotência, filas de falha). Requisitos: seção 6 do Mestre. Acervo legado em
`Priestess-Bot-Dev/original` (360 operadores, 1.057 imagens), fora do repositório.
O roteiro de teste do Arkdle (até 01/01) segue em paralelo; correções dele têm prioridade.

Decisões (confirmadas em 23/12):
- Generalizar agora o ciclo de rodada (laço por Guild, falhas, relatório, publicação), não duplicar
  `RoundService`. Cada jogo fornece só abrir/fechar uma Guild.
- Imagens enviadas por ferramenta local (perfil `priestess`), não por comando do Discord: 1.057
  arquivos não cabem num anexo. Chave pelo conteúdo (SHA-256): nunca sobrescreve, duplicata é
  detectada de graça. O catálogo JSON segue por `/catalogo enviar`.
- A obscurecida é gerada pela ferramenta a partir da original (as pastas legadas divergem: 23 só
  em `original`, 21 só em `obscured`).
- Sorteio: operador pela regra dos 7 dias. **Revisto** em 23/12: só a arte base de cada operador
  (E2 e skins têm cenário e a silhueta vira borrão, como o legado já sabia); artes base que também
  viram borrão ficam em `catalogs/guess-who/disabled.txt`.

14. (24/12) Domínio e ciclo comum: extrair de `RoundService` o ciclo de rodada; `domain/guess_who.py`
    (catálogo com imagens, snapshot com chave/VersionId/SHA-256, uma tentativa, 10 pontos,
    normalização e aliases de `domain/text.py`).
    **Feito** em 23/12: `application/rounds.py` (ciclo com `DailyGame`), `application/arkdle_round.py`,
    `domain/guess_who.py` (nome fora do catálogo não gasta a tentativa, como no Arkdle).
15. (26/12) Acervo: `tools/sync_guess_who.py` (obscurece, envia original e obscurecida com chave
    por SHA-256, gera o catálogo); `/catalogo enviar` com opção `jogo`, validando que as imagens
    existem; `s3:PutObject` em `guess-who/*` para o grupo `Operators`.
    **Código pronto** em 23/12 (Pillow, sem OpenCV; 359 operadores, `Noir Corne` sem arte base);
    falta revisar a folha de silhuetas, deploy, envio das imagens e publicação do catálogo.
16. (27/12) Persistência: sessão e participação única condicional; pontos em `GUESS_WHO` e no geral
    na mesma transação; teste de concorrência com moto.
    **Feito** em 24/12: `adapters/dynamodb/guess_who_repository.py`; placares extraídos para
    `adapters/dynamodb/scores.py` (comuns aos jogos; `/ranking` e `hide` já conhecem `GUESS_WHO`).
17. (28/12) Abertura: a Lambda agendada lê a obscurecida, confere o SHA-256 e publica como anexo
    (multipart) em #guess-who; falha reaproveita a sessão; `FAILED_TO_START` ao esgotar.
    **Feito** em 24/12: `application/guess_who_round.py` (abrir e também encerrar com a original),
    anexo multipart em `DiscordRest`, `S3MediaStore.read`. Ainda fora da montagem das Lambdas:
    entra no ciclo no Dia 18, junto com o palpite.
18. (30/12) Palpite e revelação: `/guess-who palpite` com resposta efêmera, sem anúncio público;
    às 22h, revelação com a imagem original e o número de acertos; `/ranking escopo:guess-who`;
    o fim de temporada inclui o Guess Who.
    **Código pronto** em 24/12 (`application/guess_who.py`, `handlers/guess_who.py`; o fim de
    temporada já fecha os dois jogos pelo ciclo comum); ligado nas duas Lambdas. Falta deploy,
    registro global dos comandos, envio das imagens e publicação do catálogo antes das 12h.
19. (31/12) `/guess-who encerrar revelar|cancelar` (Gerenciar Servidor, autor registrado, sem
    encerramento repetido).
    **Código pronto** em 24/12: `/guess-who encerrar acao:` (permissão conferida no backend pelo
    `member.permissions`), troca de estado condicional com `closed_by` na Lambda HTTP e anúncio pela
    agendada (`guess_who_announce`); cancelar avisa sem revelar e mantém os pontos. Falta deploy e
    registro dos comandos.
20. (02/01) Deploy, teste nos dois servidores, seção do Guess Who no documento e README.
    Deploy dos Dias 18–19, comandos globais, 718 imagens e catálogo no ar em 24/12. Documento v0.7
    (seção 6.5, 8.1, 8.2 e 8.4) e README atualizados em 24/12. Falta o teste: primeira rodada em
    25/12 às 12h nos dois servidores, palpite, revelação às 22h e um `/guess-who encerrar`.

## Plano 4 (26/12/2026–03/01/2027, ~3–4 h/dia): Musiquiz

Meta: o Musiquiz no ar nos dois servidores. Requisitos: seção 13 do Mestre (Perguntas 306–429),
no recorte do MVP (sem verificação periódica, CloudTrail, perfil/histórico nem Legal Hold).
O teste do Guess Who (25/12) e o roteiro do Arkdle seguem em paralelo; correções têm prioridade.

Decisões (confirmadas em 25/12):
- Generalizar o jogo de mídia do Guess Who (sessão, participação única, repositório, rodada,
  encerramento), não copiar. Cada jogo informa catálogo, pontos, tipo do anexo e textos.
- Abertura com as mesmas 3 tentativas do Guess Who (não as 5 espaçadas da Q329); duplicata pelo
  SHA-256 (não pelo nome, Q350; conflito já anotado na pendência 430 do Mestre).
- Trechos recortados e metadados preparados pelo usuário (Q311); o acervo legado não tem áudio.

21. (26/12) Generalização: o Guess Who vira configuração do jogo de mídia, sem mudar comportamento.
    **Feito** em 25/12: `domain/media_game.py` (sessão, participação, tentativa única, integridade),
    `application/media_game.py` (`MediaGameSpec` e `MediaGameService`), `application/media_round.py`,
    `DynamoMediaGameRepository(game, title)` e `handlers/media_game.py` (handlers por jogo); o Guess
    Who é `application/guess_who.py` (`GUESS_WHO`). A sessão grava `media.published/revealed` e
    ainda lê o formato antigo (`image.obscured/original`); o anúncio manual é `media_announce`
    (aceita `guess_who_announce`). Falta deploy.
22. (28/12) Domínio e catálogo do Musiquiz: título, artista principal, aliases (ambiguidade
    rejeitada, título incluído), duração; 15 pontos; escopo `MUSIQUIZ` no ranking.
    **Feito** em 25/12: `domain/musiquiz.py` (faixas ativas sem resposta ambígua, título repetido só
    com uma ativa, duração inteira de 1 a 60 s, `musiquiz/<sha256>.mp3|ogg`); catálogo em
    `catalogs/musiquiz/tracks.json` (não `musiquiz/catalogs/`, da Q312: segue o padrão dos outros
    jogos e o IAM `catalogs/*`), `/catalogo enviar jogo:Musiquiz`, `/ranking escopo:musiquiz`;
    a agendada lê `musiquiz/*`. Falta deploy.
23. (30/12) Acervo: `tools/sync_musiquiz.py` (formato real pelo conteúdo, duração, tamanho, chave
    por SHA-256, catálogo); `s3:PutObject` em `musiquiz/*` para o grupo `Operators`.
    **Código pronto** em 25/12: planilha `musicas.csv` (`;`, UTF-8 com BOM, aliases com `|`, `id`
    vazio = nome do arquivo), formato pelos primeiros bytes, duração pelo `mutagen` (só na
    ferramenta), todos os problemas listados antes de enviar; seção em `docs/operacao.md`. Falta
    deploy e os trechos do usuário.
24. (01/01) Rodada, `/musiquiz palpite`, revelação com título, artista, duração e vencedores,
    `/musiquiz encerrar`; ligado nas duas Lambdas.
    **Código pronto** em 26/12: `application/musiquiz.py` (`MUSIQUIZ`), `MusiquizTexts` (vencedores
    pelo nome gravado no palpite, até 10), anexo com tipo pela extensão (`audio/mpeg`/`audio/ogg`);
    sem catálogo publicado (`CatalogNotPublishedError`) o jogo fica parado, sem falha nem alarme.
    Falta deploy, registro dos comandos e o catálogo.
25. (03/01) Deploy, carga, teste nos dois servidores, documento e README.
    **Feito** em 27/12: deploy em 26/12, 80 trechos e catálogo no ar (a primeira publicação revelou
    um defeito, corrigido em `3390b6b`), primeira rodada em 26/12 nos dois servidores sem falhas,
    revelação às 22h com um acerto. Documento v0.8 (seção 6.6, 6.2, 6.5, 8.1, 8.4) e README.
    Falta no roteiro: `/guess-who encerrar` sem permissão e o `/musiquiz palpite` com nome errado.

Plano 4 concluído em 27/12: os três jogos do MVP estão em produção.

## Plano 5 (28/12/2026–04/01/2027, ~3–4 h/dia): v2

Meta: perfil e histórico, exportações e reconciliação de agendamentos (seção 2 da arquitetura), no
recorte enxuto. Requisitos: Mestre, perfil (Q322, Q341), exportações (seção 8) e seção 10.1 da
arquitetura. Fora: cancelamento e retenção configurável de exportações, Legal Hold, reconciliação de
ranking (Q365–369). A transição de temporada de 01/01 é conferida no meio; correções têm prioridade.

Decisões (confirmadas em 27/12):
- `/perfil` responde só a quem pediu (efêmero); `jogador:` mostra o de outro membro.
- Histórico por um índice novo (GSI2 pelo jogador nos itens de participação), sem contadores: as
  estatísticas saem de uma consulta por jogador e temporada (no máximo ~270 itens).
- Exportação entregue como anexo na DM, não por URL pré-assinada (a assinatura da Lambda expira com a
  credencial temporária, antes das 24 h); cópia em `exports/` por 24 h para reenvio.
- Abertura recuperada pela reconciliação só até as 16h (6 h de jogo); depois, o dia fica sem rodada
  na Guild e o proprietário é avisado.

26. (28/12) Histórico: GSI2 nos itens de participação dos três jogos (data, jogo, palpite, resultado,
    pontos, temporada); ferramenta para preencher os dados desde 23/12.
    **Código pronto** em 27/12: GSI2 (`HIST#<guild>#<user>`, `<data>#<jogo>`) gravado com cada
    participação, `domain/history.py`, `DynamoHistoryRepository`, ação `backfill_history` na
    agendada (Query por sessão, sem Scan; idempotente) e seção em `docs/operacao.md`. No ar em
    27/12: deploy e preenchimento (13 participações).
27. (29/12) `/perfil`: partidas, acertos, erros, taxa e pontos, por jogo e geral; `temporada:`.
    **Código pronto** em 27/12: `/perfil ver jogador: temporada:` na Lambda HTTP (efêmero, sem
    Discord), `domain/profile.py` (estatísticas do histórico; Arkdle em andamento só conta depois
    das 22h, como erro) e `application/profile.py`. Falta deploy e registro dos comandos.
28. (30/12) `/perfil historico`: resumo paginado e detalhe de uma rodada; a resposta do dia só
    aparece depois da revelação.
    **Código pronto** em 27/12: `application/history_view.py` (10 por página, botões e menu de
    seleção respondidos na hora, sem trabalho assíncrono), sessões da página num `BatchGetItem`
    (`adapters/dynamodb/round_summaries.py`); resposta só com a sessão COMPLETED (cancelada nunca
    revela) e palpites de outro jogador ocultos até a revelação. Falta deploy e registro dos comandos.
29. (31/12) Exportações: `/exportacao criar|status` (proprietário), trabalho na agendada, CSV/JSON
    de ranking, participações e sorteios, anexo na DM, registro de cada pedido.
    **Código pronto** em 27/12: `domain/exports.py` (pedido, CSV com `;` e BOM, fórmulas
    neutralizadas, JSON), `application/exports.py` (`ExportRequests` na HTTP, `ExportJob` na
    agendada: pedido terminado não é refeito; falha de infraestrutura deixa pendente e retenta),
    pedidos em `PK=EXPORT`, cópia em `exports/` com regra de 1 dia e `/exportacao reenviar` (prazo
    de 24 h conferido no código). Falta deploy e registro dos comandos do proprietário.
30. (02/01) Reconciliação: registro de cada disparo, verificação por hora que executa o que faltou
    dentro da janela segura, confere os agendamentos e avisa o proprietário.
    **Código pronto** em 27/12: `domain/reconcile.py` (janelas: abertura até 16h depois dos 15 min
    de idade máxima, encerramento a partir das 23h e no dia seguinte), `application/reconcile.py`
    (`Reconciler`), registro `RUN#<data>` gravado a cada disparo (`adapters/dynamodb/run_log.py`),
    `SchedulerInspector` e agendamento `priestess-reconcile` aos 20 min; agendamentos fixos com
    nome fixo (o deploy troca os dois). Avisos ao proprietário únicos por dia. Falta deploy.
31. (04/01) Deploy, preenchimento, teste nos dois servidores, documento e README.
    **No ar** em 27/12: deploy dos Dias 27–30 e comandos registrados; reconciliação conferida
    (encerramento de 26/12 registrado, sem revelação repetida). Documento v0.9 (seções 6.7, 7.1,
    8.1 e 10.1) e README. Teste no Discord em 27/12: `/perfil ver|historico`, `/exportacao criar`
    (sorteios do segundo servidor, 7 linhas, entregue na DM), `status` e `reenviar`, sem erros.

Plano 5 concluído em 27/12: perfil, histórico, exportações e reconciliação em produção.

## Plano 6 (28/12/2026–01/01/2027, ~3–4 h/dia): fechamento de portfólio

Meta: o projeto pronto para mostrar em entrevista, sem funcionalidade nova. Itens da seção
"Futuro" continuam fora.

32. (28/12) ADRs da v2 no documento: histórico por índice sem contadores, exportação como anexo na
    DM, reconciliação de hora em hora com janela segura.
    **Feito** em 27/12: ADR-008, ADR-009 e ADR-010 no documento (contexto, decisão, alternativas
    e consequências), na tabela de ADRs e na referência do ADR-007.
33. (29/12) Diagrama de arquitetura com a v2 (documento e `docs/arquitetura.png` do README).
    **Feito** em 27/12: rótulos do diagrama do documento atualizados (perfil, reconciliação de hora
    em hora, DMs, GSI2, exportações no S3) sem redesenho, e `docs/arquitetura.png` regenerado dele.
34. (30/12) Roteiro manual restante: `/guess-who encerrar` sem permissão e `/musiquiz palpite`
    com nome errado; correções, se houver.
    **Feito** em 27/12: nome errado no `/musiquiz palpite` recusado (`UnknownAnswerError`) sem
    gravar participação, então a tentativa não foi gasta; sem correções. O `encerrar` sem permissão
    ficou fora, por decisão do usuário (a recusa tem teste em `test_http_handler.py`).
35. (01/01) Transição de temporada: pódio da beta em #ranking, sem aviso de "sem temporada", primeira
    rodada da `2027-t1` às 12h e registro da reconciliação.
