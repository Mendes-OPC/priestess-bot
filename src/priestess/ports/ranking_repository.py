"""Porta do ranking (AP-10 e AP-11, seção 7.3)."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class RankingRow:
    user_id: str
    display_name: str
    score: int
    wins: int
    matches: int
    sort_key: str
    """GSI1SK da linha: serve de cursor de paginação e de base para a posição."""


class RankingRepository(Protocol):
    def page(
        self, guild_id: str, season_id: str, scope: str, after: str | None, limit: int
    ) -> list[RankingRow]:
        """Linhas em ordem de ranking, a partir do cursor (exclusivo)."""
        ...

    def get_row(self, guild_id: str, season_id: str, scope: str, user_id: str) -> RankingRow | None:
        """Linha do jogador, se ele estiver no ranking (membro e com placar)."""
        ...

    def count_ahead(self, guild_id: str, season_id: str, scope: str, sort_key: str) -> int: ...

    def hide(self, guild_id: str, season_id: str, user_id: str) -> None:
        """Tira o jogador do ranking (saiu da Guild) em todos os escopos da temporada."""
        ...
