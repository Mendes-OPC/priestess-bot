"""Registro dos disparos do agendador (abertura e encerramento) por dia, para a reconciliação."""

from datetime import date
from typing import Any

from botocore.exceptions import ClientError

from priestess.adapters.dynamodb.codec import (
    des,
    infra,
    is_conditional_failure,
    iso,
    parse_iso,
    ser,
)
from priestess.adapters.dynamodb.table import PK, SK
from priestess.domain.errors import InfrastructureError
from priestess.domain.reconcile import TriggerRun


def run_pk(day: date) -> str:
    return f"RUN#{day.isoformat()}"


class DynamoRunLog:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def record(self, run: TriggerRun) -> None:
        with infra("run_log.record"):
            self._db.update_item(
                TableName=self._table,
                Key=ser({PK: run_pk(run.day), SK: run.action}),
                UpdateExpression=(
                    "SET #src = :src, #at = :at, done = :done, failed = :failed, "
                    "skipped = :skipped ADD attempts :one"
                ),
                ExpressionAttributeNames={"#src": "source", "#at": "at"},
                ExpressionAttributeValues=ser(
                    {
                        ":src": run.source,
                        ":at": iso(run.at),
                        ":done": run.done,
                        ":failed": dict(run.failed),
                        ":skipped": dict(run.skipped),
                        ":one": 1,
                    }
                ),
            )

    def get(self, day: date, action: str) -> TriggerRun | None:
        with infra("run_log.get"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=ser({PK: run_pk(day), SK: action}),
                ConsistentRead=True,
            )
        if "Item" not in resp:
            return None
        item = des(resp["Item"])
        if "at" not in item:
            return None  # só a marca de aviso, sem disparo registrado
        return TriggerRun(
            day=day,
            action=action,
            source=item["source"],
            at=parse_iso(item["at"]),
            done=int(item.get("done", 0)),
            failed=dict(item.get("failed") or {}),
            skipped=dict(item.get("skipped") or {}),
            attempts=int(item.get("attempts", 1)),
            alerted=bool(item.get("alerted", False)),
        )

    def mark_alerted(self, day: date, action: str) -> bool:
        try:
            self._db.update_item(
                TableName=self._table,
                Key=ser({PK: run_pk(day), SK: action}),
                UpdateExpression="SET alerted = :t",
                ConditionExpression="attribute_not_exists(alerted) OR alerted = :f",
                ExpressionAttributeValues=ser({":t": True, ":f": False}),
            )
        except ClientError as exc:
            if is_conditional_failure(exc):
                return False
            raise InfrastructureError(f"DynamoDB falhou em run_log.mark_alerted: {exc}") from exc
        return True
