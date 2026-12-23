"""Porta das temporadas (AP-03)."""

from datetime import datetime
from typing import Protocol

from priestess.domain.season import Season


class SeasonRepository(Protocol):
    def list_all(self) -> list[Season]: ...

    def create(self, season: Season) -> None:
        """Grava a temporada. A sobreposição é validada antes, pelo caso de uso."""
        ...

    def mark_ended(self, season: Season, now: datetime) -> bool:
        """Marca a transição como concluída. False se outra execução já marcou."""
        ...

    def announced(self, season_id: str, guild_id: str) -> bool:
        """O fim desta temporada já foi anunciado nesta Guild?"""
        ...

    def mark_announced(
        self, season_id: str, guild_id: str, message_id: str, now: datetime
    ) -> None: ...
