"""Repositório DynamoDB do Arkdle: itens e transações das seções 7.2 a 7.4."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.table import GSI1PK, GSI1SK, PK, SK
from priestess.domain.arkdle import (
    ArkdleSession,
    GuessOutcome,
    GuessResult,
    Operator,
    Participation,
    PlayerStatus,
    RoundNotOpenError,
    SessionStatus,
)
from priestess.domain.errors import ConflictError, InfrastructureError
from priestess.domain.selection import Selection

GAME = "ARKDLE"
ALL = "ALL"
MAX_SCORE_RETRIES = 3
_MAX_SCORE = 9_999_999_999

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


# --- Chaves ------------------------------------------------------------------------------------


def session_pk(guild_id: str, round_date: date) -> str:
    return f"SESSION#{guild_id}#{GAME}#{round_date.isoformat()}"


def score_pk(guild_id: str, season_id: str) -> str:
    return f"SCORE#{guild_id}#{season_id}"


def rank_pk(guild_id: str, season_id: str, scope: str) -> str:
    return f"RANK#{guild_id}#{season_id}#{scope}"


def iso(moment: datetime) -> str:
    """UTC com largura fixa, para que a ordem de texto seja a ordem do tempo."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def ranking_key(score: int, reached_at: datetime, user_id: str) -> str:
    """Ordem crescente = maior pontuação, depois quem chegou primeiro, depois menor user_id."""
    return f"{_MAX_SCORE - score:010d}#{iso(reached_at)}#{user_id.zfill(20)}"


# --- Conversões --------------------------------------------------------------------------------


def _ser(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _serializer.serialize(v) for k, v in item.items() if v is not None}


def _des(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _plain(_deserializer.deserialize(v)) for k, v in item.items()}


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _operator_to_item(op: Operator) -> dict[str, Any]:
    return {
        "id": op.id,
        "name": op.name,
        "aliases": list(op.aliases),
        "attributes": dict(op.attributes),
    }


def _operator_from_item(data: dict[str, Any]) -> Operator:
    return Operator(
        id=data["id"],
        name=data["name"],
        aliases=tuple(data.get("aliases", [])),
        attributes=data["attributes"],
    )


def _session_from_item(item: dict[str, Any]) -> ArkdleSession:
    return ArkdleSession(
        guild_id=item["guild_id"],
        round_date=date.fromisoformat(item["round_date"]),
        answer=_operator_from_item(item["answer"]),
        closes_at=parse_iso(item["closes_at"]),
        season_id=item["season_id"],
        status=SessionStatus(item["status"]),
    )


def _participation_from_item(item: dict[str, Any]) -> Participation:
    return Participation(
        user_id=item["user_id"],
        status=PlayerStatus(item["status"]),
        guesses=tuple(item.get("guesses", [])),
        points=item.get("points", 0),
    )


@contextmanager
def _infra(action: str) -> Iterator[None]:
    """Falha do DynamoDB vira InfrastructureError, nunca "não encontrado"."""
    try:
        yield
    except (ClientError, BotoCoreError) as exc:
        raise InfrastructureError(f"DynamoDB falhou em {action}: {exc}") from exc


def _cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons", [])
    return [r.get("Code", "None") for r in reasons]


def _is_conditional_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


# --- Repositório -------------------------------------------------------------------------------


class DynamoArkdleRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    # Sessão ------------------------------------------------------------------------------------

    def get_session(self, guild_id: str, round_date: date) -> ArkdleSession | None:
        with _infra("get_session"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=_ser({PK: session_pk(guild_id, round_date), SK: "META"}),
                ConsistentRead=True,
            )
        item = resp.get("Item")
        return _session_from_item(_des(item)) if item else None

    def create_session(self, session: ArkdleSession, selection: Selection, now: datetime) -> bool:
        pk = session_pk(session.guild_id, session.round_date)
        meta = {
            PK: pk,
            SK: "META",
            "game": GAME,
            "guild_id": session.guild_id,
            "round_date": session.round_date.isoformat(),
            "season_id": session.season_id,
            "status": session.status.value,
            "closes_at": iso(session.closes_at),
            "answer": _operator_to_item(session.answer),
            "selection_reason": selection.reason.value,
            "selection_last_used_at": iso(selection.last_used_at)
            if selection.last_used_at
            else None,
            "created_at": iso(now),
        }
        pick = {
            PK: f"GUILD#{session.guild_id}",
            SK: f"PICK#{GAME}#{session.answer.id}",
            "item_id": session.answer.id,
            "last_used_at": iso(now),
            "session": pk,
        }
        try:
            self._db.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table,
                            "Item": _ser(meta),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {"Put": {"TableName": self._table, "Item": _ser(pick)}},
                ]
            )
        except ClientError as exc:
            codes = _cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                return False  # a sessão do dia já existe: idempotente
            raise InfrastructureError(f"DynamoDB falhou em create_session: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em create_session: {exc}") from exc
        return True

    def save_transition(
        self,
        before: ArkdleSession,
        after: ArkdleSession,
        public_message_id: str | None = None,
    ) -> None:
        names = {"#s": "status"}
        values: dict[str, Any] = {":from": before.status.value, ":to": after.status.value}
        update = "SET #s = :to"
        if public_message_id is not None:
            update += ", public_message_id = :msg"
            values[":msg"] = public_message_id
        try:
            self._db.update_item(
                TableName=self._table,
                Key=_ser({PK: session_pk(before.guild_id, before.round_date), SK: "META"}),
                UpdateExpression=update,
                ConditionExpression="#s = :from",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=_ser(values),
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                raise ConflictError("A sessão mudou de estado desde a leitura.") from exc
            raise InfrastructureError(f"DynamoDB falhou em save_transition: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em save_transition: {exc}") from exc

    def last_used(self, guild_id: str) -> dict[str, datetime]:
        items = self._query(
            "last_used",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=_ser(
                {":pk": f"GUILD#{guild_id}", ":prefix": f"PICK#{GAME}#"}
            ),
        )
        return {i["item_id"]: parse_iso(i["last_used_at"]) for i in items}

    # Participação ------------------------------------------------------------------------------

    def get_participation(
        self, guild_id: str, round_date: date, user_id: str
    ) -> Participation | None:
        with _infra("get_participation"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=_ser({PK: session_pk(guild_id, round_date), SK: f"PLAYER#{user_id}"}),
                ConsistentRead=True,
            )
        item = resp.get("Item")
        return _participation_from_item(_des(item)) if item else None

    def list_participations(self, guild_id: str, round_date: date) -> list[Participation]:
        items = self._query(
            "list_participations",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=_ser(
                {":pk": session_pk(guild_id, round_date), ":prefix": "PLAYER#"}
            ),
            ConsistentRead=True,
        )
        return [_participation_from_item(i) for i in items]

    def save_guess(
        self,
        session: ArkdleSession,
        before: Participation | None,
        outcome: GuessOutcome,
        display_name: str,
        now: datetime,
    ) -> None:
        """Transação da seção 7.4: META ativa + participação + placares (jogo e ALL).

        Os placares só entram no primeiro palpite (partidas + 1) ou no acerto. No acerto, a nova
        chave de ranking depende da pontuação anterior, então os placares são lidos antes e
        gravados com a condição "score igual ao lido". Se outra pontuação do mesmo jogador chegar
        antes, a transação é refeita a partir de uma nova leitura, até MAX_SCORE_RETRIES vezes.
        """
        for _ in range(MAX_SCORE_RETRIES):
            scores = self._read_scores(session, outcome.participation.user_id)
            items = self._guess_items(session, before, outcome, display_name, now, scores)
            try:
                self._db.transact_write_items(TransactItems=items)
                return
            except ClientError as exc:
                codes = _cancellation_codes(exc)
                if not codes:
                    raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
                if codes[0] == "ConditionalCheckFailed":
                    raise RoundNotOpenError("A rodada do Arkdle não está aberta.") from exc
                if codes[1] == "ConditionalCheckFailed":
                    raise ConflictError("A participação mudou desde a leitura.") from exc
                if "ConditionalCheckFailed" in codes[2:]:
                    continue  # placar mudou: relê e tenta de novo
                raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
            except BotoCoreError as exc:
                raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
        raise ConflictError("O placar mudou repetidamente durante a gravação.")

    # Internos ----------------------------------------------------------------------------------

    def _read_scores(self, session: ArkdleSession, user_id: str) -> dict[str, dict[str, Any]]:
        pk = score_pk(session.guild_id, session.season_id)
        found: dict[str, dict[str, Any]] = {}
        for scope in (GAME, ALL):
            with _infra("read_score"):
                resp = self._db.get_item(
                    TableName=self._table,
                    Key=_ser({PK: pk, SK: f"{scope}#{user_id}"}),
                    ConsistentRead=True,
                )
            if "Item" in resp:
                found[scope] = _des(resp["Item"])
        return found

    def _guess_items(
        self,
        session: ArkdleSession,
        before: Participation | None,
        outcome: GuessOutcome,
        display_name: str,
        now: datetime,
        scores: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        p = outcome.participation
        session_key = session_pk(session.guild_id, session.round_date)
        first = before is None
        correct = outcome.result is GuessResult.CORRECT

        meta_check = {
            "ConditionCheck": {
                "TableName": self._table,
                "Key": _ser({PK: session_key, SK: "META"}),
                "ConditionExpression": "#s = :active AND closes_at > :now",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": _ser(
                    {":active": SessionStatus.ACTIVE.value, ":now": iso(now)}
                ),
            }
        }

        player_item = {
            PK: session_key,
            SK: f"PLAYER#{p.user_id}",
            "user_id": p.user_id,
            "status": p.status.value,
            "guesses": list(p.guesses),
            "attempts": p.attempts,
            "points": p.points,
            "season_id": session.season_id,
            "updated_at": iso(now),
            "finished_at": iso(now) if p.status is not PlayerStatus.PLAYING else None,
        }
        if first:
            player_put: dict[str, Any] = {
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        else:
            player_put = {
                "ConditionExpression": "#s = :playing AND attempts = :seen",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": _ser(
                    {":playing": PlayerStatus.PLAYING.value, ":seen": before.attempts}
                ),
            }
        items: list[dict[str, Any]] = [
            meta_check,
            {"Put": {"TableName": self._table, "Item": _ser(player_item), **player_put}},
        ]

        if first or correct:
            for scope in (GAME, ALL):
                items.append(
                    self._score_update(
                        session,
                        scope,
                        p,
                        display_name,
                        now,
                        scores.get(scope),
                        first=first,
                        points=outcome.points if correct else 0,
                    )
                )
        return items

    def _score_update(
        self,
        session: ArkdleSession,
        scope: str,
        p: Participation,
        display_name: str,
        now: datetime,
        current: dict[str, Any] | None,
        *,
        first: bool,
        points: int,
    ) -> dict[str, Any]:
        key = _ser({PK: score_pk(session.guild_id, session.season_id), SK: f"{scope}#{p.user_id}"})
        names = {"#rpk": GSI1PK, "#rsk": GSI1SK}
        values: dict[str, Any] = {
            ":rank": rank_pk(session.guild_id, session.season_id, scope),
            ":name": display_name,
            ":member": True,
            ":uid": p.user_id,
            ":scope": scope,
        }
        sets = [
            "#rpk = :rank",
            "display_name = :name",
            "#m = :member",
            "user_id = :uid",
            "#scope = :scope",
        ]
        names["#m"] = "member"
        names["#scope"] = "scope"
        adds = []
        if first:
            adds.append("matches :one")
            values[":one"] = 1

        if points:
            old = current["score"] if current else 0
            new = old + points
            sets += ["score = :new", "reached_at = :now", "#rsk = :rkey"]
            values |= {":new": new, ":now": iso(now), ":rkey": ranking_key(new, now, p.user_id)}
            adds.append("wins :one")
            values[":one"] = 1
            if current is None:
                condition = "attribute_not_exists(PK)"
            else:
                condition = "score = :old"
                values[":old"] = old
        else:
            # Primeiro palpite sem acerto: cria o placar com 0 pontos se ainda não existir.
            initial = ranking_key(0, now, p.user_id)
            sets += [
                "score = if_not_exists(score, :zero)",
                "reached_at = if_not_exists(reached_at, :now)",
                "#rsk = if_not_exists(#rsk, :rkey)",
            ]
            values |= {":zero": 0, ":now": iso(now), ":rkey": initial}
            condition = None

        update = "SET " + ", ".join(sets)
        if adds:
            update += " ADD " + ", ".join(adds)
        spec: dict[str, Any] = {
            "TableName": self._table,
            "Key": key,
            "UpdateExpression": update,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": _ser(values),
        }
        if condition:
            spec["ConditionExpression"] = condition
        return {"Update": spec}

    def _query(self, action: str, **kwargs: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        start: dict[str, Any] | None = None
        while True:
            params = {"TableName": self._table, **kwargs}
            if start:
                params["ExclusiveStartKey"] = start
            with _infra(action):
                resp = self._db.query(**params)
            items.extend(_des(i) for i in resp.get("Items", []))
            start = resp.get("LastEvaluatedKey")
            if not start:
                return items
