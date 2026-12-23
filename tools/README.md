# Ferramentas offline

Scripts que rodam na máquina do desenvolvedor, fora do pacote da Lambda
(ex.: geração das silhuetas do Guess Who com Pillow).

| Script | Para quê |
|---|---|
| `build_lambda.py` | Monta `build/lambda` (dependências ARM64 + código). Rode antes de `cdk synth/deploy`. |
| `convert_legacy_catalog.py` | Gera `catalogs/arkdle/operators.json` a partir do catálogo do bot antigo. |
| `register_commands.py` | Registra os comandos do catálogo único no Discord (token lido do SSM). `--owner` inclui `/temporada`, só num servidor. |
| `sync_guess_who.py` | Gera as silhuetas do Guess Who, envia as imagens ao S3 (chave pelo SHA-256) e monta `catalogs/guess-who/operators.json`. `--dry-run` não envia; `--sheet` grava uma folha para revisão. |
| `open_round.py` | Abre a rodada de hoje num servidor sem o agendador (só para testes). |
