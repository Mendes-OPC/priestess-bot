"""Temporadas na tabela única: SEASON / SEASON#<início UTC>#<id> (seção 7.2)."""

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
            Season(i["season_id"], parse_iso(i["starts_at"]), parse_iso(i["ends_at"]))
            for i in items
        ]

    def create(self, season: Season) -> None:
        item = {
            "PK": "SEASON",
            "SK": f"SEASON#{iso(season.starts_at)}#{season.season_id}",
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
