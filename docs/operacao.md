# Operação

Guia do dia a dia: acesso à AWS, deploy, teste de ponta a ponta e reprocessamento de falhas. Os
alarmes e a primeira ação de cada um estão na seção 11 do Documento de Arquitetura.

## Acesso à AWS (sem a conta root)

A stack cria o grupo IAM de operadores (saída `OperatorsGroup`). A política dele permite:

- assumir os papéis do bootstrap do CDK, que fazem o deploy;
- ler e gravar os parâmetros `/priestess/*` no SSM;
- reinvocar a função agendada e ler e apagar mensagens das duas filas de falha;
- ler os logs das duas funções, a tabela, os agendamentos e as saídas da stack.

Ela não dá nenhum acesso amplo. O usuário e a chave de acesso ficam fora do código:

1. No console do IAM, crie um usuário (sem acesso ao console) e adicione-o ao grupo da saída
   `OperatorsGroup`.
2. Crie uma chave de acesso para uso na CLI e configure um perfil:
   ```powershell
   aws configure --profile priestess
   ```
3. Use o perfil e confira que ele não é a root:
   ```powershell
   $env:AWS_PROFILE = "priestess"
   aws sts get-caller-identity
   ```
4. Com o perfil funcionando (`cdk diff` sem os avisos "could not assume"), apague as chaves de acesso
   da conta root e ative o MFA nela.

## Deploy

```powershell
python tools/build_lambda.py
cd infra; cdk deploy --output C:\Users\user\.cdk-out\priestess
```

Depois de mudar o catálogo de comandos, registre de novo (o PUT substitui todos os comandos do
escopo). Os comandos dos jogadores são globais, para funcionar em qualquer servidor que instale o
bot; os do proprietário ficam só no servidor de administração:

```powershell
python tools/register_commands.py
python tools/register_commands.py --guild ID_DO_SERVIDOR_DE_ADMINISTRACAO --owner-only
```

## Teste do zero num segundo servidor

1. Adicione o bot pelo link de convite. Os canais da categoria PRIESTESS BOT devem aparecer em
   segundos, sem nenhum comando (webhook de instalação e setup assíncrono).
2. Na próxima abertura às 12h, a rodada do Arkdle deve ser publicada em #arkdle nos dois servidores.
3. Jogue com duas contas: palpite errado, palpite certo, `/arkdle dicas` e `/ranking`. O acerto é
   anunciado no canal e entra no ranking.
4. Às 22h, a resposta é revelada em #arkdle.
5. Remova o bot do segundo servidor. Na abertura seguinte, o relatório do log mostra a Guild como
   pulada ("bot removido do servidor"), sem alarme.
6. Adicione o bot de novo: ele é reativado e os canais existentes são reaproveitados.
7. Fim de temporada: em 01/01 à 0h, o pódio da `beta-2026-12` sai em #ranking. Sem uma próxima
   temporada cadastrada, o proprietário recebe uma mensagem direta.

## Acervo do Guess Who

As imagens ficam fora do repositório (`Priestess-Bot-Dev/original`). A ferramenta gera as
silhuetas, envia só o que ainda não está no bucket e grava o catálogo; depois, o catálogo é
publicado pelo Discord, que confere se todas as imagens citadas existem:

```powershell
python tools/sync_guess_who.py --source "CAMINHO\Priestess-Bot-Dev\original" --sheet build\guess-who-silhuetas.png
```

Revise a folha: uma silhueta que virou borrão vai para `catalogs/guess-who/disabled.txt` (não é
sorteada, mas o nome continua valendo como palpite). Rode de novo e publique com
`/catalogo enviar jogo:Guess Who` anexando `catalogs/guess-who/operators.json`.

## Acervo do Musiquiz

Os trechos já recortados (MP3 ou OGG, até 60 s) ficam numa pasta fora do repositório, com uma
planilha `musicas.csv` (UTF-8, separada por ponto e vírgula, como o Excel grava):

```text
arquivo;titulo;artista;aliases;ativo;id
alive.mp3;Alive;Monster Siren Records;Alive (Instrumental);sim;
```

`aliases` separados por `|`; `ativo` vazio vale sim; `id` vazio vem do nome do arquivo e não
deve mudar depois (é a chave do histórico). Confira primeiro sem enviar nada:

```powershell
python tools/sync_musiquiz.py --source "CAMINHO\trechos" --dry-run
```

A ferramenta confere o formato pelo conteúdo, mede a duração e lista todos os problemas antes de
enviar. Sem erros, rode sem `--dry-run` e publique com `/catalogo enviar jogo:Musiquiz` anexando
`catalogs/musiquiz/tracks.json`. São necessárias pelo menos 8 músicas ativas.

## Preencher o histórico (uma vez, depois do deploy do Dia 26)

As participações gravadas antes do histórico não têm as chaves do índice do `/perfil`. Uma
invocação da função agendada as preenche, do início da primeira temporada até hoje, nas Guilds
ativas. Rodar de novo não muda nada:

```powershell
aws lambda invoke --function-name NOME_DA_FUNCAO_AGENDADA --cli-binary-format raw-in-base64-out --payload '{"action":"backfill_history"}' saida.json
```

A saída diz quantas participações foram preenchidas (`filled`).

## Exportações

`/exportacao criar dados: formato: servidor: temporada:` (comando do proprietário, só no servidor
de teste) registra o pedido e a função agendada manda o arquivo na sua DM. `servidor:` é o ID do
servidor exportado (padrão: o atual); `temporada:` vale a vigente se ficar vazia.

- Ranking: uma linha por jogador e escopo (geral e cada jogo), na ordem do ranking.
- Participações: uma linha por palpite, do primeiro dia da temporada até hoje.
- Sorteios: a resposta de cada rodada; a rodada ainda aberta sai sem a resposta.

`/exportacao status` lista os 10 pedidos mais recentes. Um pedido que ficou "gerando" esgotou as
retentativas e está na fila de falhas (seção abaixo). `/exportacao reenviar id:` manda de novo um
arquivo entregue nas últimas 24 h; a cópia em `exports/` é apagada pela regra do bucket.

## Reconciliação (de hora em hora)

O agendamento `priestess-reconcile` roda aos 20 min de cada hora e lê o registro dos disparos
(`PK=RUN#<data>` na tabela, um item por abertura e encerramento):

- abertura das 12h que não aconteceu ou falhou numa Guild: refeita até as 16h. Depois, o dia fica
  sem rodada onde faltou e o proprietário recebe uma DM (uma por dia);
- encerramento das 22h: refeito a partir das 23h e no dia seguinte, sem prazo;
- fins de temporada pendentes: processados;
- agendamentos: avisa se `priestess-open-rounds` ou `priestess-close-rounds` sumiu ou foi
  desativado, e recria o fim de uma temporada futura que sumiu.

Ver o registro de um dia:

```powershell
aws dynamodb query --profile priestess --region sa-east-1 --table-name <tabela> --key-condition-expression "PK = :pk" --expression-attribute-values '{\":pk\":{\"S\":\"RUN#2026-12-28\"}}'
```

Deploy: evite 11h45–12h15 e 21h45–22h15. Uma mudança nos agendamentos fixos troca o recurso, e
um disparo nesse intervalo pode se perder (a reconciliação recupera, mas com até 1 h de atraso).

## Ler os logs

Os nomes dos grupos de log estão nas saídas `ScheduledLogGroup` e `HttpLogGroup`. Cada execução
da função agendada termina com um relatório JSON (`done`, `skipped`, `failed`):

```powershell
aws logs filter-log-events --log-group-name NOME_DO_GRUPO --filter-pattern '"action"' --start-time ((Get-Date).AddHours(-12).ToUniversalTime() - [datetime]'1970-01-01').TotalMilliseconds.ToString('0')
```

## Reprocessar uma falha do agendador

As duas filas guardam o evento por 14 dias. Todos os eventos são idempotentes, então reenviar é
seguro.

1. Leia a mensagem (a URL da fila está no console do SQS):
   ```powershell
   aws sqs receive-message --queue-url URL_DA_FILA --max-number-of-messages 1
   ```
   - **Fila de execução** (destino OnFailure da Lambda): o evento original está em `requestPayload`,
     e o erro em `responsePayload`.
   - **Fila de entrega** (DLQ do Scheduler): o corpo é o evento que o Scheduler não conseguiu
     entregar.
2. Corrija a causa e reinvoque a função agendada com o evento original salvo em `evento.json`:
   ```powershell
   aws lambda invoke --function-name NOME_DA_FUNCAO_AGENDADA --cli-binary-format raw-in-base64-out --payload file://evento.json saida.json
   ```
3. Confirme o resultado em `saida.json` e apague a mensagem da fila com o `ReceiptHandle`:
   ```powershell
   aws sqs delete-message --queue-url URL_DA_FILA --receipt-handle RECEIPT_HANDLE
   ```

Uma abertura reprocessada depois de 1 h do horário programado é descartada de propósito (ADR-007): é
melhor ficar sem rodada do que abrir fora de hora.
