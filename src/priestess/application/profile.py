"""Caso de uso do /perfil: estatísticas de um jogador numa temporada, nesta Guild.

Roda na função HTTP: uma Query no histórico (GSI2) e a lista de temporadas, sem Discord.
"""

from dataclasses import dataclass
from datetime import datetime

from priestess.domain.errors import DomainError
from priestess.domain.profile import GameStats, compute_stats
from priestess.domain.season import Season, current_season
from priestess.ports.clock import Clock
from priestess.ports.history_repository import HistoryRepository
from priestess.ports.season_repository import SeasonRepository


class SeasonNotFoundError(DomainError):
    """A temporada pedida não existe, ou não há temporada vigente."""


@dataclass(frozen=True)
class Profile:
    user_id: str
    season: Season
    stats: dict[str, GameStats]

    @property
    def total(self) -> GameStats:
        return self.stats["ALL"]


def resolve_season(seasons: list[Season], season_id: str | None, now: datetime) -> Season:
    """Temporada pedida pelo ID ou, sem ID, a vigente."""
    if season_id:
        found = next((s for s in seasons if s.season_id == season_id.strip()), None)
        if found is None:
            raise SeasonNotFoundError(f"Não existe a temporada {season_id.strip()!r}.")
        return found
    current = current_season(seasons, now)
    if current is None:
        raise SeasonNotFoundError(
            "Não há temporada vigente. Use a opção temporada para ver uma anterior."
        )
    return current


class ProfileService:
    def __init__(self, history: HistoryRepository, seasons: SeasonRepository, clock: Clock) -> None:
        self._history = history
        self._seasons = seasons
        self._clock = clock

    def profile(self, guild_id: str, user_id: str, season_id: str | None = None) -> Profile:
        now = self._clock.now()
        season = resolve_season(self._seasons.list_all(), season_id, now)
        entries = [
            e
            for e in self._history.list_entries(
                guild_id, user_id, season.first_day, season.last_day
            )
            if e.season_id == season.season_id
        ]
        return Profile(user_id, season, compute_stats(entries, now))
