"""Preenche as chaves do GSI2 nas participações gravadas antes do histórico existir (Dia 26).

Percorre Guild x dia x jogo e lê as participações de cada sessão pela chave (Query), sem Scan:
o número de sessões é pequeno e conhecido. Cada item só é atualizado se ainda não tem GSI2PK,
então rodar de novo não muda nada.
"""

from collections.abc import Iterable
from datetime import date
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.codec import is_conditional_failure, query_all, ser
from priestess.adapters.dynamodb.table import GSI2PK, PK, SK, history_keys
from priestess.domain.errors import InfrastructureError
from priestess.domain.history import GAMES


def backfill_history(
    client: Any, table: str, guild_ids: Iterable[str], days: Iterable[date]
) -> int:
    """Devolve quantas participações ganharam as chaves do histórico."""
    filled = 0
    days = list(days)
    for guild_id in guild_ids:
        for day in days:
            for game in GAMES:
                pk = f"SESSION#{guild_id}#{game}#{day.isoformat()}"
                players = query_all(
                    client,
                    table,
                    "backfill_history",
                    KeyConditionExpression="PK = :pk AND begins_with(SK, :p)",
                    ExpressionAttributeValues=ser({":pk": pk, ":p": "PLAYER#"}),
                )
                for item in players:
                    if GSI2PK in item:
                        continue
                    filled += _fill(client, table, item, guild_id, day, game)
    return filled


def _fill(
    client: Any, table: str, item: dict[str, Any], guild_id: str, day: date, game: str
) -> int:
    keys = history_keys(guild_id, item["user_id"], day, game)
    names = {f"#k{i}": k for i, k in enumerate(keys)}
    values = {f":v{i}": v for i, v in enumerate(keys.values())}
    try:
        client.update_item(
            TableName=table,
            Key=ser({PK: item[PK], SK: item[SK]}),
            UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(keys))),
            ConditionExpression="attribute_exists(PK) AND attribute_not_exists(#k0)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=ser(values),
        )
    except ClientError as exc:
        if is_conditional_failure(exc):
            return 0  # outra execução preencheu primeiro
        raise InfrastructureError(f"DynamoDB falhou em backfill_history: {exc}") from exc
    except BotoCoreError as exc:
        raise InfrastructureError(f"DynamoDB falhou em backfill_history: {exc}") from exc
    return 1
