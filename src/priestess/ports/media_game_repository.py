"""Porta de persistência dos jogos de mídia (mesmo desenho de chaves do Arkdle, seção 7).

Uma instância por jogo: as chaves levam o nome do jogo (GUESS_WHO, MUSIQUIZ).

Contrato de erros:
- RoundNotOpenError: a rodada foi encerrada entre a leitura e a escrita.
- AlreadyGuessedError: o jogador já tinha uma participação (inclusive numa corrida de duas
  requisições simultâneas: só uma grava).
- ConflictError: outra escrita mudou o estado da sessão; o caso de uso relê e decide.
- InfrastructureError: o DynamoDB falhou. Nunca é convertido em "não encontrado".
"""

from datetime import date, datetime
from typing import Protocol

from priestess.domain.media_game import MediaParticipation, MediaSession
from priestess.domain.selection import Selection


class MediaGameRepository(Protocol):
    def get_session(self, guild_id: str, round_date: date) -> MediaSession | None: ...

    def create_session(self, session: MediaSession, selection: Selection, now: datetime) -> bool:
        """Grava a sessão (com o snapshot da mídia) e o uso do item. False se já existia."""
        ...

    def save_transition(
        self,
        before: MediaSession,
        after: MediaSession,
        public_message_id: str | None = None,
        closed_by: str | None = None,
    ) -> None:
        """Muda o estado se ainda for o de `before` (senão ConflictError). `closed_by` registra
        quem encerrou manualmente (/<jogo> encerrar)."""
        ...

    def record_start_failure(self, guild_id: str, round_date: date, error: str) -> int:
        """Conta mais uma falha de publicação da abertura e devolve o total."""
        ...

    def last_used(self, guild_id: str) -> dict[str, datetime]: ...

    def get_participation(
        self, guild_id: str, round_date: date, user_id: str
    ) -> MediaParticipation | None: ...

    def list_participations(self, guild_id: str, round_date: date) -> list[MediaParticipation]: ...

    def save_guess(
        self,
        session: MediaSession,
        participation: MediaParticipation,
        display_name: str,
        now: datetime,
    ) -> None:
        """Participação única + placares (do jogo e ALL) numa transação."""
        ...

    def reveal_pending(self, guild_id: str, round_date: date) -> bool:
        """Falta o anúncio final: revelação (COMPLETED) ou aviso de cancelamento de uma rodada
        que chegou a ser publicada (CANCELLED com public_message_id)."""
        ...

    def mark_revealed(self, guild_id: str, round_date: date, message_id: str) -> None: ...
