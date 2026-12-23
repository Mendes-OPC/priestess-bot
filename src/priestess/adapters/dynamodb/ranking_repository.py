"""Ranking pelo GSI1 (seção 7.3): a chave de ordenação já embute os desempates."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.arkdle_repository import ALL, GAME, rank_pk, score_pk
from priestess.adapters.dynamodb.codec import des, infra, is_conditional_failure, ser
from priestess.adapters.dynamodb.table import GSI1
from priestess.domain.errors import InfrastructureError
from priestess.ports.ranking_repository import RankingRow

SCOPES = (GAME, ALL)
"""Escopos com placar no MVP atual. Guess Who e Musiquiz entram na semana 2."""


def _row(item: dict[str, Any]) -> RankingRow:
    return RankingRow(
        user_id=item["user_id"],
        display_name=item.get("display_name", ""),
        score=item.get("score", 0),
        wins=item.get("wins", 0),
        matches=item.get("matches", 0),
        sort_key=item["GSI1SK"],
    )


class DynamoRankingRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def page(
        self, guild_id: str, season_id: str, scope: str, after: str | None, limit: int
    ) -> list[RankingRow]:
        condition = "GSI1PK = :pk"
        values: dict[str, Any] = {":pk": rank_pk(guild_id, season_id, scope)}
        if after:
            condition += " AND GSI1SK > :after"
            values[":after"] = after
        with infra("ranking.page"):
            resp = self._db.query(
                TableName=self._table,
                IndexName=GSI1,
                KeyConditionExpression=condition,
                ExpressionAttributeValues=ser(values),
                Limit=limit,
            )
        return [_row(des(i)) for i in resp.get("Items", [])]

    def get_row(self, guild_id: str, season_id: str, scope: str, user_id: str) -> RankingRow | None:
        with infra("ranking.get_row"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=ser({"PK": score_pk(guild_id, season_id), "SK": f"{scope}#{user_id}"}),
                ConsistentRead=True,
            )
        item = des(resp["Item"]) if "Item" in resp else None
        return _row(item) if item and "GSI1SK" in item else None

    def count_ahead(self, guild_id: str, season_id: str, scope: str, sort_key: str) -> int:
        total, start = 0, None
        while True:
            params: dict[str, Any] = {
                "TableName": self._table,
                "IndexName": GSI1,
                "KeyConditionExpression": "GSI1PK = :pk AND GSI1SK < :key",
                "ExpressionAttributeValues": ser(
                    {":pk": rank_pk(guild_id, season_id, scope), ":key": sort_key}
                ),
                "Select": "COUNT",
            }
            if start:
                params["ExclusiveStartKey"] = start
            with infra("ranking.count_ahead"):
                resp = self._db.query(**params)
            total += resp.get("Count", 0)
            start = resp.get("LastEvaluatedKey")
            if not start:
                return total

    def hide(self, guild_id: str, season_id: str, user_id: str) -> None:
        for scope in SCOPES:
            try:
                self._db.update_item(
                    TableName=self._table,
                    Key=ser({"PK": score_pk(guild_id, season_id), "SK": f"{scope}#{user_id}"}),
                    UpdateExpression="SET #m = :f REMOVE GSI1PK, GSI1SK",
                    ConditionExpression="attribute_exists(PK)",
                    ExpressionAttributeNames={"#m": "member"},
                    ExpressionAttributeValues=ser({":f": False}),
                )
            except ClientError as exc:
                if not is_conditional_failure(exc):  # sem placar nesse escopo: nada a esconder
                    raise InfrastructureError(f"DynamoDB falhou em ranking.hide: {exc}") from exc
            except BotoCoreError as exc:
                raise InfrastructureError(f"DynamoDB falhou em ranking.hide: {exc}") from exc
