"""Fim de temporada (seção 6.4, passos 2 a 4), disparado pelo agendamento único do fim.

Processa, em ordem cronológica, todas as temporadas que já terminaram e ainda não foram
encerradas: assim, transições perdidas durante uma indisponibilidade são recuperadas pela
próxima execução (o próprio fim seguinte ou a abertura das 12h).

Cada passo é idempotente. As rodadas do último dia são encerradas pela mesma rotina das 22h; o
anúncio de cada Guild deixa um marcador; a temporada só é marcada como encerrada quando todas
as Guilds deram certo. Uma falha faz a Lambda retentar, e a retentativa só refaz o que faltou.
"""

import logging
from datetime import datetime
from typing import Protocol

from priestess.application.owner import OwnerAlerts
from priestess.application.ranking import RankingService
from priestess.application.rounds import RoundReport, RoundService
from priestess.application.setup import GuildSetupService
from priestess.domain.calendar import closes_at
from priestess.domain.errors import PriestessError
from priestess.domain.season import Season, current_season
from priestess.ports.clock import Clock
from priestess.ports.guild_repository import GuildRepository
from priestess.ports.ranking_repository import RankingRow
from priestess.ports.season_repository import SeasonRepository

RANKING_CHANNEL = "ranking"

logger = logging.getLogger("priestess.season_end")


class SeasonTexts(Protocol):
    def season_ended(
        self, season: Season, podium: tuple[RankingRow, ...], upcoming: Season | None
    ) -> str: ...

    def no_season_after(self, season: Season, upcoming: Season | None) -> str: ...


class SeasonEndService:
    def __init__(
        self,
        seasons: SeasonRepository,
        guilds: GuildRepository,
        rounds: RoundService,
        ranking: RankingService,
        setup: GuildSetupService,
        owner: OwnerAlerts,
        clock: Clock,
        texts: SeasonTexts,
    ) -> None:
        self._seasons = seasons
        self._guilds = guilds
        self._rounds = rounds
        self._ranking = ranking
        self._setup = setup
        self._owner = owner
        self._clock = clock
        self._texts = texts

    def end_due(self, at: datetime) -> RoundReport:
        report = RoundReport()
        seasons = sorted(self._seasons.list_all(), key=lambda s: s.starts_at)
        for season in (s for s in seasons if s.ends_at <= at and s.ended_at is None):
            self._end(season, seasons, report)
            if report.failed:
                break  # a próxima transição espera esta terminar, para manter a ordem
        return report

    def _end(self, season: Season, seasons: list[Season], report: RoundReport) -> None:
        # Passo 3: rodadas do último dia, se o encerramento das 22h não tiver acontecido.
        closing = self._rounds.close_rounds(closes_at(season.last_day))
        report.failed.update(closing.failed)

        upcoming = next((s for s in seasons if s.starts_at >= season.ends_at), None)
        for guild_id in self._guilds.list_active():
            if guild_id in report.failed:
                continue
            try:
                if self._announce(season, guild_id, upcoming):
                    report.done.append(guild_id)
            except PriestessError as exc:
                logger.exception("Falha ao anunciar o fim de %s na Guild %s", season, guild_id)
                report.failed[guild_id] = f"{type(exc).__name__}: {exc}"
        if report.failed:
            return

        # Passo 2: só depois de tudo, para que a retentativa ainda encontre a temporada aberta.
        if self._seasons.mark_ended(season, self._clock.now()):
            logger.info("Temporada %s encerrada", season.season_id)
            if current_season(seasons, season.ends_at) is None:
                self._owner.notify(self._texts.no_season_after(season, upcoming))

    def _announce(self, season: Season, guild_id: str, upcoming: Season | None) -> bool:
        if self._seasons.announced(season.season_id, guild_id):
            return False
        config = self._guilds.get(guild_id) or self._setup.ensure(guild_id)
        podium = self._ranking.podium(guild_id, season.season_id)
        content = self._texts.season_ended(season, podium, upcoming)
        message_id = self._setup.post(config, RANKING_CHANNEL, content)
        self._seasons.mark_announced(season.season_id, guild_id, message_id, self._clock.now())
        return True
