"""Temporadas do proprietário: /temporada criar e /temporada listar (seção 6.4).

A criação tem duas etapas. Na função HTTP, `prepare` valida o pedido e responde na hora se algo
estiver errado. Na função agendada, `create` grava a temporada e agenda o fim; ela é
idempotente, então a retentativa da Lambda pode repetir tudo sem duplicar nada.
"""

from dataclasses import dataclass
from datetime import date

from priestess.domain.season import (
    InvalidSeasonError,
    Season,
    check_no_overlap,
    check_not_past,
    season_from_days,
)
from priestess.ports.clock import Clock
from priestess.ports.schedules import SeasonEndSchedules
from priestess.ports.season_repository import SeasonRepository


@dataclass(frozen=True)
class SeasonView:
    season: Season
    status: str


class SeasonQueries:
    """O que a função HTTP pode fazer: ler e validar, sem tocar no Scheduler."""

    def __init__(self, seasons: SeasonRepository, clock: Clock) -> None:
        self._seasons = seasons
        self._clock = clock

    def list(self) -> list[SeasonView]:
        now = self._clock.now()
        ordered = sorted(self._seasons.list_all(), key=lambda s: s.starts_at)
        return [SeasonView(s, s.status(now)) for s in ordered]

    def prepare(self, season_id: str, first_day: date, last_day: date) -> Season:
        season = season_from_days(season_id, first_day, last_day)
        existing = self._seasons.list_all()
        if season in existing:
            return season  # repetir o pedido só garante o agendamento do fim
        check_not_past(season, self._clock.now())
        check_no_overlap(season, existing)
        return season


class SeasonCreator:
    def __init__(
        self, seasons: SeasonRepository, schedules: SeasonEndSchedules, clock: Clock
    ) -> None:
        self._seasons = seasons
        self._schedules = schedules
        self._clock = clock

    def create(self, season: Season) -> bool:
        """Grava e agenda o fim. Devolve False se a temporada já existia (retentativa)."""
        existing = self._seasons.list_all()
        same = next((s for s in existing if s.season_id == season.season_id), None)
        if same is not None and same != season:
            raise InvalidSeasonError(f"Já existe a temporada {season.season_id!r}.")
        created = same is None
        if created:
            check_not_past(season, self._clock.now())
            check_no_overlap(season, existing)
            self._seasons.create(season)
        self._schedules.schedule_end(season)
        return created
