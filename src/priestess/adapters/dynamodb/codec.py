"""Conversões e tratamento de erro comuns aos repositórios DynamoDB."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def iso(moment: datetime) -> str:
    """UTC com largura fixa, para que a ordem de texto seja a ordem do tempo."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def ser(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _serializer.serialize(v) for k, v in item.items() if v is not None}


def des(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _plain(_deserializer.deserialize(v)) for k, v in item.items()}


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


@contextmanager
def infra(action: str) -> Iterator[None]:
    """Falha do DynamoDB vira InfrastructureError, nunca "não encontrado"."""
    try:
        yield
    except (ClientError, BotoCoreError) as exc:
        raise InfrastructureError(f"DynamoDB falhou em {action}: {exc}") from exc


def cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons", [])
    return [r.get("Code", "None") for r in reasons]


def is_conditional_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def query_all(client: Any, table: str, action: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Query paginada até o fim, já desserializada."""
    items: list[dict[str, Any]] = []
    start: dict[str, Any] | None = None
    while True:
        params = {"TableName": table, **kwargs}
        if start:
            params["ExclusiveStartKey"] = start
        with infra(action):
            resp = client.query(**params)
        items.extend(des(i) for i in resp.get("Items", []))
        start = resp.get("LastEvaluatedKey")
        if not start:
            return items
