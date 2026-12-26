"""Jogos de mídia com resposta única (Guess Who, Musiquiz): especificação e caso de uso do jogador.

`MediaGameSpec` reúne o que muda de um jogo para outro; a rodada (`media_round.py`), o palpite e
o encerramento manual (aqui) são os mesmos para todos.

Palpite sem anúncio público: a resposta é só para o jogador. A tentativa única é garantida pela
gravação condicional no repositório; aqui só se lê o estado para dar a mensagem certa antes de
gastar uma escrita.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from priestess.domain.arkdle import RoundNotOpenError
from priestess.domain.calendar import round_date
from priestess.domain.errors import ConflictError, DomainError
from priestess.domain.media_game import (
    AnswerSnapshot,
    MediaParticipation,
    MediaRules,
    MediaSession,
    RoundMedia,
    SessionStatus,
    submit_guess,
)
from priestess.ports.clock import Clock
from priestess.ports.media_game_repository import MediaGameRepository


class MediaCatalog(Protocol):
    """O que o ciclo precisa de um catálogo de jogo de mídia (itens de tipo próprio do jogo)."""

    def eligible_ids(self) -> list[str]: ...

    def get(self, item_id: str) -> Any: ...

    def resolve(self, guess: str) -> Any | None: ...


class MediaCatalogProvider(Protocol):
    def get(self) -> MediaCatalog: ...


@dataclass(frozen=True)
class MediaGameSpec:
    """O que muda de um jogo de mídia para outro."""

    name: str
    """Identificador no ciclo diário, no trabalho assíncrono e no canal ("guess_who")."""
    rules: MediaRules
    snapshot: Callable[[Any], AnswerSnapshot]
    """Item do catálogo -> resposta congelada na sessão."""
    media_options: Callable[[Any], tuple[RoundMedia, ...]]
    """Item do catálogo -> mídias sorteáveis para a rodada."""
    attachment_stem: str
    """Nome do anexo no Discord, sem a extensão (que vem do arquivo): nunca o da resposta."""

    @property
    def channel(self) -> str:
        return self.name


class NoRoundTodayError(RoundNotOpenError):
    """Não há rodada deste jogo hoje nesta Guild."""


class AlreadyClosedError(DomainError):
    """A rodada de hoje já foi encerrada (às 22h ou por outro moderador)."""


class MediaGameService:
    def __init__(
        self,
        spec: MediaGameSpec,
        repo: MediaGameRepository,
        catalog: MediaCatalogProvider,
        clock: Clock,
    ) -> None:
        self._spec = spec
        self._repo = repo
        self._catalog = catalog
        self._clock = clock

    @property
    def title(self) -> str:
        return self._spec.rules.title

    def submit_guess(
        self, guild_id: str, user_id: str, display_name: str, guess: str
    ) -> MediaParticipation:
        now = self._clock.now()
        session = self._open_session(guild_id, now)
        before = self._repo.get_participation(guild_id, session.round_date, user_id)
        participation = submit_guess(
            session, user_id, before, guess, self._catalog.get(), self._spec.rules, now
        )
        self._repo.save_guess(session, participation, display_name, now)
        return participation

    def close(self, guild_id: str, user_id: str, reveal: bool) -> MediaSession:
        """Encerramento manual: revela (COMPLETED) ou cancela sem revelar (CANCELLED).

        A mudança de estado é condicional e registra o autor: dois moderadores ao mesmo tempo
        resultam num só encerramento, e o segundo recebe AlreadyClosedError. O anúncio no canal
        é publicado pela Lambda agendada (a HTTP não tem o token do bot).
        """
        session = self._published_session(guild_id, self._clock.now())
        if session.status is not SessionStatus.ACTIVE:
            raise AlreadyClosedError(self._closed_message())
        after = session.complete() if reveal else session.cancel()
        try:
            self._repo.save_transition(session, after, closed_by=user_id)
        except ConflictError:
            raise AlreadyClosedError(self._closed_message()) from None
        return after

    def _open_session(self, guild_id: str, now: datetime) -> MediaSession:
        session = self._published_session(guild_id, now)
        if not session.is_open(now):
            raise RoundNotOpenError(self._closed_message())
        return session

    def _published_session(self, guild_id: str, now: datetime) -> MediaSession:
        session = self._repo.get_session(guild_id, round_date(now))
        if session is None or session.status in (
            SessionStatus.SCHEDULED,
            SessionStatus.FAILED_TO_START,
        ):
            # Sem mídia publicada no canal: para o jogador, não há rodada.
            raise NoRoundTodayError(f"Não há rodada do {self.title} hoje neste servidor.")
        return session

    def _closed_message(self) -> str:
        return f"A rodada do {self.title} de hoje já foi encerrada."
