"""Porta de persistência do Arkdle (seção 7 do documento de arquitetura).

Os casos de uso dependem desta interface; a implementação DynamoDB fica em adapters/dynamodb.

Contrato de erros:
- RoundNotOpenError (domínio): a rodada foi encerrada entre a leitura e a escrita.
- ConflictError: outra escrita mudou o estado; o caso de uso relê e decide.
- InfrastructureError: o DynamoDB falhou. Nunca é convertido em "não encontrado".
"""

from datetime import date, datetime
from typing import Protocol

from priestess.domain.arkdle import ArkdleSession, GuessOutcome, Participation
from priestess.domain.selection import Selection


class ArkdleRepository(Protocol):
    def get_session(self, guild_id: str, round_date: date) -> ArkdleSession | None:
        """Sessão do dia, com leitura fortemente consistente."""
        ...

    def create_session(self, session: ArkdleSession, selection: Selection, now: datetime) -> bool:
        """Grava a sessão e o uso do operador sorteado. False se a sessão do dia já existia."""
        ...

    def save_transition(
        self,
        before: ArkdleSession,
        after: ArkdleSession,
        public_message_id: str | None = None,
    ) -> None:
        """Grava a mudança de estado, condicionada ao estado lido. ConflictError se mudou."""
        ...

    def last_used(self, guild_id: str) -> dict[str, datetime]:
        """Último uso de cada operador nesta Guild, para a regra de não repetição."""
        ...

    def get_participation(
        self, guild_id: str, round_date: date, user_id: str
    ) -> Participation | None: ...

    def list_participations(self, guild_id: str, round_date: date) -> list[Participation]: ...

    def save_guess(
        self,
        session: ArkdleSession,
        before: Participation | None,
        outcome: GuessOutcome,
        display_name: str,
        now: datetime,
    ) -> None:
        """Grava o palpite e, quando houver, a pontuação, em uma única transação (seção 7.4)."""
        ...

    def reveal_pending(self, guild_id: str, round_date: date) -> bool:
        """A sessão está encerrada e a revelação ainda não foi publicada?"""
        ...

    def mark_revealed(self, guild_id: str, round_date: date, message_id: str) -> None: ...
