"""Placares e ranking por temporada (seções 7.3 e 7.4), comuns a todos os jogos.

Cada jogador tem um item por escopo (o jogo e ALL) em `SCORE#<guild>#<temporada>`. O GSI1
(`RANK#<guild>#<temporada>#<escopo>`) ordena pela chave de ranking, que já embute os desempates.
A pontuação é gravada com a condição "score igual ao lido", dentro da transação do palpite.
"""

from datetime import datetime
from typing import Any

from priestess.adapters.dynamodb.codec import des, infra, iso, ser
from priestess.adapters.dynamodb.table import GSI1PK, GSI1SK, PK, SK

ALL = "ALL"
GAME_SCOPES = ("ARKDLE", "GUESS_WHO", "MUSIQUIZ")
SCOPES = (*GAME_SCOPES, ALL)
_MAX_SCORE = 9_999_999_999


def score_pk(guild_id: str, season_id: str) -> str:
    return f"SCORE#{guild_id}#{season_id}"


def rank_pk(guild_id: str, season_id: str, scope: str) -> str:
    return f"RANK#{guild_id}#{season_id}#{scope}"


def ranking_key(score: int, reached_at: datetime, user_id: str) -> str:
    """Ordem crescente = maior pontuação, depois quem chegou primeiro, depois menor user_id."""
    return f"{_MAX_SCORE - score:010d}#{iso(reached_at)}#{user_id.zfill(20)}"


def read_scores(
    db: Any, table: str, guild_id: str, season_id: str, user_id: str, scopes: tuple[str, ...]
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for scope in scopes:
        with infra("read_score"):
            resp = db.get_item(
                TableName=table,
                Key=ser({PK: score_pk(guild_id, season_id), SK: f"{scope}#{user_id}"}),
                ConsistentRead=True,
            )
        if "Item" in resp:
            found[scope] = des(resp["Item"])
    return found


def score_update(
    table: str,
    guild_id: str,
    season_id: str,
    scope: str,
    user_id: str,
    display_name: str,
    now: datetime,
    current: dict[str, Any] | None,
    *,
    first: bool,
    points: int,
) -> dict[str, Any]:
    """Update de um placar para uma transação: partida nova (`first`) e/ou pontos."""
    key = ser({PK: score_pk(guild_id, season_id), SK: f"{scope}#{user_id}"})
    names = {"#rpk": GSI1PK, "#rsk": GSI1SK, "#m": "member", "#scope": "scope"}
    values: dict[str, Any] = {
        ":rank": rank_pk(guild_id, season_id, scope),
        ":name": display_name,
        ":member": True,
        ":uid": user_id,
        ":scope": scope,
    }
    sets = [
        "#rpk = :rank",
        "display_name = :name",
        "#m = :member",
        "user_id = :uid",
        "#scope = :scope",
    ]
    adds = []
    if first:
        adds.append("matches :one")
        values[":one"] = 1

    if points:
        old = current.get("score", 0) if current else 0
        new = old + points
        sets += ["score = :new", "reached_at = :now", "#rsk = :rkey", "rank_key = :rkey"]
        values |= {":new": new, ":now": iso(now), ":rkey": ranking_key(new, now, user_id)}
        adds.append("wins :one")
        values[":one"] = 1
        if current is None:
            condition: str | None = "attribute_not_exists(PK)"
        elif "score" not in current:
            condition = "attribute_not_exists(score)"
        else:
            condition = "score = :old"
            values[":old"] = old
    else:
        # Partida sem acerto: cria o placar com 0 pontos se ainda não existir.
        initial = ranking_key(0, now, user_id)
        sets += [
            "score = if_not_exists(score, :zero)",
            "reached_at = if_not_exists(reached_at, :now)",
            # rank_key guarda a chave atual mesmo quando o jogador sai do índice (7.3):
            # regravar GSI1SK a partir dela devolve o jogador ao ranking.
            "#rsk = if_not_exists(rank_key, :rkey)",
            "rank_key = if_not_exists(rank_key, :rkey)",
        ]
        values |= {":zero": 0, ":now": iso(now), ":rkey": initial}
        condition = None

    update = "SET " + ", ".join(sets)
    if adds:
        update += " ADD " + ", ".join(adds)
    spec: dict[str, Any] = {
        "TableName": table,
        "Key": key,
        "UpdateExpression": update,
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": ser(values),
    }
    if condition:
        spec["ConditionExpression"] = condition
    return {"Update": spec}
