"""Rodada diária do Arkdle: o que é específico do jogo no ciclo de `rounds.py`."""

import random
from datetime import date, datetime
from typing import Protocol

from priestess.application.setup import GuildSetupService
from priestess.domain.arkdle import REPEAT_WINDOW, ArkdleSession, PlayerStatus, SessionStatus
from priestess.domain.calendar import closes_at
from priestess.domain.errors import ConflictError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import Season
from priestess.domain.selection import choose
from priestess.ports.arkdle_repository import ArkdleRepository
from priestess.ports.catalog import ArkdleCatalogProvider

ARKDLE_CHANNEL = "arkdle"


class ArkdleTextsPort(Protocol):
    """Textos públicos da rodada. A implementação fica nos handlers (apresentação)."""

    def opened(self, session: ArkdleSession) -> str: ...

    def revealed(self, session: ArkdleSession, winners: int, players: int) -> str: ...


class ArkdleRound:
    name = "arkdle"

    def __init__(
        self,
        arkdle: ArkdleRepository,
        catalog: ArkdleCatalogProvider,
        setup: GuildSetupService,
        texts: ArkdleTextsPort,
        rng: random.Random | None = None,
    ) -> None:
        self._arkdle = arkdle
        self._catalog = catalog
        self._setup = setup
        self._texts = texts
        self._rng = rng or random.Random()

    def open_guild(self, config: GuildConfig, day: date, season: Season, now: datetime) -> None:
        guild_id = config.guild_id
        session = self._arkdle.get_session(guild_id, day)
        if session is None:
            catalog = self._catalog.get()
            selection = choose(
                catalog.eligible_ids(),
                self._arkdle.last_used(guild_id),
                now,
                REPEAT_WINDOW,
                self._rng,
            )
            session = ArkdleSession(
                guild_id, day, catalog.get(selection.item_id), closes_at(day), season.season_id
            )
            if not self._arkdle.create_session(session, selection, now):
                session = self._arkdle.get_session(guild_id, day) or session
        if session.status is not SessionStatus.SCHEDULED:
            return  # já publicada (retentativa) ou encerrada

        message_id = self._setup.post(config, ARKDLE_CHANNEL, self._texts.opened(session))
        self._arkdle.save_transition(session, session.activate(), public_message_id=message_id)

    def close_guild(self, config: GuildConfig | None, guild_id: str, day: date) -> bool:
        session = self._arkdle.get_session(guild_id, day)
        if session is None:
            return False
        if session.status is SessionStatus.SCHEDULED:
            # Nunca foi publicada: cancela sem revelar.
            self._move(session, session.cancel())
            return True
        if session.status is SessionStatus.ACTIVE:
            session = self._move(session, session.complete())
        if session.status is SessionStatus.COMPLETED and self._arkdle.reveal_pending(guild_id, day):
            if config is None:
                return True
            players = self._arkdle.list_participations(guild_id, day)
            winners = sum(1 for p in players if p.status is PlayerStatus.WON)
            content = self._texts.revealed(session, winners, len(players))
            message_id = self._setup.post(config, ARKDLE_CHANNEL, content)
            self._arkdle.mark_revealed(guild_id, day, message_id)
        return True

    def _move(self, before: ArkdleSession, after: ArkdleSession) -> ArkdleSession:
        try:
            self._arkdle.save_transition(before, after)
        except ConflictError:
            # Outra execução mudou o estado: segue com o estado atual.
            return self._arkdle.get_session(before.guild_id, before.round_date) or after
        return after
