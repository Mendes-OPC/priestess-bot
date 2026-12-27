# Priestess Bot

Bot de jogos para Discord com tema Arknights. Rodadas diárias por servidor, temporadas e ranking, numa
arquitetura serverless na AWS.

É uma reescrita do zero de um bot antigo, que perdia pontos sob concorrência e misturava regras,
banco e Discord no mesmo código. O foco aqui é **correção sob concorrência**, **custo perto de zero** em
baixo uso e **código testável sem AWS nem Discord**.

| Jogo | Situação |
|---|---|
| **Arkdle**: adivinhe o operador do dia com dicas progressivas | Em produção |
| **Guess Who**: reconheça o operador pela silhueta; uma tentativa por dia | Em produção desde 25/12/2026 |
| **Musiquiz**: reconheça a música por um trecho de até 60 s; uma tentativa por dia | Em produção desde 26/12/2026 |

Desde 27/12/2026 também estão no ar o perfil e o histórico de cada jogador (`/perfil`), as exportações
do proprietário em CSV ou JSON (`/exportacao`) e a reconciliação de hora em hora do agendador.

![Arquitetura: o palpite responde na hora; o que depende do Discord roda na Lambda agendada](docs/arquitetura.png)

## Como funciona

- **Interações por HTTP, sem conexão persistente.** O Discord entrega cada comando assinado ao API
  Gateway, e a Lambda HTTP confere a assinatura Ed25519 e responde em menos de 3 segundos, tocando só o
  DynamoDB e o S3.
- **O que depende do Discord sai do caminho da interação.** Publicar a rodada, criar canais e montar o
  ranking (que confirma quem ainda é membro) rodam na Lambda agendada, disparada pelo EventBridge
  Scheduler às 12h e às 22h (fuso de São Paulo) ou pela Lambda HTTP de forma assíncrona.
- **Uma tabela DynamoDB, sem Scan.** Cada palpite é uma única transação condicional: verifica se a
  rodada está aberta e no prazo, grava a participação e atualiza os placares do jogo e geral. Dois
  acertos simultâneos do mesmo jogador geram uma pontuação só, o bug que existia no bot antigo.
- **Mídia conferida por hash.** As imagens do Guess Who e os trechos do Musiquiz ficam no S3 com a
  chave pelo SHA-256 do conteúdo, então nunca são sobrescritos e uma duplicata aparece de graça. A
  sessão guarda a versão exata da mídia sorteada, e a Lambda confere o hash antes de publicar.
- **Um jogo de mídia, duas configurações.** Guess Who e Musiquiz dividem sessão, tentativa única,
  repositório, rodada e encerramento manual; cada jogo informa só regras, catálogo, mídia e textos.
  Um jogo sem catálogo publicado fica parado, sem falha nem alarme.
- **Ranking por índice.** A chave de ordenação do GSI já embute os desempates (maior pontuação, quem
  chegou primeiro, menor ID), então o top 10 é uma Query e a paginação usa a própria chave como cursor.
- **Histórico sem contadores.** Cada participação entra num índice esparso por jogador (GSI2); o
  `/perfil` calcula partidas, acertos e pontos na leitura, então não há contador que possa divergir.
- **Exportações pela DM.** A Lambda HTTP registra o pedido e a agendada manda o arquivo como anexo na
  DM, com uma cópia no S3 por 24 h. O CSV neutraliza fórmulas em nomes de jogadores (injeção de CSV).
- **Falhas visíveis e recuperadas.** As falhas do agendador caem em duas filas SQS, uma para falha de
  entrega e outra para falha de execução, cada uma com alarme. Cada disparo fica registrado, e uma
  verificação de hora em hora refaz o que faltou: a abertura até as 16h, o encerramento sem prazo.
  Todo o processamento é idempotente, então refazer é seguro.

## Decisões principais

| Decisão | Por quê |
|---|---|
| HTTP Interactions em vez do Gateway do Discord | Nada ligado 24 h: paga-se por interação |
| Monólito modular com duas Lambdas | Perfis opostos (3 s × minutos) num só pacote e num só código |
| DynamoDB em tabela única | Padrões de acesso conhecidos, transações e custo sob demanda |
| Snapshot da resposta na sessão | Editar o catálogo não muda a resposta de uma rodada em andamento |
| Falhas do agendador em duas camadas | O Scheduler só sabe se entregou; quem retenta a execução é a Lambda |
| AWS CDK em Python | A infraestrutura na mesma linguagem e no mesmo repositório do código |

Cada decisão tem um ADR com contexto, alternativas e consequências no Documento de Arquitetura.

## Código

```text
src/priestess/
  domain/        regras puras: pontuação, sorteio, temporadas (sem AWS, sem Discord)
  application/   casos de uso: palpite, rodadas, setup, ranking, perfil, exportações, reconciliação
  ports/         interfaces que os casos de uso usam
  adapters/      DynamoDB, S3, Discord (assinatura e REST), invocação assíncrona
  handlers/      pontos de entrada das Lambdas, catálogo de comandos e composição
infra/           stack CDK
catalogs/        catálogos do Arkdle (178 operadores), do Guess Who (359) e do Musiquiz (80)
tools/           build do pacote, registro de comandos, envio do acervo do Guess Who e do Musiquiz
tests/           unitários e integração (moto)
```

A regra de dependência `handlers -> application -> domain` é verificada por
`tests/unit/test_architecture.py`: o domínio não importa boto3, Discord nem HTTP. Erros de regra
(`DomainError`) e de infraestrutura (`InfrastructureError`) são separados, e uma falha do banco nunca
vira "rodada não encontrada".

## Testes

414 testes, rodados no CI a cada push junto com o lint e o `cdk synth`:

- **Domínio e casos de uso** com fakes em memória.
- **Repositórios** contra o DynamoDB e o S3 do [moto](https://github.com/getmoto/moto), nunca contra
  recursos reais.
- **Concorrência:** duas escritas a partir da mesma leitura, em que só a primeira pode valer. Os testes
  falham se as condições da transação forem removidas.
- **Contrato com o Discord:** interações assinadas com uma chave gerada no teste.

```powershell
pip install -r requirements-dev.txt
ruff check .
pytest -q
```

## Deploy

Pré-requisitos: conta AWS com o CDK em bootstrap e, no SSM Parameter Store, a chave pública
(`/priestess/discord/public-key`), o ID da aplicação (`/priestess/discord/application-id`), o ID do
usuário proprietário (`/priestess/discord/owner-id`) e o token do bot (`/priestess/discord/bot-token`,
SecureString). Nenhum segredo fica em arquivo.

```powershell
python tools/build_lambda.py
cd infra; cdk deploy
```

Depois: enviar `catalogs/arkdle/operators.json` ao bucket, colar a URL de saída no Discord Developer
Portal, registrar os comandos (`tools/register_commands.py`, com `--guild <id> --owner-only` no servidor de administração)
e cadastrar uma temporada com `/temporada criar`. Para o Guess Who, `tools/sync_guess_who.py` gera as
silhuetas e envia as imagens com o perfil de operador; para o Musiquiz, `tools/sync_musiquiz.py` confere
e envia os trechos listados em `musicas.csv`. Os catálogos seguem por `/catalogo enviar`. Acesso sem a conta root, reprocessamento de
falhas e o roteiro de teste estão em [docs/operacao.md](docs/operacao.md).

## Custo

Com 100 servidores ativos, a estimativa fica em torno de US$ 1 por mês. O custo acompanha o uso:
sem jogadores, fica perto de zero.

## Direitos autorais

Projeto de fã, sem fins comerciais. Arknights, seus nomes, imagens e músicas pertencem à
Hypergryph/Yostar. O bot é privado e sem monetização, e qualquer material é removido se os detentores
dos direitos pedirem.
