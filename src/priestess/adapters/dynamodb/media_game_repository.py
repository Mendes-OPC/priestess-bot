"""Repositório DynamoDB dos jogos de mídia: mesmas chaves e transações do Arkdle (7.2 a 7.4).

Uma instância por jogo (`game` = GUESS_WHO, MUSIQUIZ): sessões, usos e placares levam o nome do
jogo na chave, então os jogos não compartilham sessão nem histórico de sorteio.

A diferença está na participação: uma tentativa só, gravada com `attribute_not_exists`. Duas
requisições simultâneas do mesmo jogador disputam a mesma chave e só uma vence; a outra vira
AlreadyGuessedError. Por isso a partida (e os pontos) contam uma vez.
"""

from datetime import date, datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.dynamodb.codec import (
    cancellation_codes,
    des,
    infra,
    is_conditional_failure,
    iso,
    parse_iso,
    query_all,
    ser,
)
from priestess.adapters.dynamodb.scores import ALL, read_scores, score_update
from priestess.adapters.dynamodb.table import PK, SK, history_keys
from priestess.domain.arkdle import RoundNotOpenError
from priestess.domain.errors import ConflictError, InfrastructureError
from priestess.domain.media_game import (
    AlreadyGuessedError,
    AnswerSnapshot,
    MediaParticipation,
    MediaRef,
    MediaSession,
    RoundMedia,
    SessionStatus,
)
from priestess.domain.selection import Selection

MAX_SCORE_RETRIES = 3


def session_pk(guild_id: str, round_date: date, game: str) -> str:
    return f"SESSION#{guild_id}#{game}#{round_date.isoformat()}"


# --- Conversões --------------------------------------------------------------------------------


def _media_to_item(ref: MediaRef) -> dict[str, Any]:
    return {"key": ref.key, "sha256": ref.sha256, "version_id": ref.version_id}


def _media_from_item(data: dict[str, Any]) -> MediaRef:
    return MediaRef(data["key"], data["sha256"], data.get("version_id"))


def _round_media_from_item(item: dict[str, Any]) -> RoundMedia:
    if "media" in item:
        media = item["media"]
        revealed = media.get("revealed")
        return RoundMedia(
            _media_from_item(media["published"]), _media_from_item(revealed) if revealed else None
        )
    # Sessões do Guess Who gravadas antes da generalização (até 25/12/2026).
    image = item["image"]
    return RoundMedia(_media_from_item(image["obscured"]), _media_from_item(image["original"]))


def _session_from_item(item: dict[str, Any]) -> MediaSession:
    answer = item["answer"]
    details = tuple((k, v) for k, v in (answer.get("details") or {}).items())
    return MediaSession(
        guild_id=item["guild_id"],
        round_date=date.fromisoformat(item["round_date"]),
        answer=AnswerSnapshot(
            answer["id"], answer["name"], tuple(answer.get("aliases", [])), details
        ),
        media=_round_media_from_item(item),
        closes_at=parse_iso(item["closes_at"]),
        season_id=item["season_id"],
        status=SessionStatus(item["status"]),
    )


def _participation_from_item(item: dict[str, Any]) -> MediaParticipation:
    return MediaParticipation(
        user_id=item["user_id"],
        guess_id=item["guess_id"],
        correct=bool(item["correct"]),
        points=item.get("points", 0),
        display_name=item.get("display_name", ""),
    )


# --- Repositório -------------------------------------------------------------------------------


class DynamoMediaGameRepository:
    def __init__(self, client: Any, table_name: str, game: str, title: str) -> None:
        self._db = client
        self._table = table_name
        self._game = game
        self._title = title
        """Nome do jogo nas mensagens de erro ("Guess Who")."""

    def _pk(self, guild_id: str, round_date: date) -> str:
        return session_pk(guild_id, round_date, self._game)

    def _meta_key(self, guild_id: str, round_date: date) -> dict[str, Any]:
        return ser({PK: self._pk(guild_id, round_date), SK: "META"})

    # Sessão ------------------------------------------------------------------------------------

    def get_session(self, guild_id: str, round_date: date) -> MediaSession | None:
        with infra(f"{self._game.lower()}.get_session"):
            resp = self._db.get_item(
                TableName=self._table, Key=self._meta_key(guild_id, round_date), ConsistentRead=True
            )
        item = resp.get("Item")
        return _session_from_item(des(item)) if item else None

    def create_session(self, session: MediaSession, selection: Selection, now: datetime) -> bool:
        pk = self._pk(session.guild_id, session.round_date)
        revealed = session.media.revealed
        meta = {
            PK: pk,
            SK: "META",
            "game": self._game,
            "guild_id": session.guild_id,
            "round_date": session.round_date.isoformat(),
            "season_id": session.season_id,
            "status": session.status.value,
            "closes_at": iso(session.closes_at),
            "answer": {
                "id": session.answer.id,
                "name": session.answer.name,
                "aliases": list(session.answer.aliases),
                "details": dict(session.answer.details),
            },
            "media": {
                "published": _media_to_item(session.media.published),
                "revealed": _media_to_item(revealed) if revealed else None,
            },
            "start_failures": 0,
            "selection_reason": selection.reason.value,
            "selection_last_used_at": iso(selection.last_used_at)
            if selection.last_used_at
            else None,
            "created_at": iso(now),
        }
        pick = {
            PK: f"GUILD#{session.guild_id}",
            SK: f"PICK#{self._game}#{session.answer.id}",
            "item_id": session.answer.id,
            "media_key": session.media.published.key,
            "last_used_at": iso(now),
            "session": pk,
        }
        try:
            self._db.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table,
                            "Item": ser(meta),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {"Put": {"TableName": self._table, "Item": ser(pick)}},
                ]
            )
        except ClientError as exc:
            codes = cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                return False  # a sessão do dia já existe: idempotente
            raise InfrastructureError(f"DynamoDB falhou em create_session: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em create_session: {exc}") from exc
        return True

    def save_transition(
        self,
        before: MediaSession,
        after: MediaSession,
        public_message_id: str | None = None,
        closed_by: str | None = None,
    ) -> None:
        values: dict[str, Any] = {":from": before.status.value, ":to": after.status.value}
        update = "SET #s = :to"
        if public_message_id is not None:
            update += ", public_message_id = :msg"
            values[":msg"] = public_message_id
        if closed_by is not None:
            update += ", closed_by = :by"
            values[":by"] = closed_by
        try:
            self._db.update_item(
                TableName=self._table,
                Key=self._meta_key(before.guild_id, before.round_date),
                UpdateExpression=update,
                ConditionExpression="#s = :from",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=ser(values),
            )
        except ClientError as exc:
            if is_conditional_failure(exc):
                raise ConflictError("A sessão mudou de estado desde a leitura.") from exc
            raise InfrastructureError(f"DynamoDB falhou em save_transition: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"DynamoDB falhou em save_transition: {exc}") from exc

    def record_start_failure(self, guild_id: str, round_date: date, error: str) -> int:
        with infra(f"{self._game.lower()}.record_start_failure"):
            resp = self._db.update_item(
                TableName=self._table,
                Key=self._meta_key(guild_id, round_date),
                UpdateExpression="ADD start_failures :one SET last_start_error = :err",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues=ser({":one": 1, ":err": error[:500]}),
                ReturnValues="UPDATED_NEW",
            )
        return int(des(resp["Attributes"])["start_failures"])

    def last_used(self, guild_id: str) -> dict[str, datetime]:
        items = query_all(
            self._db,
            self._table,
            f"{self._game.lower()}.last_used",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=ser(
                {":pk": f"GUILD#{guild_id}", ":prefix": f"PICK#{self._game}#"}
            ),
        )
        return {i["item_id"]: parse_iso(i["last_used_at"]) for i in items}

    def reveal_pending(self, guild_id: str, round_date: date) -> bool:
        with infra(f"{self._game.lower()}.reveal_pending"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=self._meta_key(guild_id, round_date),
                ProjectionExpression="#s, reveal_message_id, public_message_id",
                ExpressionAttributeNames={"#s": "status"},
                ConsistentRead=True,
            )
        item = des(resp.get("Item", {}))
        if item.get("reveal_message_id"):
            return False
        status = item.get("status")
        published_and_cancelled = status == SessionStatus.CANCELLED.value and bool(
            item.get("public_message_id")
        )
        return status == SessionStatus.COMPLETED.value or published_and_cancelled

    def mark_revealed(self, guild_id: str, round_date: date, message_id: str) -> None:
        with infra(f"{self._game.lower()}.mark_revealed"):
            self._db.update_item(
                TableName=self._table,
                Key=self._meta_key(guild_id, round_date),
                UpdateExpression="SET reveal_message_id = :m",
                ExpressionAttributeValues=ser({":m": message_id}),
            )

    # Participação ------------------------------------------------------------------------------

    def get_participation(
        self, guild_id: str, round_date: date, user_id: str
    ) -> MediaParticipation | None:
        with infra(f"{self._game.lower()}.get_participation"):
            resp = self._db.get_item(
                TableName=self._table,
                Key=ser({PK: self._pk(guild_id, round_date), SK: f"PLAYER#{user_id}"}),
                ConsistentRead=True,
            )
        item = resp.get("Item")
        return _participation_from_item(des(item)) if item else None

    def list_participations(self, guild_id: str, round_date: date) -> list[MediaParticipation]:
        items = query_all(
            self._db,
            self._table,
            f"{self._game.lower()}.list_participations",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=ser(
                {":pk": self._pk(guild_id, round_date), ":prefix": "PLAYER#"}
            ),
            ConsistentRead=True,
        )
        return [_participation_from_item(i) for i in items]

    def save_guess(
        self,
        session: MediaSession,
        participation: MediaParticipation,
        display_name: str,
        now: datetime,
    ) -> None:
        """META ativa e no prazo + participação inédita + placares, numa transação.

        Os placares são lidos antes e gravados com a condição "score igual ao lido"; se outra
        pontuação do mesmo jogador (de outro jogo) chegar no meio, relê e tenta de novo.
        """
        p = participation
        for _ in range(MAX_SCORE_RETRIES):
            scores = read_scores(
                self._db,
                self._table,
                session.guild_id,
                session.season_id,
                p.user_id,
                (self._game, ALL),
            )
            items = [
                self._meta_check(session, now),
                self._player_put(session, p, display_name, now),
                *(
                    score_update(
                        self._table,
                        session.guild_id,
                        session.season_id,
                        scope,
                        p.user_id,
                        display_name,
                        now,
                        scores.get(scope),
                        first=True,
                        points=p.points,
                    )
                    for scope in (self._game, ALL)
                ),
            ]
            try:
                self._db.transact_write_items(TransactItems=items)
                return
            except ClientError as exc:
                codes = cancellation_codes(exc)
                if not codes:
                    raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
                if codes[0] == "ConditionalCheckFailed":
                    raise RoundNotOpenError(f"A rodada do {self._title} não está aberta.") from exc
                if codes[1] == "ConditionalCheckFailed":
                    raise AlreadyGuessedError("Você já usou sua tentativa de hoje.") from exc
                if "ConditionalCheckFailed" in codes[2:]:
                    continue  # placar mudou: relê e tenta de novo
                raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
            except BotoCoreError as exc:
                raise InfrastructureError(f"DynamoDB falhou em save_guess: {exc}") from exc
        raise ConflictError("O placar mudou repetidamente durante a gravação.")

    def _meta_check(self, session: MediaSession, now: datetime) -> dict[str, Any]:
        return {
            "ConditionCheck": {
                "TableName": self._table,
                "Key": self._meta_key(session.guild_id, session.round_date),
                "ConditionExpression": "#s = :active AND closes_at > :now",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": ser(
                    {":active": SessionStatus.ACTIVE.value, ":now": iso(now)}
                ),
            }
        }

    def _player_put(
        self, session: MediaSession, p: MediaParticipation, display_name: str, now: datetime
    ) -> dict[str, Any]:
        item = {
            PK: self._pk(session.guild_id, session.round_date),
            SK: f"PLAYER#{p.user_id}",
            "user_id": p.user_id,
            "guess_id": p.guess_id,
            "correct": p.correct,
            "points": p.points,
            "display_name": display_name,
            "season_id": session.season_id,
            **history_keys(session.guild_id, p.user_id, session.round_date, self._game),
            "guessed_at": iso(now),
        }
        return {
            "Put": {
                "TableName": self._table,
                "Item": ser(item),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }
