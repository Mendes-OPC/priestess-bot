"""Esquema da tabela única (seção 7.2). Usado pela infraestrutura (CDK) e pelos testes."""

from datetime import date

PK = "PK"
SK = "SK"
GSI1 = "GSI1"
GSI1PK = "GSI1PK"
GSI1SK = "GSI1SK"
GSI2 = "GSI2"
GSI2PK = "GSI2PK"
GSI2SK = "GSI2SK"
"""Histórico por jogador: só os itens de participação têm estas chaves (índice esparso)."""


def history_keys(guild_id: str, user_id: str, round_date: date, game: str) -> dict[str, str]:
    """Chaves do GSI2 de uma participação: por Guild e jogador, em ordem de data e jogo."""
    return {
        GSI2PK: f"HIST#{guild_id}#{user_id}",
        GSI2SK: f"{round_date.isoformat()}#{game}",
        "game": game,
    }


def create_table_kwargs(table_name: str) -> dict:
    """Parâmetros de create_table com o mesmo desenho da tabela de produção."""
    return {
        "TableName": table_name,
        "BillingMode": "PAY_PER_REQUEST",
        "KeySchema": [
            {"AttributeName": PK, "KeyType": "HASH"},
            {"AttributeName": SK, "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": name, "AttributeType": "S"}
            for name in (PK, SK, GSI1PK, GSI1SK, GSI2PK, GSI2SK)
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": GSI1,
                "KeySchema": [
                    {"AttributeName": GSI1PK, "KeyType": "HASH"},
                    {"AttributeName": GSI1SK, "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": GSI2,
                "KeySchema": [
                    {"AttributeName": GSI2PK, "KeyType": "HASH"},
                    {"AttributeName": GSI2SK, "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    }
