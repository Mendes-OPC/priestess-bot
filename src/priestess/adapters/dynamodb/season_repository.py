"""Temporadas na tabela única (seção 7.2).

- SEASON / SEASON#<início UTC>#<id>: a temporada; `ended_at` marca a transição do fim.
- SEASONEND#<id> / GUILD#<guild>: o fim já foi anunciado naquela Guild (idempotência).
"""

from datetime import datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.codec import is_conditional_failure, iso, parse_iso, query_all, ser
from priestess.domain.errors import InfrastructureError
from priestess.domain.season import InvalidSeasonError, Season


class DynamoSeasonRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def list_all(self) -> list[Season]:
        items = query_all(
            self._db,
            self._table,
            "season.list_all",
            KeyConditionExpression="PK = :pk",
            ExpressionAttributeValues=ser({":pk": "SEASON"}),
            ConsistentRead=True,
        )
        return [
            Season(
                i["season_id"],
                parse_iso(i["starts_at"]),
                parse_iso(i["ends_at"]),
                parse_iso(i["ended_at"]) if "ended_at" in i else None,
            )
            for i in items
        ]

    def create(self, season: Season) -> None:
        item = {
            "PK": "SEASON",
            "SK": _sk(season),
            "season_id": season.season_id,
            "starts_at": iso(season.starts_at),
            "ends_at": iso(season.ends_at),
        }
        try:
            self._db.put_item(
                TableName=self._table,
                Item=ser(item),
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if is_conditional_failure(exc):
                raise InvalidSeasonError(f"A temporada {season.season_id!r} já existe.") from exc
            raise InfrastructureError(f"DynamoDB falhou em season.create: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em season.create: {exc}") from exc

    def mark_ended(self, season: Season, now: datetime) -> bool:
        try:
            self._db.update_item(
                TableName=self._table,
                Key=ser({"PK": "SEASON", "SK": _sk(season)}),
                UpdateExpression="SET ended_at = :now",
                ConditionExpression="attribute_exists(PK) AND attribute_not_exists(ended_at)",
                ExpressionAttributeValues=ser({":now": iso(now)}),
            )
        except ClientError as exc:
            if is_conditional_failure(exc):
                return False
            raise InfrastructureError(f"DynamoDB falhou em season.mark_ended: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em season.mark_ended: {exc}") from exc
        return True

    def announced(self, season_id: str, guild_id: str) -> bool:
        try:
            resp = self._db.get_item(
                TableName=self._table,
                Key=ser({"PK": f"SEASONEND#{season_id}", "SK": f"GUILD#{guild_id}"}),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"DynamoDB falhou em season.announced: {exc}") from exc
        return "Item" in resp

    def mark_announced(self, season_id: str, guild_id: str, message_id: str, now: datetime) -> None:
        item = {
            "PK": f"SEASONEND#{season_id}",
            "SK": f"GUILD#{guild_id}",
            "message_id": message_id,
            "announced_at": iso(now),
        }
        try:
            self._db.put_item(TableName=self._table, Item=ser(item))
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"DynamoDB falhou em season.mark_announced: {exc}") from exc


def _sk(season: Season) -> str:
    return f"SEASON#{iso(season.starts_at)}#{season.season_id}"
