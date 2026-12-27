"""Sessões de uma página do histórico numa leitura só (BatchGetItem nos itens META)."""

from collections.abc import Iterable
from typing import Any

from priestess.adapters.dynamodb.codec import des, infra, ser
from priestess.adapters.dynamodb.table import PK, SK
from priestess.ports.round_lookup import RoundKey, RoundSummary

MAX_BATCH = 100
"""Limite do BatchGetItem por chamada."""


def _summary(item: dict[str, Any]) -> RoundSummary:
    answer = item["answer"]
    details = tuple((k, str(v)) for k, v in (answer.get("details") or {}).items())
    return RoundSummary(answer["id"], answer["name"], item["status"], details)


class DynamoRoundSummaries:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def get_many(self, guild_id: str, keys: Iterable[RoundKey]) -> dict[RoundKey, RoundSummary]:
        wanted = {f"SESSION#{guild_id}#{game}#{day.isoformat()}": (day, game) for day, game in keys}
        found: dict[RoundKey, RoundSummary] = {}
        pks = list(wanted)
        # A página do histórico cabe num lote; a exportação de uma temporada pede ~270 chaves.
        for start in range(0, len(pks), MAX_BATCH):
            self._fetch(pks[start : start + MAX_BATCH], wanted, found)
        return found

    def _fetch(
        self, pks: list[str], wanted: dict[str, RoundKey], found: dict[RoundKey, RoundSummary]
    ) -> None:
        pending = [ser({PK: pk, SK: "META"}) for pk in pks]
        while pending:
            with infra("get_many"):
                resp = self._db.batch_get_item(RequestItems={self._table: {"Keys": pending}})
            for raw in resp.get("Responses", {}).get(self._table, []):
                item = des(raw)
                found[wanted[item[PK]]] = _summary(item)
            # Chaves não processadas (limite de vazão) voltam para a próxima volta.
            pending = resp.get("UnprocessedKeys", {}).get(self._table, {}).get("Keys", [])
