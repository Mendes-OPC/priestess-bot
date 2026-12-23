# Ferramentas offline

Scripts que rodam na máquina do desenvolvedor, fora do pacote da Lambda
(ex.: geração das imagens obscurecidas do Guess Who com OpenCV).

| Script | Para quê |
|---|---|
| `build_lambda.py` | Monta `build/lambda` (dependências ARM64 + código). Rode antes de `cdk synth/deploy`. |
| `convert_legacy_catalog.py` | Gera `catalogs/arkdle/operators.json` a partir do catálogo do bot antigo. |
| `register_commands.py` | Registra os comandos do catálogo único no Discord (token lido do SSM). |
| `open_round.py` | Abre a rodada de hoje num servidor sem o agendador (só para testes). |
| `create_season.py` | Cadastra uma temporada, até existir o `/temporada criar`. |
