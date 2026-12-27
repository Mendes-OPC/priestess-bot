"""Repositório DynamoDB do Arkdle: itens e transações das seções 7.2 a 7.4."""

from datetime import date, datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.codec import cancellation_codes as _cancellation_codes
from priestess.adapters.dynamodb.codec import des as _des
from priestess.adapters.dynamodb.codec import infra as _infra
from priestess.adapters.dynamodb.codec import is_conditional_failure as _is_conditional_failure
from priestess.adapters.dynamodb.codec import iso, parse_iso, query_all
from priestess.adapters.dynamodb.codec import ser as _ser
from priestess.adapters.dynamodb.scores import (  # noqa: F401 (reexportados)
    ALL,
    rank_pk,
    ranking_key,
    read_scores,
    score_pk,
    score_update,
)
from priestess.adapters.dynamodb.table import PK, SK, history_keys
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
MAX_SCORE_RETRIES = 3


# --- Chaves ------------------------------------------------------------------------------------


def session_pk(guild_id: str, round_date: date) -> str:
    return f"SESSION#{guild_id}#{GAME}#{round_date.isoformat()}"


# --- Conversões --------------------------------------------------------------------------------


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

    def reveal_pending(self, guild_id: str, round_date: date) -> bool:
        with _infra("reveal_pending"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=_ser({PK: session_pk(guild_id, round_date), SK: "META"}),
                ProjectionExpression="#s, reveal_message_id",
                ExpressionAttributeNames={"#s": "status"},
                ConsistentRead=True,
            )
        item = _des(resp.get("Item", {}))
        return item.get("status") == SessionStatus.COMPLETED.value and not item.get(
            "reveal_message_id"
        )

    def mark_revealed(self, guild_id: str, round_date: date, message_id: str) -> None:
        with _infra("mark_revealed"):
            self._db.update_item(
                TableName=self._table,
                Key=_ser({PK: session_pk(guild_id, round_date), SK: "META"}),
                UpdateExpression="SET reveal_message_id = :m",
                ExpressionAttributeValues=_ser({":m": message_id}),
            )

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
        return read_scores(
            self._db, self._table, session.guild_id, session.season_id, user_id, (GAME, ALL)
        )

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
            **history_keys(session.guild_id, p.user_id, session.round_date, GAME),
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
        return score_update(
            self._table,
            session.guild_id,
            session.season_id,
            scope,
            p.user_id,
            display_name,
            now,
            current,
            first=first,
            points=points,
        )

    def _query(self, action: str, **kwargs: Any) -> list[dict[str, Any]]:
        return query_all(self._db, self._table, action, **kwargs)
