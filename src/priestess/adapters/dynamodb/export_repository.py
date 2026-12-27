"""Registro dos pedidos de exportação e participações de uma rodada para exportar.

Os pedidos ficam numa partição só (PK "EXPORT"): são raros (comando do proprietário), e o ID
começa pelo instante do pedido, então a ordem da chave já é a ordem cronológica.
"""

from datetime import date
from typing import Any

from priestess.adapters.dynamodb.codec import des, infra, iso, parse_iso, query_all, ser
from priestess.adapters.dynamodb.history_repository import entry_from_item
from priestess.adapters.dynamodb.table import GSI2SK, PK, SK
from priestess.domain.exports import ExportRequest, ExportStatus
from priestess.ports.exports import RoundPlayer

EXPORT_PK = "EXPORT"


def _item(r: ExportRequest) -> dict[str, Any]:
    item: dict[str, Any] = {
        PK: EXPORT_PK,
        SK: r.export_id,
        "guild_id": r.guild_id,
        "season_id": r.season_id,
        "kind": r.kind,
        "fmt": r.fmt,
        "requested_by": r.requested_by,
        "requested_at": iso(r.requested_at),
        "status": r.status.value,
        "rows": r.rows,
        "size": r.size,
    }
    if r.finished_at:
        item["finished_at"] = iso(r.finished_at)
    if r.error:
        item["error"] = r.error
    return item


def _request(item: dict[str, Any]) -> ExportRequest:
    return ExportRequest(
        export_id=item[SK],
        guild_id=item["guild_id"],
        season_id=item["season_id"],
        kind=item["kind"],
        fmt=item["fmt"],
        requested_by=item["requested_by"],
        requested_at=parse_iso(item["requested_at"]),
        status=ExportStatus(item["status"]),
        rows=int(item.get("rows", 0)),
        size=int(item.get("size", 0)),
        finished_at=parse_iso(item["finished_at"]) if "finished_at" in item else None,
        error=item.get("error"),
    )


class DynamoExportRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def create(self, request: ExportRequest) -> None:
        with infra("export.create"):
            self._db.put_item(
                TableName=self._table,
                Item=ser(_item(request)),
                ConditionExpression="attribute_not_exists(PK)",
            )

    def get(self, export_id: str) -> ExportRequest | None:
        with infra("export.get"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=ser({PK: EXPORT_PK, SK: export_id}),
                ConsistentRead=True,
            )
        return _request(des(resp["Item"])) if "Item" in resp else None

    def save(self, request: ExportRequest) -> None:
        with infra("export.save"):
            self._db.put_item(TableName=self._table, Item=ser(_item(request)))

    def recent(self, limit: int) -> list[ExportRequest]:
        with infra("export.recent"):
            resp = self._db.query(
                TableName=self._table,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues=ser({":pk": EXPORT_PK}),
                ScanIndexForward=False,
                Limit=limit,
            )
        return [_request(des(i)) for i in resp.get("Items", [])]


class DynamoParticipationSource:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def players(self, guild_id: str, game: str, day: date) -> list[RoundPlayer]:
        items = query_all(
            self._db,
            self._table,
            "export.players",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :p)",
            ExpressionAttributeValues=ser(
                {":pk": f"SESSION#{guild_id}#{game}#{day.isoformat()}", ":p": "PLAYER#"}
            ),
        )
        # Só os itens com a chave do histórico têm o formato comum (todos, depois do Dia 26).
        return [
            RoundPlayer(i["user_id"], i.get("display_name", ""), entry_from_item(i))
            for i in items
            if GSI2SK in i
        ]
