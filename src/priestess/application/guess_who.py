"""Caso de uso do palpite do Guess Who, chamado pela interação do jogador.

Sem anúncio público: a resposta é só para o jogador (seção 6 do Mestre). A tentativa única é
garantida pela gravação condicional no repositório; aqui só se lê o estado para dar a mensagem
certa antes de gastar uma escrita.
"""

from datetime import datetime

from priestess.domain.arkdle import RoundNotOpenError
from priestess.domain.calendar import round_date
from priestess.domain.errors import ConflictError, DomainError
from priestess.domain.guess_who import (
    GuessWhoParticipation,
    GuessWhoSession,
    SessionStatus,
    submit_guess,
)
from priestess.ports.catalog import GuessWhoCatalogProvider
from priestess.ports.clock import Clock
from priestess.ports.guess_who_repository import GuessWhoRepository


class NoGuessWhoTodayError(RoundNotOpenError):
    """Não há rodada do Guess Who hoje nesta Guild."""


class AlreadyClosedError(DomainError):
    """A rodada de hoje já foi encerrada (às 22h ou por outro moderador)."""


class GuessWhoService:
    def __init__(
        self, repo: GuessWhoRepository, catalog: GuessWhoCatalogProvider, clock: Clock
    ) -> None:
        self._repo = repo
        self._catalog = catalog
        self._clock = clock

    def submit_guess(
        self, guild_id: str, user_id: str, display_name: str, guess: str
    ) -> GuessWhoParticipation:
        now = self._clock.now()
        session = self._open_session(guild_id, now)
        before = self._repo.get_participation(guild_id, session.round_date, user_id)
        participation = submit_guess(session, user_id, before, guess, self._catalog.get(), now)
        self._repo.save_guess(session, participation, display_name, now)
        return participation

    def close(self, guild_id: str, user_id: str, reveal: bool) -> GuessWhoSession:
        """Encerramento manual: revela (COMPLETED) ou cancela sem revelar (CANCELLED).

        A mudança de estado é condicional e registra o autor: dois moderadores ao mesmo tempo
        resultam num só encerramento, e o segundo recebe AlreadyClosedError. O anúncio no canal
        é publicado pela Lambda agendada (a HTTP não tem o token do bot).
        """
        now = self._clock.now()
        session = self._repo.get_session(guild_id, round_date(now))
        if session is None or session.status in (
            SessionStatus.SCHEDULED,
            SessionStatus.FAILED_TO_START,
        ):
            raise NoGuessWhoTodayError("Não há rodada do Guess Who hoje neste servidor.")
        if session.status is not SessionStatus.ACTIVE:
            raise AlreadyClosedError("A rodada do Guess Who de hoje já foi encerrada.")
        after = session.complete() if reveal else session.cancel()
        try:
            self._repo.save_transition(session, after, closed_by=user_id)
        except ConflictError:
            raise AlreadyClosedError("A rodada do Guess Who de hoje já foi encerrada.") from None
        return after

    def _open_session(self, guild_id: str, now: datetime) -> GuessWhoSession:
        session = self._repo.get_session(guild_id, round_date(now))
        if session is None or session.status in (
            SessionStatus.SCHEDULED,
            SessionStatus.FAILED_TO_START,
        ):
            # Sem imagem publicada no canal: para o jogador, não há rodada.
            raise NoGuessWhoTodayError("Não há rodada do Guess Who hoje neste servidor.")
        if not session.is_open(now):
            raise RoundNotOpenError("A rodada do Guess Who de hoje já foi encerrada.")
        return session
