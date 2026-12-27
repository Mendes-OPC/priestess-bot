"""Histórico do jogador pelo GSI2 (seção 7): uma Query por Guild e jogador, sem Scan.

O GSI2 é esparso: só os itens PLAYER# das sessões têm GSI2PK. A chave de ordenação começa pela
data, então um intervalo de dias é um BETWEEN na própria chave.
"""

from datetime import date
from typing import Any

from priestess.adapters.dynamodb.codec import query_all, ser
from priestess.adapters.dynamodb.table import GSI2, GSI2PK, GSI2SK
from priestess.domain.history import HistoryEntry, RoundResult

ARKDLE_RESULTS = {
    "WON": RoundResult.WON,
    "FAILED": RoundResult.MISSED,
    "PLAYING": RoundResult.PLAYING,
}


def entry_from_item(item: dict[str, Any]) -> HistoryEntry:
    """Traduz a participação de cada jogo para a linha comum do histórico."""
    day, game = item[GSI2SK].split("#", 1)
    if game == "ARKDLE":
        result = ARKDLE_RESULTS[item["status"]]
        guesses = tuple(item.get("guesses", []))
    else:
        result = RoundResult.WON if item.get("correct") else RoundResult.MISSED
        guesses = (item["guess_id"],)
    return HistoryEntry(
        game=game,
        round_date=date.fromisoformat(day),
        season_id=item["season_id"],
        result=result,
        points=int(item.get("points", 0)),
        guesses=guesses,
    )


class DynamoHistoryRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def list_entries(
        self, guild_id: str, user_id: str, first_day: date, last_day: date
    ) -> list[HistoryEntry]:
        items = query_all(
            self._db,
            self._table,
            "list_entries",
            IndexName=GSI2,
            KeyConditionExpression="#pk = :pk AND #sk BETWEEN :first AND :last",
            ExpressionAttributeNames={"#pk": GSI2PK, "#sk": GSI2SK},
            ExpressionAttributeValues=ser(
                {
                    ":pk": f"HIST#{guild_id}#{user_id}",
                    ":first": first_day.isoformat(),
                    # "~" vem depois de "#": inclui todos os jogos do último dia.
                    ":last": f"{last_day.isoformat()}~",
                }
            ),
            ScanIndexForward=False,
        )
        return [entry_from_item(item) for item in items]
