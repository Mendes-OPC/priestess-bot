"""Casos de uso do Arkdle chamados pela interação do jogador (seção 6.1 da arquitetura)."""

from dataclasses import dataclass
from datetime import datetime

from priestess.domain.arkdle import (
    ArkdleSession,
    GuessOutcome,
    Hint,
    Participation,
    PlayerFinishedError,
    PlayerStatus,
    RoundNotOpenError,
    SessionStatus,
    submit_guess,
    unlocked_hints,
)
from priestess.domain.calendar import round_date
from priestess.domain.errors import ConflictError
from priestess.ports.arkdle_repository import ArkdleRepository
from priestess.ports.catalog import ArkdleCatalogProvider
from priestess.ports.clock import Clock

MAX_CONFLICT_RETRIES = 2


class NoRoundTodayError(RoundNotOpenError):
    """Não há rodada do Arkdle hoje nesta Guild."""


@dataclass(frozen=True)
class HintsView:
    hints: tuple[Hint, ...]
    status: PlayerStatus
    attempts: int
    max_attempts: int


class ArkdleService:
    def __init__(
        self, repo: ArkdleRepository, catalog: ArkdleCatalogProvider, clock: Clock
    ) -> None:
        self._repo = repo
        self._catalog = catalog
        self._clock = clock

    def submit_guess(
        self, guild_id: str, user_id: str, display_name: str, guess: str
    ) -> GuessOutcome:
        """Registra um palpite. Erros de regra saem como DomainError, prontos para o jogador.

        Se outra requisição do mesmo jogador gravar antes (ConflictError), relê o estado e
        decide de novo: um jogador que já terminou recebe PlayerFinishedError, e um que ainda
        joga tem o palpite reavaliado sobre o estado novo.
        """
        for _ in range(MAX_CONFLICT_RETRIES):
            now = self._clock.now()
            session = self._open_session(guild_id, now)
            before = self._repo.get_participation(guild_id, session.round_date, user_id)
            outcome = submit_guess(
                session, before or Participation(user_id), guess, self._catalog.get(), now
            )
            try:
                self._repo.save_guess(session, before, outcome, display_name, now)
                return outcome
            except ConflictError:
                current = self._repo.get_participation(guild_id, session.round_date, user_id)
                if current and current.status is not PlayerStatus.PLAYING:
                    raise PlayerFinishedError("Você já terminou a rodada de hoje.") from None
        raise ConflictError("Palpites simultâneos demais; tente de novo.")

    def hints(self, guild_id: str, user_id: str) -> HintsView:
        """Dicas desbloqueadas. Consultar não gasta tentativa."""
        session = self._open_session(guild_id, self._clock.now(), require_open=False)
        p = self._repo.get_participation(guild_id, session.round_date, user_id)
        p = p or Participation(user_id)
        return HintsView(unlocked_hints(session, p), p.status, p.attempts, session.max_attempts)

    def _open_session(
        self, guild_id: str, now: datetime, require_open: bool = True
    ) -> ArkdleSession:
        session = self._repo.get_session(guild_id, round_date(now))
        if session is None or session.status is SessionStatus.SCHEDULED:
            # Uma sessão SCHEDULED ainda não foi publicada no canal: para o jogador, não existe.
            raise NoRoundTodayError("Não há rodada do Arkdle hoje neste servidor.")
        if require_open and not session.is_open(now):
            raise RoundNotOpenError("A rodada do Arkdle de hoje já foi encerrada.")
        return session
