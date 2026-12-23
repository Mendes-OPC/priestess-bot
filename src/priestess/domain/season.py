"""Temporadas (seção 6.4 da arquitetura): os pontos de cada rodada vão para a temporada vigente."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from priestess.domain.errors import DomainError


class InvalidSeasonError(DomainError):
    """Temporada com datas inválidas ou sobreposta a outra."""


@dataclass(frozen=True)
class Season:
    season_id: str
    starts_at: datetime
    ends_at: datetime

    def __post_init__(self) -> None:
        if not self.season_id.strip():
            raise InvalidSeasonError("A temporada precisa de um ID.")
        if self.ends_at <= self.starts_at:
            raise InvalidSeasonError("A temporada precisa terminar depois de começar.")

    def contains(self, moment: datetime) -> bool:
        return self.starts_at <= moment < self.ends_at


def current_season(seasons: Iterable[Season], now: datetime) -> Season | None:
    """Temporada que contém o instante. Sem temporada, as rodadas não abrem (seção 6.4)."""
    return next((s for s in seasons if s.contains(now)), None)


def check_no_overlap(new: Season, existing: Iterable[Season]) -> None:
    for other in existing:
        if other.season_id == new.season_id:
            raise InvalidSeasonError(f"Já existe a temporada {new.season_id!r}.")
        if new.starts_at < other.ends_at and other.starts_at < new.ends_at:
            raise InvalidSeasonError(f"A temporada se sobrepõe a {other.season_id!r}.")
