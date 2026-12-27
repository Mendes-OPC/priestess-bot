"""Ciclo diário das rodadas pelo agendador, comum aos jogos (seção 6.2 da arquitetura).

O ciclo cuida do que todo jogo compartilha: a data da rodada (pelo horário programado do evento,
não pelo relógio, para que uma retentativa tardia aponte para o dia certo), o limite de atraso,
a temporada vigente, o setup da Guild e o relatório. Cada jogo (`DailyGame`) só abre e fecha a
rodada de uma Guild. Uma Guild ou um jogo com erro não interrompe os outros; o relatório lista
as falhas e o handler termina com erro para a Lambda retentar. Tudo é idempotente: a
retentativa só refaz o que faltou.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol

from priestess.application.owner import OwnerAlerts
from priestess.application.setup import BOT_REMOVED, GuildSetupService, SetupIncompleteError
from priestess.domain.calendar import round_date
from priestess.domain.errors import PriestessError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import Season, current_season
from priestess.ports.clock import Clock
from priestess.ports.guild_repository import GuildRepository
from priestess.ports.season_repository import SeasonRepository

LATE_OPEN_LIMIT = timedelta(hours=1)
"""Depois disso a rodada do dia não abre mais (ADR-007): melhor sem rodada do que fora de hora."""

logger = logging.getLogger("priestess.rounds")


@dataclass
class RoundReport:
    done: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)


class DailyGame(Protocol):
    """Um jogo com rodada diária. Os dois métodos precisam ser idempotentes."""

    name: str

    def open_guild(self, config: GuildConfig, day: date, season: Season, now: datetime) -> None:
        """Sorteia (se ainda não sorteou) e publica a rodada do dia."""
        ...

    def close_guild(self, config: GuildConfig | None, guild_id: str, day: date) -> bool:
        """Encerra e revela. Devolve False se não havia rodada nesse dia."""
        ...


class CycleTexts(Protocol):
    def no_season(self, day: date) -> str: ...


class RoundService:
    def __init__(
        self,
        guilds: GuildRepository,
        seasons: SeasonRepository,
        setup: GuildSetupService,
        clock: Clock,
        games: Sequence[DailyGame],
        texts: CycleTexts,
        owner: OwnerAlerts | None = None,
    ) -> None:
        self._guilds = guilds
        self._seasons = seasons
        self._setup = setup
        self._clock = clock
        self._games = tuple(games)
        self._texts = texts
        self._owner = owner

    # Abertura (12h) -----------------------------------------------------------------------------

    def open_rounds(
        self, scheduled_at: datetime, late_limit: timedelta = LATE_OPEN_LIMIT
    ) -> RoundReport:
        """`late_limit` maior só para a reconciliação, que recupera a abertura até as 16h."""
        report = RoundReport()
        now = self._clock.now()
        if now - scheduled_at > late_limit:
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
        day = round_date(scheduled_at)
        for guild_id in self._guilds.list_active():
            try:
                config = self._ready(guild_id)
            except PriestessError as exc:
                self.record_failure(report, guild_id, exc, "preparar a Guild")
                continue
            errors: dict[str, PriestessError] = {}
            for game in self._games:
                try:
                    game.open_guild(config, day, season, now)
                except PriestessError as exc:
                    errors[game.name] = exc
            self._settle(report, guild_id, errors, "abrir a rodada")
        return report

    def _ready(self, guild_id: str) -> GuildConfig:
        config = self._guilds.get(guild_id)
        if config is None or not config.setup_complete:
            config = self._setup.ensure(guild_id)
            if not config.setup_complete:
                raise SetupIncompleteError(config.setup_error or "setup incompleto")
        return config

    # Encerramento (22h) -------------------------------------------------------------------------

    def close_rounds(self, scheduled_at: datetime) -> RoundReport:
        report = RoundReport()
        day = round_date(scheduled_at)
        for guild_id in self._guilds.list_active():
            config = self._guilds.get(guild_id)
            closed = False
            errors: dict[str, PriestessError] = {}
            for game in self._games:
                try:
                    closed = game.close_guild(config, guild_id, day) or closed
                except PriestessError as exc:
                    errors[game.name] = exc
            if errors or closed:
                self._settle(report, guild_id, errors, "encerrar a rodada")
        return report

    # Falhas -------------------------------------------------------------------------------------

    def _settle(
        self, report: RoundReport, guild_id: str, errors: dict[str, PriestessError], what: str
    ) -> None:
        if not errors:
            report.done.append(guild_id)
            return
        first = next(iter(errors.values()))
        if self._setup.deactivate_if_removed(guild_id, first):
            report.skipped[guild_id] = BOT_REMOVED
            return
        for name, exc in errors.items():
            logger.error("Falha ao %s (%s) na Guild %s", what, name, guild_id, exc_info=exc)
        report.failed[guild_id] = "; ".join(
            f"{name}: {type(exc).__name__}: {exc}" for name, exc in errors.items()
        )

    def record_failure(
        self, report: RoundReport, guild_id: str, error: PriestessError, what: str
    ) -> None:
        """Bot removido vira Guild desativada (sem retentativa); o resto é falha."""
        if self._setup.deactivate_if_removed(guild_id, error):
            report.skipped[guild_id] = BOT_REMOVED
            return
        logger.exception("Falha ao %s na Guild %s", what, guild_id)
        report.failed[guild_id] = f"{type(error).__name__}: {error}"
