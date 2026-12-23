"""Temporadas (seção 6.4 da arquitetura): os pontos de cada rodada vão para a temporada vigente."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from priestess.domain.calendar import GAME_TZ, round_date
from priestess.domain.errors import DomainError

# O ID vira parte do nome do agendamento de fim no Scheduler: só letras, dígitos e hífen.
SEASON_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,39}")


class InvalidSeasonError(DomainError):
    """Temporada com datas inválidas ou sobreposta a outra."""


@dataclass(frozen=True)
class Season:
    season_id: str
    starts_at: datetime
    ends_at: datetime
    ended_at: datetime | None = field(default=None, compare=False)
    """Quando a transição do fim terminou (seção 6.4). Não entra na comparação."""

    def __post_init__(self) -> None:
        if not SEASON_ID.fullmatch(self.season_id):
            raise InvalidSeasonError(
                "O ID da temporada usa só letras sem acento, números e hífen (até 40)."
            )
        if self.ends_at <= self.starts_at:
            raise InvalidSeasonError("A temporada precisa terminar depois de começar.")

    def contains(self, moment: datetime) -> bool:
        return self.starts_at <= moment < self.ends_at

    @property
    def first_day(self) -> date:
        return round_date(self.starts_at)

    @property
    def last_day(self) -> date:
        """Último dia com rodada: o fim é a 0h do dia seguinte, exclusivo."""
        return round_date(self.ends_at - timedelta(microseconds=1))

    def status(self, now: datetime) -> str:
        if now < self.starts_at:
            return "futura"
        return "vigente" if now < self.ends_at else "encerrada"


def parse_day(text: str) -> date:
    """Aceita DD/MM/AAAA (como o jogador escreve) e AAAA-MM-DD."""
    text = text.strip()
    try:
        if "/" in text:
            day, month, year = (int(p) for p in text.split("/"))
            return date(year, month, day)
        return date.fromisoformat(text)
    except ValueError as exc:
        raise InvalidSeasonError(f"Data inválida: {text!r}. Use DD/MM/AAAA.") from exc


def season_from_days(season_id: str, first_day: date, last_day: date) -> Season:
    """A temporada vai da 0h do primeiro dia até a 0h do dia seguinte ao último (São Paulo)."""
    return Season(
        season_id.strip(),
        datetime.combine(first_day, time(0), tzinfo=GAME_TZ),
        datetime.combine(last_day + timedelta(days=1), time(0), tzinfo=GAME_TZ),
    )


def check_not_past(season: Season, now: datetime) -> None:
    """Temporada nova começa hoje ou depois: pontos não podem ir para dias que já passaram."""
    if season.first_day < round_date(now):
        raise InvalidSeasonError("A temporada não pode começar num dia que já passou.")


def current_season(seasons: Iterable[Season], now: datetime) -> Season | None:
    """Temporada que contém o instante. Sem temporada, as rodadas não abrem (seção 6.4)."""
    return next((s for s in seasons if s.contains(now)), None)


def check_no_overlap(new: Season, existing: Iterable[Season]) -> None:
    for other in existing:
        if other.season_id == new.season_id:
            raise InvalidSeasonError(f"Já existe a temporada {new.season_id!r}.")
        if new.starts_at < other.ends_at and other.starts_at < new.ends_at:
            raise InvalidSeasonError(f"A temporada se sobrepõe a {other.season_id!r}.")
