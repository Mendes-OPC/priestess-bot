"""Abertura e encerramento das rodadas pelo agendador (seção 6.2 da arquitetura).

A data da rodada vem do horário programado do evento, não do relógio da execução, para que
uma retentativa tardia aponte para o dia certo. Uma Guild com erro não interrompe as outras;
o relatório lista as falhas e o handler termina com erro para a Lambda retentar. Tudo é
idempotente: a retentativa só refaz o que faltou.
"""

import logging
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol

from priestess.application.owner import OwnerAlerts
from priestess.application.setup import BOT_REMOVED, GuildSetupService, SetupIncompleteError
from priestess.domain.arkdle import (
    REPEAT_WINDOW,
    ArkdleSession,
    OperatorCatalog,
    PlayerStatus,
    SessionStatus,
)
from priestess.domain.calendar import closes_at, round_date
from priestess.domain.errors import ConflictError, PriestessError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import Season, current_season
from priestess.domain.selection import choose
from priestess.ports.arkdle_repository import ArkdleRepository
from priestess.ports.catalog import ArkdleCatalogProvider
from priestess.ports.clock import Clock
from priestess.ports.discord import DiscordGateway
from priestess.ports.guild_repository import GuildRepository
from priestess.ports.season_repository import SeasonRepository

LATE_OPEN_LIMIT = timedelta(hours=1)
"""Depois disso a rodada do dia não abre mais (ADR-007): melhor sem rodada do que fora de hora."""

ARKDLE_CHANNEL = "arkdle"

logger = logging.getLogger("priestess.rounds")


@dataclass
class RoundReport:
    done: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)


class RoundTexts(Protocol):
    """Textos públicos das rodadas. A implementação fica nos handlers (apresentação)."""

    def opened(self, session: ArkdleSession) -> str: ...

    def revealed(self, session: ArkdleSession, winners: int, players: int) -> str: ...

    def no_season(self, day: date) -> str: ...


class RoundService:
    def __init__(
        self,
        guilds: GuildRepository,
        seasons: SeasonRepository,
        arkdle: ArkdleRepository,
        catalog: ArkdleCatalogProvider,
        discord: DiscordGateway,
        setup: GuildSetupService,
        clock: Clock,
        texts: RoundTexts,
        rng: random.Random | None = None,
        owner: OwnerAlerts | None = None,
    ) -> None:
        self._guilds = guilds
        self._seasons = seasons
        self._arkdle = arkdle
        self._catalog = catalog
        self._discord = discord
        self._setup = setup
        self._clock = clock
        self._texts = texts
        self._rng = rng or random.Random()
        self._owner = owner

    # Abertura (12h) -----------------------------------------------------------------------------

    def open_rounds(self, scheduled_at: datetime) -> RoundReport:
        report = RoundReport()
        now = self._clock.now()
        if now - scheduled_at > LATE_OPEN_LIMIT:
            logger.warning(
                "Abertura de %s descartada: atraso de %s", scheduled_at, now - scheduled_at
            )
            report.skipped["*"] = "abertura tardia"
            return report
        season = current_season(self._seasons.list_all(), scheduled_at)
        if season is None:
            logger.warning("Sem temporada vigente em %s: nenhuma rodada aberta", scheduled_at)
            report.skipped["*"] = "sem temporada"
            if self._owner:
                self._owner.notify(self._texts.no_season(round_date(scheduled_at)))
            return report
        catalog = self._catalog.get()
        day = round_date(scheduled_at)
        for guild_id in self._guilds.list_active():
            try:
                self._open_one(guild_id, day, season, catalog, now)
                report.done.append(guild_id)
            except PriestessError as exc:
                self.record_failure(report, guild_id, exc, "abrir a rodada")
        return report

    def _open_one(
        self, guild_id: str, day: date, season: Season, catalog: OperatorCatalog, now: datetime
    ) -> None:
        config = self._guilds.get(guild_id)
        if config is None or not config.setup_complete:
            config = self._setup.ensure(guild_id)
            if not config.setup_complete:
                raise SetupIncompleteError(config.setup_error or "setup incompleto")

        session = self._arkdle.get_session(guild_id, day)
        if session is None:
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

        message_id = self._post(config, self._texts.opened(session))
        self._arkdle.save_transition(session, session.activate(), public_message_id=message_id)

    # Encerramento (22h) -------------------------------------------------------------------------

    def close_rounds(self, scheduled_at: datetime) -> RoundReport:
        report = RoundReport()
        day = round_date(scheduled_at)
        for guild_id in self._guilds.list_active():
            try:
                if self._close_one(guild_id, day):
                    report.done.append(guild_id)
            except PriestessError as exc:
                self.record_failure(report, guild_id, exc, "encerrar a rodada")
        return report

    def _close_one(self, guild_id: str, day: date) -> bool:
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
            players = self._arkdle.list_participations(guild_id, day)
            winners = sum(1 for p in players if p.status is PlayerStatus.WON)
            config = self._guilds.get(guild_id)
            if config is None:
                return True
            message_id = self._post(config, self._texts.revealed(session, winners, len(players)))
            self._arkdle.mark_revealed(guild_id, day, message_id)
        return True

    def _move(self, before: ArkdleSession, after: ArkdleSession) -> ArkdleSession:
        try:
            self._arkdle.save_transition(before, after)
        except ConflictError:
            # Outra execução mudou o estado: segue com o estado atual.
            return self._arkdle.get_session(before.guild_id, before.round_date) or after
        return after

    def record_failure(
        self, report: RoundReport, guild_id: str, error: PriestessError, what: str
    ) -> None:
        """Bot removido vira Guild desativada (sem retentativa); o resto é falha."""
        if self._setup.deactivate_if_removed(guild_id, error):
            report.skipped[guild_id] = BOT_REMOVED
            return
        logger.exception("Falha ao %s na Guild %s", what, guild_id)
        report.failed[guild_id] = f"{type(error).__name__}: {error}"

    # Publicação ---------------------------------------------------------------------------------

    def _post(self, config: GuildConfig, content: str) -> str:
        return self._setup.post(config, ARKDLE_CHANNEL, content)
