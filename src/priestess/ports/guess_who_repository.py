"""Porta de persistência do Guess Who (mesmo desenho de chaves do Arkdle, seção 7).

Contrato de erros:
- RoundNotOpenError: a rodada foi encerrada entre a leitura e a escrita.
- AlreadyGuessedError: o jogador já tinha uma participação (inclusive numa corrida de duas
  requisições simultâneas: só uma grava).
- ConflictError: outra escrita mudou o estado da sessão; o caso de uso relê e decide.
- InfrastructureError: o DynamoDB falhou. Nunca é convertido em "não encontrado".
"""

from datetime import date, datetime
from typing import Protocol

from priestess.domain.guess_who import GuessWhoParticipation, GuessWhoSession
from priestess.domain.selection import Selection


class GuessWhoRepository(Protocol):
    def get_session(self, guild_id: str, round_date: date) -> GuessWhoSession | None: ...

    def create_session(self, session: GuessWhoSession, selection: Selection, now: datetime) -> bool:
        """Grava a sessão (com o snapshot das imagens) e o uso do operador. False se já existia."""
        ...

    def save_transition(
        self,
        before: GuessWhoSession,
        after: GuessWhoSession,
        public_message_id: str | None = None,
        closed_by: str | None = None,
    ) -> None:
        """Muda o estado se ainda for o de `before` (senão ConflictError). `closed_by` registra
        quem encerrou manualmente (/guess-who encerrar)."""
        ...

    def record_start_failure(self, guild_id: str, round_date: date, error: str) -> int:
        """Conta mais uma falha de publicação da abertura e devolve o total."""
        ...

    def last_used(self, guild_id: str) -> dict[str, datetime]: ...

    def get_participation(
        self, guild_id: str, round_date: date, user_id: str
    ) -> GuessWhoParticipation | None: ...

    def list_participations(
        self, guild_id: str, round_date: date
    ) -> list[GuessWhoParticipation]: ...

    def save_guess(
        self,
        session: GuessWhoSession,
        participation: GuessWhoParticipation,
        display_name: str,
        now: datetime,
    ) -> None:
        """Participação única + placares (GUESS_WHO e ALL) numa transação."""
        ...

    def reveal_pending(self, guild_id: str, round_date: date) -> bool:
        """Falta o anúncio final: revelação (COMPLETED) ou aviso de cancelamento de uma rodada
        que chegou a ser publicada (CANCELLED com public_message_id)."""
        ...

    def mark_revealed(self, guild_id: str, round_date: date, message_id: str) -> None: ...
