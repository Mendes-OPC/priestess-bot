"""Porta das temporadas (AP-03)."""

from typing import Protocol

from priestess.domain.season import Season


class SeasonRepository(Protocol):
    def list_all(self) -> list[Season]: ...

    def create(self, season: Season) -> None:
        """Grava a temporada. A sobreposição é validada antes, pelo caso de uso."""
        ...
