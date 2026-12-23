"""Ranking da temporada (seção 7.3): página de 10 com membros confirmados e a posição de quem pediu.

Roda no trabalho assíncrono, porque confirmar se cada linha ainda é membro da Guild depende do
Discord. Quem saiu é tirado do índice e a página é completada com as próximas linhas.
"""

from dataclasses import dataclass

from priestess.domain.errors import DomainError
from priestess.domain.season import current_season
from priestess.ports.clock import Clock
from priestess.ports.discord import DiscordGateway
from priestess.ports.ranking_repository import RankingRepository, RankingRow
from priestess.ports.season_repository import SeasonRepository

PAGE_SIZE = 10


class NoSeasonError(DomainError):
    """Não há temporada em andamento."""


@dataclass(frozen=True)
class RankingPage:
    scope: str
    season_id: str
    rows: tuple[tuple[int, RankingRow], ...]
    """(posição, linha) em ordem."""
    next_cursor: str | None
    own: tuple[int, RankingRow] | None


class RankingService:
    def __init__(
        self,
        seasons: SeasonRepository,
        ranking: RankingRepository,
        discord: DiscordGateway,
        clock: Clock,
    ) -> None:
        self._seasons = seasons
        self._ranking = ranking
        self._discord = discord
        self._clock = clock

    def page(self, guild_id: str, user_id: str, scope: str, cursor: str | None) -> RankingPage:
        season = current_season(self._seasons.list_all(), self._clock.now())
        if season is None:
            raise NoSeasonError("Não há temporada em andamento.")
        sid = season.season_id
        rows = self._members(guild_id, sid, scope, cursor, PAGE_SIZE)

        next_cursor = None
        if rows and self._ranking.page(guild_id, sid, scope, rows[-1].sort_key, 1):
            next_cursor = rows[-1].sort_key

        numbered: tuple[tuple[int, RankingRow], ...] = ()
        if rows:
            first = self._ranking.count_ahead(guild_id, sid, scope, rows[0].sort_key) + 1
            numbered = tuple((first + i, r) for i, r in enumerate(rows))

        own = None
        mine = self._ranking.get_row(guild_id, sid, scope, user_id)
        if mine:
            own = (self._ranking.count_ahead(guild_id, sid, scope, mine.sort_key) + 1, mine)
        return RankingPage(scope, sid, numbered, next_cursor, own)

    def podium(self, guild_id: str, season_id: str, size: int = 3) -> tuple[RankingRow, ...]:
        """Os primeiros do ranking geral que ainda são membros, para o anúncio do fim."""
        return tuple(self._members(guild_id, season_id, "ALL", None, size))

    def _members(
        self, guild_id: str, season_id: str, scope: str, after: str | None, size: int
    ) -> list[RankingRow]:
        """Linhas a partir do cursor, só de membros; quem saiu é tirado do índice (seção 7.3)."""
        rows: list[RankingRow] = []
        while len(rows) < size:
            batch = self._ranking.page(guild_id, season_id, scope, after, PAGE_SIZE)
            for row in batch:
                after = row.sort_key
                if self._discord.is_member(guild_id, row.user_id):
                    rows.append(row)
                    if len(rows) == size:
                        break
                else:
                    self._ranking.hide(guild_id, season_id, row.user_id)
            if len(batch) < PAGE_SIZE:
                break
        return rows
